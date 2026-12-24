"""Gestión de sesiones: subida de vídeo, extracción de frames a disco y metadata."""

from __future__ import annotations

import re
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

import cv2
import numpy as np

BASE_DIR = Path(__file__).resolve().parent.parent / "sessions"
BASE_DIR.mkdir(exist_ok=True)

# Límites para mantener la app en un solo proceso local.
MAX_FRAMES = 2000
MAX_UPLOAD_SIZE = 200 * 1024 * 1024  # 200 MB
MAX_FRAME_PIXELS = 16 * 1024 * 1024  # 4096 × 4096 px
MAX_TOTAL_PIXELS = 200_000_000       # presupuesto de píxeles extraídos
SESSION_TTL_SECONDS = 7200  # 2 horas
SESSION_ID_RE = re.compile(r"^[0-9a-f]{32}$")


class VideoTooLongError(Exception):
    pass


class UploadTooLargeError(Exception):
    pass


@dataclass
class SessionData:
    id: str
    dir: Path
    fps: float
    frame_count: int
    width: int
    height: int
    last_access: float = field(default_factory=time.time)

    @property
    def duration(self) -> float:
        return self.frame_count / self.fps if self.fps else 0.0

    def frame_path(self, index: int) -> Path:
        return self.dir / "frames" / f"{index:06d}.png"


_sessions: dict[str, SessionData] = {}


def _valid_session_id(session_id: str) -> bool:
    return SESSION_ID_RE.fullmatch(session_id) is not None


def _validate_session_id(session_id: str) -> None:
    if not _valid_session_id(session_id):
        raise ValueError("ID de sesión inválido")


def cleanup_old_sessions(max_age_seconds: float = SESSION_TTL_SECONDS) -> int:
    """Elimina sesiones expiradas y carpetas huérfanas sin tocar las activas."""
    now = time.time()
    cleaned = 0
    active_ids: set[str] = set()
    for session_id, session in list(_sessions.items()):
        if now - session.last_access > max_age_seconds:
            delete_session(session_id)
            cleaned += 1
        else:
            active_ids.add(session_id)

    if not BASE_DIR.exists():
        return cleaned
    for path in BASE_DIR.iterdir():
        if path.is_symlink() or not path.is_dir() or path.name in active_ids:
            continue
        # Solo limpiamos directorios con el formato de ID que genera la app.
        if not _valid_session_id(path.name):
            continue
        try:
            if now - path.stat().st_mtime > max_age_seconds:
                shutil.rmtree(path)
                cleaned += 1
        except OSError:
            pass
    return cleaned


def delete_session(session_id: str) -> None:
    # Validar antes de construir cualquier ruta basada en el parámetro HTTP.
    _validate_session_id(session_id)
    session = _sessions.pop(session_id, None)
    if session is not None:
        shutil.rmtree(session.dir, ignore_errors=True)
    else:
        path = BASE_DIR / session_id
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path, ignore_errors=True)


def create_session(video_bytes: bytes | BinaryIO, filename: str) -> SessionData:
    session_id = uuid.uuid4().hex
    session_dir = BASE_DIR / session_id
    frames_dir = session_dir / "frames"
    frames_dir.mkdir(parents=True)

    raw_suffix = Path(filename).suffix.lower()
    suffix = raw_suffix if raw_suffix in {".mp4", ".mov", ".avi", ".webm", ".mkv"} else ".mp4"
    source_path = session_dir / f"source{suffix}"

    try:
        if isinstance(video_bytes, bytes):
            if len(video_bytes) > MAX_UPLOAD_SIZE:
                raise UploadTooLargeError("El vídeo supera el límite de 200 MB.")
            source_path.write_bytes(video_bytes)
        else:
            # Copiamos por bloques al disco en lugar de acumular todo el upload.
            if hasattr(video_bytes, "seek"):
                video_bytes.seek(0)
            total_size = 0
            with source_path.open("wb") as out:
                while True:
                    chunk = video_bytes.read(1024 * 1024)
                    if not chunk:
                        break
                    total_size += len(chunk)
                    if total_size > MAX_UPLOAD_SIZE:
                        raise UploadTooLargeError("El vídeo supera el límite de 200 MB.")
                    out.write(chunk)

        cap = cv2.VideoCapture(str(source_path))
        if not cap.isOpened():
            raise ValueError("No se pudo abrir el vídeo. Formato no soportado.")

        raw_fps = cap.get(cv2.CAP_PROP_FPS)
        fps = float(raw_fps) if (raw_fps and np.isfinite(raw_fps) and raw_fps > 0) else 24.0
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

        count = 0
        total_pixels = 0
        try:
            while True:
                ok, frame = cap.read()
                if not ok:
                    break
                if count >= MAX_FRAMES:
                    raise VideoTooLongError(
                        f"El vídeo tiene demasiados frames (máximo {MAX_FRAMES}). Usa un clip más corto."
                    )
                if frame is None:
                    raise ValueError(f"No se pudo leer el frame {count}.")
                frame_pixels = frame.shape[0] * frame.shape[1]
                if frame_pixels > MAX_FRAME_PIXELS:
                    raise ValueError("El vídeo supera el límite de resolución por frame (4096 × 4096 px).")
                total_pixels += frame_pixels
                if total_pixels > MAX_TOTAL_PIXELS:
                    raise ValueError("El vídeo extrae demasiados píxeles; usa un clip más corto o de menor resolución.")
                # PNG (sin pérdida): evita artefactos de compresión en los bordes
                # del chroma que degradarían la máscara de transparencia.
                frame_path = frames_dir / f"{count:06d}.png"
                if not cv2.imwrite(str(frame_path), frame, [cv2.IMWRITE_PNG_COMPRESSION, 3]):
                    raise ValueError(f"No se pudo guardar el frame {count}.")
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
    if not _valid_session_id(session_id):
        raise KeyError(session_id)
    session = _sessions.get(session_id)
    if session is None:
        raise KeyError(session_id)
    now = time.time()
    if now - session.last_access > SESSION_TTL_SECONDS:
        delete_session(session_id)
        raise KeyError(session_id)
    session.last_access = now
    return session
