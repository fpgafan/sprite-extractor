from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class SessionInfo(BaseModel):
    session_id: str
    fps: float
    frame_count: int
    width: int
    height: int
    duration: float


class ProcessParams(BaseModel):
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    keyframe_count: int = Field(ge=1)
    chroma_r: int = Field(ge=0, le=255)
    chroma_g: int = Field(ge=0, le=255)
    chroma_b: int = Field(ge=0, le=255)
    tolerance: float = Field(ge=0, le=100)
    feather: int = Field(ge=0, le=50)
    size: Literal[64, 128, 256, 512]
    output_mode: Literal["spritesheet", "individual", "gif"]
    rows: int = Field(default=1, ge=1, le=50)
    cols: int = Field(default=1, ge=1, le=50)
    excluded: list[int] = Field(default_factory=list)
    # Si es True, los frames excluidos también se devuelven (para poder
    # mostrarlos/recuperarlos en el paso 4), pero NO cuentan para el centrado
    # (align_center): así cada sprite sale idéntico al de la salida.
    render_excluded: bool = False
    reverse: bool = False
    flip_h: bool = False
    # Reescalado pensado para pixel art: sin interpolación suave ni bordes
    # semitransparentes (ver compose_sprite).
    pixel_art: bool = True
    # Alinear centrado: desplaza TODOS los frames lo mismo para que el área
    # que ocupa la animación completa (unión de los frames incluidos) quede
    # centrada en la celda. Un único desplazamiento: no introduce saltos.
    align_center: bool = False
    # Estabilizar cámara: si el vídeo origen desplaza la cámara, el recorte
    # manual sigue al personaje frame a frame (por su centro de masa) en vez
    # de quedarse fijo. "x" solo compensa en horizontal (conserva saltos y
    # botes), "xy" en ambos ejes. `stabilize_ref` es el frame donde se dibujó
    # el recorte: en ese frame el recorte queda exactamente como se dibujó.
    stabilize: Literal["off", "x", "xy"] = "off"
    stabilize_ref: int | None = Field(default=None, ge=0)
    # Margen (% del lado de la celda) que se deja libre alrededor del sprite.
    margin: float = Field(default=8, ge=0, le=40)
    # Recorte manual: rectángulo en píxeles del vídeo, idéntico para todos
    # los frames y todas las animaciones (0x0 = fotograma completo).
    crop_x: int = Field(default=0, ge=0)
    crop_y: int = Field(default=0, ge=0)
    crop_w: int = Field(default=0, ge=0, le=4096)
    crop_h: int = Field(default=0, ge=0, le=4096)
    gif_fps: int = Field(default=12, ge=1, le=60)
    # Corrección manual por frame: desplazamiento en píxeles [dx, dy] dentro
    # del canvas final, para ajustar a mano la posición de cualquier frame.
    frame_offsets: dict[int, list[float]] = Field(default_factory=dict)

    @field_validator("frame_offsets")
    @classmethod
    def validate_offsets(cls, v: dict[int, list[float]]) -> dict[int, list[float]]:
        for k, coords in v.items():
            if not isinstance(coords, (list, tuple)) or len(coords) != 2:
                raise ValueError(f"Offset en frame {k} debe tener exactamente 2 elementos [dx, dy]")
            dx, dy = coords
            if not (isinstance(dx, (int, float)) and isinstance(dy, (int, float)) and math.isfinite(dx) and math.isfinite(dy)):
                raise ValueError(f"Offset en frame {k} debe contener valores numéricos finitos")
        return v


class PreviewResponse(BaseModel):
    keyframes: list[int]
    images: list[str]
    # Frames cuyo personaje no cabe entero en el recorte manual.
    clipped: list[int] = []


class BBoxResponse(BaseModel):
    x: int
    y: int
    w: int
    h: int


class GenerateResponse(BaseModel):
    download_url: str
    filename: str
