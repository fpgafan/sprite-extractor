#!/usr/bin/env python3
"""
CLI equivalente a la web: procesa un vídeo con fondo chroma directamente,
sin servidor, usando EXACTAMENTE el mismo pipeline (backend/sprite_processing.py)
y los mismos parámetros que la interfaz web (ProcessParams), de modo que el
resultado es idéntico en ambos.

Uso:
    python make_spritesheet.py clip.mp4 sheet.png
    python make_spritesheet.py clip.mp4 anim.gif --tolerance 50 --size 128
    python make_spritesheet.py clip.mp4 sprites.zip --format individual

Requisitos: las mismas dependencias que la app (opencv, numpy, pillow).
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

from backend.sessions import (
    UploadTooLargeError,
    VideoTooLongError,
    create_session,
    delete_session,
)
from backend.schemas import ProcessParams
from backend.sprite_processing import (
    build_spritesheet,
    build_gif,
    build_zip,
    process_pipeline,
)

# Límites de recursos, iguales a los de la web (RESOURCE_LIMITS en app.js).
RESOURCE_LIMITS = {
    "preview": {"frames": 200, "pixels": 25_000_000},
    "process": {"frames": 500, "pixels": None},
    "output": {"frames": 500, "pixels": 50_000_000},
}


def max_keyframes(range_count: int, size: int, budget: str = "output") -> int:
    """Máximo de keyframes permitido, igual que maxKeyframesForBudget en la web."""
    limit = RESOURCE_LIMITS.get(budget, RESOURCE_LIMITS["preview"])
    pixel_cap = limit["pixels"] // (size * size) if limit["pixels"] else range_count
    return max(1, min(range_count, limit["frames"], pixel_cap))


def parse_color(text: str) -> tuple[int, int, int]:
    parts = text.split(",")
    if len(parts) != 3:
        raise argparse.ArgumentTypeError(
            f"'{text}' no es un color 'R,G,B' (ej. '0,255,0')"
        )
    try:
        rgb = tuple(int(c) for c in parts)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{text}' contiene valores no numéricos")
    if any(not 0 <= c <= 255 for c in rgb):
        raise argparse.ArgumentTypeError("cada canal debe estar entre 0 y 255")
    return rgb


def parse_offset(text: str) -> tuple[int, tuple[float, float]]:
    """'IDX:DX,DY' -> (index, (dx, dy)) de corrección manual por frame."""
    try:
        idx_part, coords = text.split(":", 1)
        dx, dy = (float(c) for c in coords.split(","))
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"'{text}' debe tener la forma 'IDX:DX,DY' (ej. '12:5,-3')"
        )
    return int(idx_part), (dx, dy)


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("video", type=Path, help="Ruta al vídeo de entrada")
    ap.add_argument("output", type=Path, help="Ruta de salida (PNG, .zip o .gif)")

    # --- rango y selección de frames (paso 2 de la web) ---
    ap.add_argument("--start", type=int, default=0,
                    help="Frame de entrada del rango (default 0)")
    ap.add_argument("--end", type=int, default=-1,
                    help="Frame de salida del rango (default: el último del vídeo)")
    ap.add_argument("--frames", type=int, default=None,
                    help="Nº de keyframes (default: todos los del rango dentro del "
                         "límite de recursos: 500 frames y 50M px de sprites)")
    ap.add_argument("--exclude", type=str, default="",
                    help="Índices de frame excluidos, separados por comas (ej. '3,7,9')")

    # --- chroma key (paso 3 de la web) ---
    ap.add_argument("--chroma", type=parse_color, default=(0, 255, 0),
                    help="Color del fondo chroma 'R,G,B' (default '0,255,0')")
    ap.add_argument("--tolerance", type=float, default=50,
                    help="Tolerancia del chroma key (0-100, default 50)")
    ap.add_argument("--feather", type=int, default=0,
                    help="Suavizado del borde alfa en px (0-50, default 0)")
    ap.add_argument("--crop", type=int, nargs=4, metavar=("X", "Y", "W", "H"),
                    default=None,
                    help="Área de captura en px del vídeo. Sin esto, se usa la "
                         "resolución completa del vídeo (igual que en la web)")

    # --- sprite y salida (pasos 3-5 de la web) ---
    ap.add_argument("--size", type=int, choices=(64, 128, 256, 512), default=256,
                    help="Tamaño de cada sprite en px (default 256)")
    ap.add_argument("--format", choices=("spritesheet", "individual", "gif"),
                    default="spritesheet",
                    help="'spritesheet': un PNG en cuadrícula (default). "
                         "'individual': .zip con un PNG por frame. 'gif': GIF animado.")
    ap.add_argument("--rows", type=int, default=None,
                    help="Filas de la cuadrícula (default: se ajusta a los frames)")
    ap.add_argument("--cols", type=int, default=None,
                    help="Columnas de la cuadrícula (default: se ajusta a los frames)")
    ap.add_argument("--margin", type=float, default=8,
                    help="Margen alrededor del sprite, %% del lado de la celda (0-40, default 8)")
    ap.add_argument("--no-pixel-art", action="store_true",
                    help="Reescalado suave (LANCZOS) en vez de pixel art nítido")
    ap.add_argument("--reverse", action="store_true",
                    help="Orden invertido (reverse)")
    ap.add_argument("--flip-h", action="store_true",
                    help="Flip horizontal (espejo)")
    ap.add_argument("--gif-fps", type=int, default=12,
                    help="FPS del GIF (1-60, default 12)")
    ap.add_argument("--offset", type=parse_offset, action="append", default=[],
                    metavar="IDX:DX,DY",
                    help="Corrección manual de posición para un frame concreto "
                         "(se puede repetir)")
    ap.add_argument("--preview", action="store_true",
                    help="Generar solo el primer keyframe procesado como PNG, "
                         "para probar los parámetros de chroma antes del sheet")

    args = ap.parse_args()

    if args.tolerance < 0 or args.tolerance > 100:
        ap.error("--tolerance debe estar entre 0 y 100")
    if not 0 <= args.feather <= 50:
        ap.error("--feather debe estar entre 0 y 50")
    if not 0 <= args.margin <= 40:
        ap.error("--margin debe estar entre 0 y 40")
    if not 1 <= args.gif_fps <= 60:
        ap.error("--gif-fps debe estar entre 1 y 60")
    if args.rows is not None and not 1 <= args.rows <= 50:
        ap.error("--rows debe estar entre 1 y 50")
    if args.cols is not None and not 1 <= args.cols <= 50:
        ap.error("--cols debe estar entre 1 y 50")
    if args.start < 0:
        ap.error("--start no puede ser negativo")
    if args.crop is not None:
        cx, cy, cw, ch = args.crop
        if cw <= 0 or ch <= 0 or cx < 0 or cy < 0:
            ap.error("--crop requiere W y H positivos y X, Y no negativos")

    if not args.video.exists():
        sys.exit(f"No existe el vídeo: {args.video}")

    try:
        with args.video.open("rb") as f:
            session = create_session(f, args.video.name)
    except (UploadTooLargeError, VideoTooLongError, ValueError) as e:
        sys.exit(f"Error al procesar el vídeo: {e}")

    try:
        end = session.frame_count - 1 if args.end < 0 else min(args.end, session.frame_count - 1)
        if end < args.start:
            sys.exit(f"Rango inválido: --start {args.start} es mayor que --end {end}")

        range_count = end - args.start + 1
        limit = max_keyframes(range_count, args.size)
        keyframe_count = args.frames if args.frames is not None else limit
        if args.frames is not None and args.frames > limit:
            print(f"Aviso: pediste {args.frames} frames, el máximo permitido es {limit}; "
                  f"se limita a {limit}.")
            keyframe_count = limit

        excluded = [int(x) for x in args.exclude.split(",") if x.strip()]

        params = ProcessParams(
            start=args.start,
            end=end,
            keyframe_count=keyframe_count,
            chroma_r=args.chroma[0],
            chroma_g=args.chroma[1],
            chroma_b=args.chroma[2],
            tolerance=args.tolerance,
            feather=args.feather,
            size=args.size,
            output_mode=args.format,
            rows=args.rows or 1,
            cols=args.cols or 1,
            excluded=excluded,
            reverse=args.reverse,
            flip_h=args.flip_h,
            pixel_art=not args.no_pixel_art,
            margin=args.margin,
            crop_x=args.crop[0] if args.crop else 0,
            crop_y=args.crop[1] if args.crop else 0,
            crop_w=args.crop[2] if args.crop else 0,
            crop_h=args.crop[3] if args.crop else 0,
            gif_fps=args.gif_fps,
            frame_offsets=dict(args.offset),
        )

        print(f"Procesando {session.frame_count} frames "
              f"({session.width}x{session.height}, {session.fps:.2f} fps) ...")
        print(f"Chroma {args.chroma[0]},{args.chroma[1]},{args.chroma[2]} "
              f"· tolerancia {args.tolerance} · feather {args.feather}px "
              f"· recorte {args.crop[0] if args.crop else 0},{args.crop[1] if args.crop else 0},"
              f"{args.crop[2] if args.crop else session.width},"
              f"{args.crop[3] if args.crop else session.height} (resolución del vídeo por defecto)")

        sprites = process_pipeline(session, params)
        if not sprites:
            sys.exit("No se detectó ningún sprite: revisa --chroma y --tolerance "
                     "antes de generar la salida.")

        images = [img for _, img in sprites]

        if args.preview:
            images[0].save(args.output)
            print(f"Preview (frame {sprites[0][0]}) guardado en: {args.output}. "
                  "Ajusta --chroma / --tolerance / --feather y vuelve a probar.")
            return

        # Cuadrícula: si no se indican, se ajusta a los frames (igual que la web).
        n = len(images)
        if args.rows is None or args.cols is None:
            cols = max(1, math.ceil(math.sqrt(n)))
            rows = max(1, math.ceil(n / cols))
        else:
            rows, cols = args.rows, args.cols

        if args.format == "spritesheet":
            if n > rows * cols:
                sys.exit(f"La cuadrícula {rows}x{cols} no puede contener {n} frames; "
                         "aumenta --rows/--cols o reduce --frames")
            sheet = build_spritesheet(images, rows, cols, args.size)
            out = args.output if args.output.suffix == ".png" else args.output.with_suffix(".png")
            sheet.save(out)
            print(f"Sprite sheet guardado en: {out} "
                  f"({cols * args.size}x{rows * args.size}px, {n} sprites)")
        elif args.format == "individual":
            out = args.output if args.output.suffix == ".zip" else args.output.with_suffix(".zip")
            out.write_bytes(build_zip(images))
            print(f"{n} PNGs individuales guardados en: {out}")
        else:  # gif
            out = args.output if args.output.suffix == ".gif" else args.output.with_suffix(".gif")
            out.write_bytes(build_gif(images, args.gif_fps))
            print(f"GIF animado guardado en: {out} ({n} frames a {args.gif_fps} fps)")
    finally:
        delete_session(session.id)


if __name__ == "__main__":
    main()
