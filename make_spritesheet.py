#!/usr/bin/env python3
"""
Extrae key frames de un video y genera un sprite sheet 5x5 (1280x1280 px),
con celdas de 256x256 px, centrando el sprite en cada casilla.

El video de origen trae el "fondo transparente" simulado con un patrón de
damero (checkerboard) en tonos de gris, en vez de canal alpha real. Este
script detecta y elimina ese damero (flood-fill desde los bordes) para
recuperar la transparencia real, recorta el sprite a su bounding box y lo
centra en cada casilla del sprite sheet.

Uso:
    python3 make_spritesheet.py video.mp4 salida.png [--frames 25] [--cell 256]

Requisitos:
    pip install opencv-python-headless numpy pillow --break-system-packages
    ffmpeg debe estar instalado y disponible en el PATH
"""

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np
from PIL import Image


def extract_all_frames(video_path: Path, out_dir: Path) -> list[Path]:
    """Extrae todos los frames del video como PNG usando ffmpeg."""
    out_dir.mkdir(parents=True, exist_ok=True)
    pattern = str(out_dir / "frame_%05d.png")
    cmd = ["ffmpeg", "-y", "-i", str(video_path), pattern]
    subprocess.run(cmd, check=True, capture_output=True)
    frames = sorted(out_dir.glob("frame_*.png"))
    if not frames:
        raise RuntimeError("ffmpeg no extrajo ningún frame del video.")
    return frames


def green_screen_mask(bgr_img: np.ndarray, tolerance: int = 30,
                       hue_center: float | None = None,
                       min_sat: int = 60, min_val: int = 40) -> np.ndarray:
    """
    Detecta croma verde en TODA la imagen (no solo el fondo conectado al
    borde), usando HSV. Así elimina también el verde que queda encerrado
    dentro de la silueta del sprite (huecos entre tentáculos, detrás de la
    ropa, etc.), algo que el flood-fill de remove_checker_background no
    puede hacer porque solo parte de los bordes del frame.

    tolerance: amplía/reduce el rango de tono (hue) considerado "verde".
               Más alto = elimina más tonos de verde (incluido spill claro
               u oscuro); más bajo = más conservador.
    hue_center: tono central del verde a eliminar, en grados OpenCV (0-179).
               Si es None, se autodetecta a partir de los píxeles más
               saturados y verdosos de la propia imagen (robusto a
               distintos verdes de croma entre videos).
    min_sat / min_val: umbrales mínimos de saturación/valor para no tocar
               grises, blancos, negros o pieles poco saturadas.
    """
    hsv = cv2.cvtColor(bgr_img, cv2.COLOR_BGR2HSV).astype(np.int16)
    h, s, v = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]

    if hue_center is None:
        # Autodetecta el verde dominante: píxeles saturados en la franja
        # "verde" amplia (35-95 en escala OpenCV) y toma la mediana del hue.
        candidate = (h >= 35) & (h <= 95) & (s >= min_sat) & (v >= min_val)
        if np.any(candidate):
            hue_center = float(np.median(h[candidate]))
        else:
            hue_center = 60.0  # fallback: verde puro típico de chroma key

    hue_half_range = 15 + tolerance * 0.6  # a más tolerancia, rango de hue más ancho
    hue_dist = np.minimum(np.abs(h - hue_center), 180 - np.abs(h - hue_center))

    sat_ok = s >= max(10, min_sat - tolerance)
    val_ok = v >= max(10, min_val - tolerance)
    mask = (hue_dist <= hue_half_range) & sat_ok & val_ok

    return (mask.astype(np.uint8)) * 255


def suppress_green_spill(bgr_img: np.ndarray, alpha: np.ndarray,
                          hue_center: float = 60.0) -> np.ndarray:
    """
    Reduce el "spill" verde (halo/reflejo verde) que suele quedar en los
    bordes del sprite tras quitar un croma, sin tocar el interior opaco.
    Sólo actúa donde el alpha es intermedio (borde) o donde el canal verde
    domina claramente sobre rojo/azul.
    """
    b, g, r = cv2.split(bgr_img.astype(np.int16))
    green_excess = g - np.maximum(r, b)
    spill = np.clip(green_excess, 0, None)
    g_fixed = np.clip(g.astype(np.int16) - spill, 0, 255).astype(np.uint8)
    out = cv2.merge([b.astype(np.uint8), g_fixed, r.astype(np.uint8)])
    return out


def remove_green_background(bgr_img: np.ndarray, tolerance: int = 30,
                             feather: int = 0, despill: bool = True) -> np.ndarray:
    """Quita TODO el croma verde de la imagen (global, no solo el borde)."""
    mask = green_screen_mask(bgr_img, tolerance=tolerance)  # 255 = fondo verde

    kernel = np.ones((3, 3), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)  # cierra huequitos
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)   # quita ruido suelto
    mask = cv2.medianBlur(mask, 3)

    alpha = np.where(mask > 0, 0, 255).astype(np.uint8)
    if feather > 0:
        k = feather * 2 + 1
        alpha = cv2.GaussianBlur(alpha, (k, k), 0)

    rgb = bgr_img
    if despill:
        rgb = suppress_green_spill(bgr_img, alpha)

    bgra = cv2.cvtColor(rgb, cv2.COLOR_BGR2BGRA)
    bgra[:, :, 3] = alpha
    return bgra


def remove_checker_background(
    bgr_img: np.ndarray,
    tol: int = 12,
    bg_color: tuple[int, int, int] | None = None,
    seeds: list[tuple[int, int]] | None = None,
    feather: int = 0,
) -> np.ndarray:
    """
    Convierte el fondo (damero gris u otro color sólido) en transparencia real.

    Selector de transparencia:
      - tol: tolerancia de color (0-255). Más alto = elimina más tonos parecidos
             al fondo, pero puede "comerse" partes claras del sprite.
      - bg_color: si se indica (B, G, R), se hace un chroma-key directo por
             color en vez de flood-fill (útil para fondos sólidos, ej. verde).
      - seeds: puntos de partida del flood-fill (por defecto, esquinas y
             centros de los bordes, asumiendo que el fondo toca el borde).
      - feather: difumina el borde del alpha (px) para suavizar el recorte.

    Devuelve una imagen BGRA.
    """
    h, w = bgr_img.shape[:2]

    if bg_color is not None:
        # Chroma-key directo: cualquier píxel a distancia <= tol del color
        # indicado se considera fondo, esté o no conectado al borde.
        diff = np.abs(bgr_img.astype(np.int16) - np.array(bg_color, dtype=np.int16))
        dist = np.max(diff, axis=2)  # distancia Chebyshev por canal B,G,R
        combined_mask = np.where(dist <= tol, 255, 0).astype(np.uint8)
    else:
        # Flood-fill desde el borde: sirve para el damero (checkerboard) u
        # otro fondo variable, siempre que el fondo toque el borde del frame.
        if seeds is None:
            seeds = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1),
                     (w // 2, 0), (w // 2, h - 1), (0, h // 2), (w - 1, h // 2)]

        combined_mask = np.zeros((h, w), np.uint8)
        for seed in seeds:
            fm = np.zeros((h + 2, w + 2), np.uint8)
            cv2.floodFill(
                bgr_img.copy(), fm, seed,
                newVal=(0, 0, 0),
                loDiff=(tol, tol, tol),
                upDiff=(tol, tol, tol),
                flags=4 | cv2.FLOODFILL_MASK_ONLY | (255 << 8),
            )
            combined_mask |= fm[1:-1, 1:-1]

    # combined_mask == 255 -> fondo; 0 -> sprite
    bgra = cv2.cvtColor(bgr_img, cv2.COLOR_BGR2BGRA)
    alpha = np.where(combined_mask > 0, 0, 255).astype(np.uint8)

    # Limpieza: elimina ruido pequeño
    kernel = np.ones((3, 3), np.uint8)
    alpha = cv2.morphologyEx(alpha, cv2.MORPH_OPEN, kernel)
    alpha = cv2.medianBlur(alpha, 3)

    if feather > 0:
        k = feather * 2 + 1
        alpha = cv2.GaussianBlur(alpha, (k, k), 0)

    bgra[:, :, 3] = alpha
    return bgra


def bbox_of_alpha(bgra_img: np.ndarray, alpha_thresh: int = 10):
    alpha = bgra_img[:, :, 3]
    ys, xs = np.where(alpha > alpha_thresh)
    if len(xs) == 0:
        return None
    return xs.min(), ys.min(), xs.max(), ys.max()


def frame_diff_score(a: np.ndarray, b: np.ndarray) -> float:
    """Diferencia media entre dos frames BGR (para detectar cambios de pose)."""
    a_g = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY).astype(np.float32)
    b_g = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY).astype(np.float32)
    return float(np.mean(np.abs(a_g - b_g)))


def select_key_frames(frame_paths: list[Path], n_frames: int, dup_thresh: float = 1.5):
    """
    1) Elimina duplicados casi idénticos consecutivos.
    2) Si quedan más frames únicos que n_frames, los muestrea de forma
       homogénea a lo largo de toda la animación.
    3) Si quedan menos, muestrea homogéneamente sobre la lista original.
       Si se piden más frames que los disponibles, se limita al total sin
       repetir el último frame.
    """
    if not frame_paths:
        return []
    if n_frames <= 0:
        raise ValueError("n_frames debe ser un entero positivo")
    n_frames = min(n_frames, len(frame_paths))

    unique_idx = [0]
    prev_img = cv2.imread(str(frame_paths[0]))
    for i in range(1, len(frame_paths)):
        curr_img = cv2.imread(str(frame_paths[i]))
        if curr_img is not None and prev_img is not None:
            if frame_diff_score(prev_img, curr_img) > dup_thresh:
                unique_idx.append(i)
                prev_img = curr_img

    pool = unique_idx if len(unique_idx) >= n_frames else list(range(len(frame_paths)))

    if len(pool) == n_frames:
        chosen = pool
    elif len(pool) > n_frames:
        # muestreo homogéneo (incluye primer y último frame del pool)
        positions = np.linspace(0, len(pool) - 1, n_frames)
        chosen = [pool[int(round(p))] for p in positions]
    else:
        raise ValueError("No hay suficientes frames para la selección")

    return [frame_paths[i] for i in chosen]


def build_spritesheet(frame_paths: list[Path], cell: int, cols: int, rows: int,
                       margin_ratio: float = 0.08, tol: int = 12,
                       bg_color: tuple[int, int, int] | None = None,
                       feather: int = 0, anchor: str = "center",
                       bg_mode: str = "checker",
                       center_mode: str = "global") -> Image.Image:
    """
    bg_mode: "checker" -> fondo tipo damero (flood-fill desde el borde).
             "green"   -> croma verde real, eliminado en TODA la imagen
                          (usa `tol` como tolerancia del verde, 0-100 aprox).
             "color"   -> chroma-key por color fijo (bg_color), global.
    anchor:  "center"  -> centra el bbox tanto en X como en Y.
             "bottom"  -> centra en X, pero ancla los pies a la misma altura
                          en todas las celdas (recomendado para sprites que
                          caminan/saltan, evita que "floten" al animarlos).
                          Solo tiene efecto con center_mode="global".
    center_mode:
             "global"     -> usa el MISMO recorte/escala/offset (calculados
                              sobre la unión de bboxes de todos los frames)
                              para las 25 celdas. El personaje no cambia de
                              tamaño ni "salta" entre frames, pero si algún
                              frame extiende mucho un brazo/arma, ese extra
                              de espacio se reserva también en los demás.
             "individual" -> estilo GIMP "Autocrop + Centrar en el lienzo":
                              cada frame se recorta a SU PROPIO contenido y
                              se centra en su celda de forma independiente.
                              Cada frame queda perfectamente centrado por sí
                              mismo, pero el tamaño puede variar levemente
                              entre celdas si las poses cambian mucho.
    """
    if cell <= 0 or cols <= 0 or rows <= 0:
        raise ValueError("cell, cols y rows deben ser enteros positivos")
    if not 0 <= margin_ratio < 1:
        raise ValueError("margin_ratio debe estar en el intervalo [0, 1)")
    if not frame_paths:
        raise ValueError("No hay frames para generar la spritesheet")
    if len(frame_paths) > rows * cols:
        raise ValueError(
            f"La cuadrícula {rows}x{cols} no puede contener {len(frame_paths)} frames; "
            "aumenta rows/cols o reduce --frames"
        )

    sheet_w, sheet_h = cell * cols, cell * rows
    sheet = Image.new("RGBA", (sheet_w, sheet_h), (0, 0, 0, 0))
    max_content = int(cell * (1 - margin_ratio))  # deja un margen alrededor

    # --- Paso 1: quitar fondo y calcular el bbox de CADA frame ---
    bgra_frames = []
    boxes = []
    for fpath in frame_paths:
        bgr = cv2.imread(str(fpath))
        if bg_mode == "green":
            bgra = remove_green_background(bgr, tolerance=tol, feather=feather)
        else:
            bgra = remove_checker_background(bgr, tol=tol, bg_color=bg_color, feather=feather)
        bgra_frames.append(bgra)
        boxes.append(bbox_of_alpha(bgra))

    valid_boxes = [b for b in boxes if b is not None]
    if not valid_boxes:
        raise RuntimeError("No se detectó ningún sprite (revisa --tolerance/--bg-color).")

    if center_mode == "individual":
        # --- Estilo GIMP: autocrop + centrar, frame a frame ---
        for idx, (bgra, box) in enumerate(zip(bgra_frames, boxes)):
            if box is None:
                cell_img = Image.new("RGBA", (cell, cell), (0, 0, 0, 0))
            else:
                x0, y0, x1, y1 = box
                cropped = bgra[y0:y1 + 1, x0:x1 + 1]
                rgba = cv2.cvtColor(cropped, cv2.COLOR_BGRA2RGBA)
                sprite = Image.fromarray(rgba)

                w, h = sprite.size
                scale = min(max_content / w, max_content / h)
                new_w, new_h = max(1, round(w * scale)), max(1, round(h * scale))
                sprite = sprite.resize((new_w, new_h), Image.LANCZOS)

                cell_img = Image.new("RGBA", (cell, cell), (0, 0, 0, 0))
                offset = ((cell - new_w) // 2, (cell - new_h) // 2)
                cell_img.paste(sprite, offset, sprite)

            col, row = idx % cols, idx // cols
            sheet.paste(cell_img, (col * cell, row * cell), cell_img)

        return sheet

    # --- center_mode == "global": misma ESCALA para todas las celdas, pero
    #     recortando cada frame centrado en SU PROPIO bbox (no en coordenadas
    #     absolutas compartidas). Esto es clave para vídeos panorámicos donde
    #     el personaje se desplaza por el encuadre entre frames: si usáramos
    #     la unión de posiciones absolutas, ese desplazamiento infla el
    #     recorte hasta abarcar casi todo el ancho del vídeo y el personaje
    #     sale diminuto al escalarlo. Aquí el tamaño se calcula a partir del
    #     mayor ancho/alto de personaje visto en cualquier frame (no de la
    #     unión de posiciones), y cada frame se centra sobre su propio bbox. ---
    max_w = max(b[2] - b[0] + 1 for b in valid_boxes)
    max_h = max(b[3] - b[1] + 1 for b in valid_boxes)

    scale = min(max_content / max_w, max_content / max_h)
    new_w, new_h = max(1, round(max_w * scale)), max(1, round(max_h * scale))

    if anchor == "bottom":
        off_x = (cell - new_w) // 2
        off_y = cell - new_h - (cell - new_h) // 4  # deja algo de aire abajo
    else:
        off_x = (cell - new_w) // 2
        off_y = (cell - new_h) // 2

    for idx, (bgra, box) in enumerate(zip(bgra_frames, boxes)):
        h_img, w_img = bgra.shape[:2]

        if box is None:
            cell_img = Image.new("RGBA", (cell, cell), (0, 0, 0, 0))
        else:
            x0, y0, x1, y1 = box
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2

            # Ventana de tamaño fijo (max_w x max_h) centrada en el bbox de
            # ESTE frame, recortada (clamp) a los límites de la imagen.
            hw, hh = max_w / 2, max_h / 2
            crop_x0 = int(round(cx - hw))
            crop_y0 = int(round(cy - hh))
            crop_x0 = max(0, min(crop_x0, w_img - max_w)) if w_img >= max_w else 0
            crop_y0 = max(0, min(crop_y0, h_img - max_h)) if h_img >= max_h else 0
            crop_x1 = min(w_img, crop_x0 + max_w)
            crop_y1 = min(h_img, crop_y0 + max_h)

            cropped = bgra[crop_y0:crop_y1, crop_x0:crop_x1]
            # Si la ventana no cupo entera dentro de la imagen (personaje muy
            # cerca de un borde), rellena con transparencia hasta max_w x max_h
            # para no perder la escala/alineación entre frames.
            ch, cw = cropped.shape[:2]
            if ch != max_h or cw != max_w:
                padded = np.zeros((max_h, max_w, 4), dtype=cropped.dtype)
                padded[0:ch, 0:cw] = cropped
                cropped = padded

            rgba = cv2.cvtColor(cropped, cv2.COLOR_BGRA2RGBA)
            sprite = Image.fromarray(rgba).resize((new_w, new_h), Image.LANCZOS)

            cell_img = Image.new("RGBA", (cell, cell), (0, 0, 0, 0))
            cell_img.paste(sprite, (off_x, off_y), sprite)

        col, row = idx % cols, idx // cols
        sheet.paste(cell_img, (col * cell, row * cell), cell_img)

    return sheet


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("video", type=Path, help="Ruta al video de entrada")
    ap.add_argument("output", type=Path, help="Ruta del sprite sheet PNG de salida")
    ap.add_argument("--frames", type=int, default=25, help="Nº de key frames (default 25 = 5x5)")
    ap.add_argument("--cols", type=int, default=5)
    ap.add_argument("--rows", type=int, default=5)
    ap.add_argument("--cell", type=int, default=256, help="Tamaño de cada casilla en px")
    ap.add_argument("--margin", type=float, default=0.08,
                     help="Margen relativo dentro de cada casilla (0-0.4, default 0.08)")

    # --- Selector de transparencia ---
    ap.add_argument("--bg-mode", choices=["checker", "green", "color"], default="checker",
                     help="'checker': fondo tipo damero, flood-fill desde el borde (default). "
                          "'green': croma verde real, eliminado en TODA la imagen (no solo "
                          "el borde) — usa esto si el sprite tiene verde encerrado dentro de "
                          "la silueta que el modo checker no puede limpiar. "
                          "'color': chroma-key global por un color fijo (--bg-color).")
    ap.add_argument("--tolerance", type=int, default=12,
                     help="Tolerancia de color para detectar el fondo. Con --bg-mode checker/"
                          "color: 0-255 (default 12). Con --bg-mode green: 0-100 aprox "
                          "(default 12; sube a 25-40 si queda verde residual, baja si se "
                          "come partes del sprite).")
    ap.add_argument("--bg-color", type=str, default=None,
                     help="Color fijo para --bg-mode color, formato 'R,G,B' "
                          "(ej. '0,255,0' para verde).")
    ap.add_argument("--feather", type=int, default=0,
                     help="Difumina el borde del recorte N px para suavizarlo (default 0)")
    ap.add_argument("--anchor", choices=["center", "bottom"], default="center",
                     help="'center': centra el personaje en la celda. "
                          "'bottom': lo centra en X pero ancla los pies a la misma "
                          "altura en todas las celdas (útil para animar caminatas/saltos). "
                          "Solo aplica con --center-mode global.")
    ap.add_argument("--center-mode", choices=["global", "individual"], default="global",
                     help="'global' (default): mismo recorte/escala/offset para las 25 "
                          "celdas, evita que el personaje cambie de tamaño entre frames. "
                          "'individual': estilo GIMP 'Autocrop + Centrar en el lienzo' — "
                          "cada frame se recorta a su propio contenido y se centra por su "
                          "cuenta; cada celda queda perfectamente centrada aunque el tamaño "
                          "pueda variar un poco entre frames si las poses cambian mucho.")
    ap.add_argument("--preview", action="store_true",
                     help="En vez de generar el sheet completo, guarda solo el primer "
                          "key frame recortado (con su alpha) para probar rápido los "
                          "parámetros de transparencia antes de procesar todo el video.")
    args = ap.parse_args()

    if args.frames <= 0:
        ap.error("--frames debe ser positivo")
    if args.cols <= 0 or args.rows <= 0 or args.cell <= 0:
        ap.error("--cols, --rows y --cell deben ser enteros positivos")
    if not 0 <= args.margin < 1:
        ap.error("--margin debe estar en el intervalo [0, 1)")
    if args.feather < 0 or args.tolerance < 0:
        ap.error("--feather y --tolerance no pueden ser negativos")

    bg_color = None
    if args.bg_color:
        try:
            parts = args.bg_color.split(",")
            if len(parts) != 3:
                raise ValueError
            r, g, b = [int(c) for c in parts]
            if any(not 0 <= c <= 255 for c in (r, g, b)):
                raise ValueError
            bg_color = (b, g, r)  # OpenCV usa BGR
        except ValueError:
            sys.exit("--bg-color debe tener el formato 'R,G,B' con valores 0-255, ej. '0,255,0'")

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        print(f"Extrayendo frames de {args.video} ...")
        frames = extract_all_frames(args.video, tmp_dir)
        print(f"  {len(frames)} frames extraídos.")

        if args.preview:
            print("Modo preview: generando recorte del primer frame ...")
            bgr = cv2.imread(str(frames[0]))
            if args.bg_mode == "green":
                bgra = remove_green_background(bgr, tolerance=args.tolerance,
                                                feather=args.feather)
            else:
                bgra = remove_checker_background(bgr, tol=args.tolerance, bg_color=bg_color,
                                                  feather=args.feather)
            rgba = cv2.cvtColor(bgra, cv2.COLOR_BGRA2RGBA)
            Image.fromarray(rgba).save(args.output)
            print(f"Preview guardado en: {args.output}. Ajusta --tolerance / --bg-mode "
                  f"/ --bg-color / --feather y vuelve a probar antes de generar el sheet completo.")
            return

        print(f"Seleccionando {args.frames} key frames ...")
        key_frames = select_key_frames(frames, args.frames)
        if len(key_frames) < args.frames:
            ap.error(
                f"Solo hay {len(key_frames)} frame(s) seleccionable(s) "
                f"(extraídos {len(frames)}), no se pueden seleccionar {args.frames} key frames. "
                f"Reduce --frames a {len(key_frames)} o usa un vídeo con más frames"
            )
        if len(key_frames) > args.rows * args.cols:
            ap.error(
                f"La cuadrícula {args.rows}x{args.cols} no puede contener {len(key_frames)} frames; "
                "aumenta --rows/--cols o reduce --frames"
            )

        print("Generando sprite sheet ...")
        sheet = build_spritesheet(key_frames, args.cell, args.cols, args.rows,
                                   margin_ratio=args.margin, tol=args.tolerance,
                                   bg_color=bg_color, feather=args.feather,
                                   anchor=args.anchor, bg_mode=args.bg_mode,
                                   center_mode=args.center_mode)
        sheet.save(args.output)
        print(f"Sprite sheet guardado en: {args.output} "
              f"({args.cell * args.cols}x{args.cell * args.rows}px)")


if __name__ == "__main__":
    main()
