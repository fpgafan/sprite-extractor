"""Gestión de sesiones: subida de vídeo, extracción de frames a disco y metadata."""

from __future__ import annotations

import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

BASE_DIR = Path(__file__).resolve().parent.parent / "sessions"
BASE_DIR.mkdir(exist_ok=True)

# Límite de frames por vídeo para mantener la app en un solo proceso local.
MAX_FRAMES = 2000
SESSION_TTL_SECONDS = 7200  # 2 horas


class VideoTooLongError(Exception):
    pass


@dataclass
class SessionData:
    id: str
    dir: Path
    fps: float
    frame_count: int
    width: int
    height: int

    @property
    def duration(self) -> float:
        return self.frame_count / self.fps if self.fps else 0.0

    def frame_path(self, index: int) -> Path:
        return self.dir / "frames" / f"{index:06d}.png"


_sessions: dict[str, SessionData] = {}


def cleanup_old_sessions(max_age_seconds: float = SESSION_TTL_SECONDS) -> int:
    """Elimina carpetas de sesiones huérfanas o con más de `max_age_seconds` de antigüedad."""
    now = time.time()
    cleaned = 0
    if not BASE_DIR.exists():
        return 0
    for path in BASE_DIR.iterdir():
        if path.is_dir():
            try:
                if now - path.stat().st_mtime > max_age_seconds:
                    shutil.rmtree(path, ignore_errors=True)
                    _sessions.pop(path.name, None)
                    cleaned += 1
            except Exception:
                pass
    return cleaned


def delete_session(session_id: str) -> None:
    session = _sessions.pop(session_id, None)
    if session is not None:
        shutil.rmtree(session.dir, ignore_errors=True)
    else:
        path = BASE_DIR / session_id
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)


def create_session(video_bytes: bytes, filename: str) -> SessionData:
    session_id = uuid.uuid4().hex
    session_dir = BASE_DIR / session_id
    frames_dir = session_dir / "frames"
    frames_dir.mkdir(parents=True)

    raw_suffix = Path(filename).suffix.lower()
    suffix = raw_suffix if raw_suffix in {".mp4", ".mov", ".avi", ".webm", ".mkv"} else ".mp4"
    source_path = session_dir / f"source{suffix}"

    try:
        source_path.write_bytes(video_bytes)
        cap = cv2.VideoCapture(str(source_path))
        if not cap.isOpened():
            raise ValueError("No se pudo abrir el vídeo. Formato no soportado.")

        raw_fps = cap.get(cv2.CAP_PROP_FPS)
        fps = float(raw_fps) if (raw_fps and not np.isnan(raw_fps) and raw_fps > 0) else 24.0
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

        count = 0
        try:
            while True:
                ok, frame = cap.read()
                if not ok:
                    break
                if count >= MAX_FRAMES:
                    raise VideoTooLongError(
                        f"El vídeo tiene demasiados frames (máximo {MAX_FRAMES}). Usa un clip más corto."
                    )
                # PNG (sin pérdida): evita artefactos de compresión en los bordes
                # del chroma que degradarían la máscara de transparencia.
                cv2.imwrite(str(frames_dir / f"{count:06d}.png"), frame, [cv2.IMWRITE_PNG_COMPRESSION, 3])
                count += 1
        finally:
            cap.release()

        if count == 0:
            raise ValueError("El vídeo no contiene frames legibles.")

        if width <= 0 or height <= 0:
            sample = cv2.imread(str(frames_dir / "000000.png"))
            if sample is None:
                raise ValueError("No se pudieron determinar las dimensiones del vídeo.")
            height, width = sample.shape[:2]

        session = SessionData(
            id=session_id, dir=session_dir, fps=fps, frame_count=count, width=width, height=height
        )
        _sessions[session_id] = session
        return session
    except Exception:
        shutil.rmtree(session_dir, ignore_errors=True)
        raise


def get_session(session_id: str) -> SessionData:
    session = _sessions.get(session_id)
    if session is None:
        raise KeyError(session_id)
    return session
