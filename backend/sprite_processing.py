"""Pipeline de procesado del servidor web, adaptado de make_spritesheet.py:
selección de keyframes (saltando duplicados casi idénticos), chroma key +
supresión de spill, recorte manual y composición de sprites.
Funciones puras reutilizadas tanto por /preview como por /generate para
garantizar que ambos produzcan exactamente el mismo resultado.
"""

from __future__ import annotations

import io
import zipfile
from typing import Callable

import cv2
import numpy as np
from PIL import Image


def frame_diff_score(a: np.ndarray, b: np.ndarray) -> float:
    """Diferencia media entre dos frames BGR (para detectar cambios de pose).
    Igual que make_spritesheet.py."""
    a_g = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY).astype(np.float32)
    b_g = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY).astype(np.float32)
    return float(np.mean(np.abs(a_g - b_g)))


def _evenly_spaced_indices(pool_size: int, count: int) -> list[int]:
    """Elige `count` índices únicos y crecientes en [0, pool_size).

    Reparte con np.linspace + redondeo, pero a diferencia de un
    `sorted(set(...))` directo, corrige las colisiones de redondeo (dos
    posiciones distintas que redondean al mismo entero, algo frecuente con el
    "banker's rounding" de Python en los .5) empujando el índice repetido al
    siguiente hueco libre. Así siempre devuelve exactamente `count` índices
    en vez de menos, que era el bug: antes esas colisiones simplemente se
    perdían al deduplicar con set().
    """
    if count >= pool_size:
        return list(range(pool_size))
    positions = np.linspace(0, pool_size - 1, count)
    chosen = []
    last = -1
    for p in positions:
        idx = max(int(round(p)), last + 1)
        chosen.append(idx)
        last = idx
    overflow = chosen[-1] - (pool_size - 1)
    if overflow > 0:
        for i in range(len(chosen) - 1, -1, -1):
            chosen[i] -= overflow
            if i == 0 or chosen[i] > chosen[i - 1]:
                break
    return chosen


def select_keyframes(
    start: int,
    end: int,
    requested_count: int,
    frame_loader: Callable[[int], np.ndarray | None] | None = None,
    dup_thresh: float = 1.5,
) -> list[int]:
    """Elige `requested_count` índices de frame dentro de [start, end].

    Si se da `frame_loader` (idx -> imagen BGR), primero descarta frames casi
    idénticos consecutivos (igual que make_spritesheet.py) para no malgastar
    el muestreo en tramos estáticos, y reparte el resto de forma homogénea
    sobre ese conjunto "único" (si quedan menos únicos que los pedidos,
    muestrea sobre el rango completo). Sin `frame_loader`, muestrea de forma
    uniforme por índice.
    """
    total = end - start + 1
    if total <= 0:
        return []
    requested_count = max(1, min(requested_count, total))
    indices = list(range(start, end + 1))
    if requested_count >= total:
        return indices

    if frame_loader is None:
        return [start + i for i in _evenly_spaced_indices(total, requested_count)]

    unique = [indices[0]]
    prev_img = frame_loader(indices[0])
    for idx in indices[1:]:
        img = frame_loader(idx)
        if prev_img is None or img is None or frame_diff_score(prev_img, img) > dup_thresh:
            unique.append(idx)
            prev_img = img

    pool = unique if len(unique) >= requested_count else indices
    if len(pool) == requested_count:
        return pool
    return [pool[i] for i in _evenly_spaced_indices(len(pool), requested_count)]


def suppress_spill(frame_bgr: np.ndarray, chroma_rgb: tuple[int, int, int]) -> np.ndarray:
    """Reduce el halo/reflejo del color chroma (remove_chroma_background solo
    lo aplica en la franja junto al fondo). Adaptado de suppress_green_spill de
    make_spritesheet.py, generalizado a cualquier color de chroma (no solo
    verde): solo actúa donde el canal dominante del chroma supera claramente
    a los otros dos."""
    chroma_bgr = (chroma_rgb[2], chroma_rgb[1], chroma_rgb[0])
    c_sorted = sorted(chroma_bgr, reverse=True)
    if c_sorted[0] - c_sorted[1] < 15:
        # Acromático (negro, gris o blanco): no aplicar despill para no teñir el sprite
        return frame_bgr

    dominant = int(np.argmax(chroma_bgr))
    other_a, other_b = [c for c in range(3) if c != dominant]

    channels = frame_bgr.astype(np.int16)
    other_max = np.maximum(channels[..., other_a], channels[..., other_b])
    excess = np.clip(channels[..., dominant] - other_max, 0, None)

    out = channels.copy()
    out[..., dominant] = np.clip(channels[..., dominant] - excess, 0, 255)
    return out.astype(np.uint8)


def remove_chroma_background(
    frame_bgr: np.ndarray,
    chroma_rgb: tuple[int, int, int],
    tolerance: float,
    feather_px: int,
    despill: bool = True,
) -> np.ndarray:
    """Quita el color chroma elegido con el cuentagotas, en TODA la imagen
    (no solo el fondo conectado al borde). Un píxel es fondo si se parece al
    color escogido en tono (hue) Y en saturación Y en brillo: comparar solo
    el tono se comía también los verdes del personaje (p.ej. un verde oliva
    oscuro tiene el mismo tono que el croma pero mucha menos saturación y
    brillo). La tolerancia (0-100) ensancha los tres márgenes a la vez.
    Limpieza morfológica, supresión de spill en el borde y feather opcional.
    Devuelve una imagen BGRA."""
    hsv = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2HSV).astype(np.float32)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]

    chroma_bgr = np.uint8([[[chroma_rgb[2], chroma_rgb[1], chroma_rgb[0]]]])
    target_h, target_s, target_v = (float(c) for c in cv2.cvtColor(chroma_bgr, cv2.COLOR_BGR2HSV)[0, 0])

    t = tolerance / 100.0
    diff = np.abs(h - target_h)
    hue_dist = np.minimum(diff, 180.0 - diff)  # distancia circular de hue, 0-90
    hue_ok = hue_dist <= 6.0 + 30.0 * t
    # Saturación y brillo: se admite el croma algo más apagado u oscuro que la
    # muestra (sombras, iluminación desigual), pero no un color mucho más
    # apagado/oscuro, que es lo que distingue al personaje del fondo.
    sat_ok = s >= target_s * max(0.1, 0.75 - 0.6 * t)
    val_ok = v >= target_v * max(0.1, 0.6 - 0.5 * t)
    mask = hue_ok & sat_ok & val_ok  # True = fondo (chroma)

    mask_u8 = (mask.astype(np.uint8)) * 255
    kernel = np.ones((3, 3), np.uint8)
    mask_u8 = cv2.morphologyEx(mask_u8, cv2.MORPH_CLOSE, kernel)  # cierra huequitos
    mask_u8 = cv2.morphologyEx(mask_u8, cv2.MORPH_OPEN, kernel)   # quita ruido suelto
    mask_u8 = cv2.medianBlur(mask_u8, 3)

    alpha = np.where(mask_u8 > 0, 0, 255).astype(np.uint8)
    if feather_px > 0:
        k = feather_px * 2 + 1
        alpha = cv2.GaussianBlur(alpha, (k, k), 0)

    # El despill solo se aplica en una franja junto al fondo (donde está el
    # halo del croma), no en el interior del personaje: aplicarlo a toda la
    # imagen agrisaba cualquier parte verde del personaje.
    if despill:
        ring = 2 + feather_px
        kernel_3x3 = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
        near_bg = cv2.dilate(mask_u8, kernel_3x3, iterations=ring) > 0
        despilled = frame_bgr.copy()
        despilled[near_bg] = suppress_spill(frame_bgr, chroma_rgb)[near_bg]
    else:
        despilled = frame_bgr

    bgra = cv2.cvtColor(despilled, cv2.COLOR_BGR2BGRA)
    bgra[:, :, 3] = alpha
    return bgra


def bounding_box(alpha: np.ndarray, threshold: int = 10) -> tuple[int, int, int, int] | None:
    mask = (alpha > threshold).astype(np.uint8)
    x, y, w, h = cv2.boundingRect(mask)
    if w == 0 or h == 0:
        return None
    return x, y, x + w, y + h


def alpha_centroid(alpha: np.ndarray, threshold: int = 128) -> tuple[float, float] | None:
    """Centro de masa (x, y) del personaje. Más estable que el centro de la
    caja envolvente: un brazo o una pierna estirados mueven mucho la caja
    pero poco el centro de masa."""
    m = cv2.moments((alpha >= threshold).astype(np.uint8), binaryImage=True)
    if m["m00"] <= 0:
        return None
    return m["m10"] / m["m00"], m["m01"] / m["m00"]


def stabilization_shifts(
    alphas: dict[int, np.ndarray],
    mode: str,
    ref_centroid: tuple[float, float] | None,
    reference_ids: list[int] | None = None,
) -> dict[int, tuple[int, int]]:
    """Desplazamiento (dx, dy) en px de vídeo que hay que aplicar al recorte
    de cada frame para que siga al personaje cuando la cámara se mueve.

    Se compara el centro de masa de cada frame con el de referencia
    (`ref_centroid`, normalmente el frame donde se dibujó el recorte; si no
    hay, la mediana de `reference_ids`). Frames sin personaje: sin
    desplazamiento."""
    if mode not in ("x", "xy"):
        return {}
    centroids = {idx: alpha_centroid(a) for idx, a in alphas.items()}
    if ref_centroid is None:
        pts = [centroids[i] for i in (reference_ids or list(alphas)) if centroids.get(i) is not None]
        if not pts:
            return {}
        ref_centroid = (float(np.median([p[0] for p in pts])), float(np.median([p[1] for p in pts])))
    shifts: dict[int, tuple[int, int]] = {}
    for idx, c in centroids.items():
        if c is None:
            shifts[idx] = (0, 0)
            continue
        dx = round(c[0] - ref_centroid[0])
        dy = round(c[1] - ref_centroid[1]) if mode == "xy" else 0
        shifts[idx] = (dx, dy)
    return shifts


def _reference_centroid(session, params, alphas: dict[int, np.ndarray]) -> tuple[float, float] | None:
    """Centro de masa del frame de referencia (`stabilize_ref`), usando la
    máscara ya calculada si ese frame está entre los procesados."""
    ref = getattr(params, "stabilize_ref", None)
    if ref is None or not (params.start <= ref <= params.end):
        return None
    alpha = alphas.get(ref)
    if alpha is None:
        frame = cv2.imread(str(session.frame_path(ref)))
        if frame is None:
            return None
        chroma_rgb = (params.chroma_r, params.chroma_g, params.chroma_b)
        alpha = remove_chroma_background(frame, chroma_rgb, params.tolerance, params.feather, despill=False)[:, :, 3]
    return alpha_centroid(alpha)


def _shift_rect(rect: tuple[int, int, int, int], d: tuple[int, int]) -> tuple[int, int, int, int]:
    return rect[0] + d[0], rect[1] + d[1], rect[2] + d[0], rect[3] + d[1]


# Margen relativo dentro de cada celda, igual que make_spritesheet.py
# (--margin, default 0.08): deja un poco de aire alrededor del sprite.
MARGIN_RATIO = 0.08


def compose_sprite(
    frame_bgr: np.ndarray,
    alpha: np.ndarray,
    crop_box: tuple[int, int, int, int],
    canvas_size: int,
    flip_h: bool = False,
    pixel_art: bool = False,
    offset_adjust: tuple[float, float] = (0.0, 0.0),
    target_size: tuple[int, int] | None = None,
    margin: float = MARGIN_RATIO,
) -> Image.Image:
    """`offset_adjust` es una corrección manual en píxeles de canvas (dx, dy)
    que se suma al centrado automático: permite ajustar a mano la posición
    de un frame concreto (ver frame_offsets en process_pipeline), sin
    afectar a los demás.

    `target_size` (ancho, alto): tamaño del recorte manual. Si el recorte
    real queda más pequeño, se rellena con transparencia hasta `target_size`
    ANTES de escalar, para que todos los frames se escalen igual."""
    x0, y0, x1, y1 = crop_box
    frame_rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
    rgba = np.dstack([frame_rgb, alpha])
    # La caja puede salirse de la imagen: la parte de fuera se rellena con transparencia EN SU SITIO, para que el
    # sujeto no se desplace dentro del recorte.
    fh, fw = rgba.shape[:2]
    cropped = np.zeros((max(1, y1 - y0), max(1, x1 - x0), 4), dtype=np.uint8)
    ix0, iy0, ix1, iy1 = max(0, x0), max(0, y0), min(fw, x1), min(fh, y1)
    if ix1 > ix0 and iy1 > iy0:
        cropped[iy0 - y0:iy1 - y0, ix0 - x0:ix1 - x0] = rgba[iy0:iy1, ix0:ix1]

    if target_size is not None:
        tw, th = target_size
        ch, cw = cropped.shape[:2]
        if ch != th or cw != tw:
            padded = np.zeros((th, tw, 4), dtype=cropped.dtype)
            padded[0:ch, 0:cw] = cropped
            cropped = padded

    img = Image.fromarray(cropped, mode="RGBA")
    if flip_h:
        img = img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)

    cw, ch = img.size
    # Igual que make_spritesheet.py: SIEMPRE escala para llenar la celda
    # (menos el margen), ampliando si hace falta. Sin tope de 1.0: un sujeto
    # pequeño dentro de su recorte no debe salir diminuto en el sprite final.
    max_content = canvas_size * (1 - margin)
    scale = min(max_content / cw, max_content / ch)
    new_size = (max(1, round(cw * scale)), max(1, round(ch * scale)))
    if pixel_art:
        # LANCZOS mezcla píxeles vecinos y deja halos y bordes
        # semitransparentes: el pixel art sale borroso, sobre todo a 64x64.
        # BOX promedia cada bloque de origen en un único píxel (estable entre
        # frames, a diferencia de NEAREST, que salta de un píxel a otro y
        # hace parpadear la animación); al ampliar se usa NEAREST para
        # obtener píxeles cuadrados. Después el alfa se binariza para que el
        # contorno quede nítido. Pillow redimensiona RGBA con alfa
        # premultiplicado, así que no se cuela el color del fondo.
        resample = Image.Resampling.BOX if scale < 1 else Image.Resampling.NEAREST
        img = img.resize(new_size, resample)
        a = np.array(img)
        a[..., 3] = np.where(a[..., 3] >= 128, 255, 0)
        img = Image.fromarray(a, mode="RGBA")
    else:
        img = img.resize(new_size, Image.Resampling.LANCZOS)

    canvas = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    offset = (
        (canvas_size - img.width) // 2 + round(offset_adjust[0]),
        (canvas_size - img.height) // 2 + round(offset_adjust[1]),
    )
    # Pegar sin máscara para evitar elevar el canal alfa al cuadrado
    canvas.paste(img, offset)
    return canvas


def build_spritesheet(sprites: list[Image.Image], rows: int, cols: int, cell_size: int) -> Image.Image:
    if rows <= 0 or cols <= 0 or cell_size <= 0:
        raise ValueError("Las dimensiones de la spritesheet deben ser positivas")
    if len(sprites) > rows * cols:
        raise ValueError("La cuadrícula es demasiado pequeña para todos los sprites")
    sheet = Image.new("RGBA", (cols * cell_size, rows * cell_size), (0, 0, 0, 0))
    for i, sprite in enumerate(sprites):
        r, c = divmod(i, cols)
        sheet.paste(sprite, (c * cell_size, r * cell_size))
    return sheet


def _gif_frame(sprite: Image.Image) -> Image.Image:
    """Convierte un sprite RGBA a modo P con transparencia binaria (GIF no
    admite canal alfa parcial): los píxeles con alfa por debajo del umbral
    quedan mapeados al índice de paleta reservado como transparente."""
    alpha = sprite.getchannel("A")
    transparent_mask = alpha.point(lambda a: 255 if a < 128 else 0)
    indexed = sprite.convert("RGB").convert("P", palette=Image.ADAPTIVE, colors=255)
    indexed.paste(255, mask=transparent_mask)
    return indexed


def build_gif(sprites: list[Image.Image], fps: int) -> bytes:
    duration_ms = max(20, round(1000 / max(1, fps)))
    frames = [_gif_frame(sprite) for sprite in sprites]
    if not frames:
        return b""
    for f in frames:
        f.info["transparency"] = 255
        f.info["disposal"] = 2
        f.info["duration"] = duration_ms
    buf = io.BytesIO()
    frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=duration_ms,
        loop=0,
        disposal=2,
        transparency=255,
    )
    return buf.getvalue()


def build_zip(sprites: list[Image.Image]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for i, sprite in enumerate(sprites):
            img_buf = io.BytesIO()
            sprite.save(img_buf, format="PNG")
            zf.writestr(f"sprite_{i:03d}.png", img_buf.getvalue())
    return buf.getvalue()


def process_pipeline(session, params, info: dict | None = None) -> list[tuple[int, Image.Image]]:
    """Orquesta el pipeline completo sin conservar todos los frames BGR.

    La selección de duplicados y la primera pasada calculan solo las máscaras
    alfa. La composición vuelve a leer cada frame seleccionado del disco, lo
    que reduce el pico de memoria sin cambiar el resultado visual.

    Si se pasa `info` (dict), se rellena con "clipped" (frames que no caben
    enteros en el recorte)."""
    def load(idx: int) -> np.ndarray | None:
        return cv2.imread(str(session.frame_path(idx)))

    keyframes = select_keyframes(params.start, params.end, params.keyframe_count, frame_loader=load)
    excluded = set(getattr(params, "excluded", None) or [])
    if excluded and not getattr(params, "render_excluded", False):
        keyframes = [idx for idx in keyframes if idx not in excluded]
    chroma_rgb = (params.chroma_r, params.chroma_g, params.chroma_b)

    # Solo guardamos alfa (1 byte/píxel), no las imágenes BGR/BGRA completas.
    alphas: dict[int, np.ndarray] = {}
    frame_shape: tuple[int, int] | None = None
    for idx in keyframes:
        frame = load(idx)
        if frame is None:
            continue
        if frame_shape is None:
            frame_shape = frame.shape[:2]
        bgra = remove_chroma_background(
            frame, chroma_rgb, params.tolerance, params.feather, despill=False
        )
        alphas[idx] = bgra[:, :, 3].copy()

    valid_keyframes = [idx for idx in keyframes if idx in alphas]
    if not valid_keyframes or frame_shape is None:
        return []
    if getattr(params, "reverse", False):
        valid_keyframes = list(reversed(valid_keyframes))

    included = {idx for idx in valid_keyframes if idx not in excluded}
    margin = getattr(params, "margin", MARGIN_RATIO * 100) / 100.0
    # Recorte manual: el mismo rectángulo (px de vídeo) para todos los frames
    # y todas las animaciones -> misma escala y misma posición.
    fh, fw = frame_shape
    if params.crop_w > 0 and params.crop_h > 0:
        rect = (params.crop_x, params.crop_y, params.crop_x + params.crop_w, params.crop_y + params.crop_h)
    else:
        rect = (0, 0, fw, fh)
    target_size = (rect[2] - rect[0], rect[3] - rect[1])
    stab = stabilization_shifts(
        alphas, getattr(params, "stabilize", "off"), _reference_centroid(session, params, alphas),
        [i for i in valid_keyframes if i in included],
    )
    rects = {idx: _shift_rect(rect, stab.get(idx, (0, 0))) for idx in valid_keyframes}
    flip_h = getattr(params, "flip_h", False)
    pixel_art = getattr(params, "pixel_art", False)
    frame_offsets = getattr(params, "frame_offsets", None) or {}

    # Segunda pasada: se recompone el color con despill y se libera cada BGR
    # inmediatamente después de crear el sprite de salida.
    composed: dict[int, Image.Image] = {}
    for idx in valid_keyframes:
        frame = load(idx)
        if frame is None:
            continue
        bgra = remove_chroma_background(frame, chroma_rgb, params.tolerance, params.feather)
        composed[idx] = compose_sprite(
            bgra[:, :, :3], alphas[idx], rects[idx], params.size, flip_h, pixel_art, (0.0, 0.0), target_size,
            margin=margin,
        )

    # Si un archivo desapareció entre ambas pasadas, no lo incluimos en la
    # salida ni en los cálculos que dependen de los sprites compuestos.
    valid_keyframes = [idx for idx in valid_keyframes if idx in composed]
    if not valid_keyframes:
        return []
    included = {idx for idx in valid_keyframes if idx not in excluded}
    clipped: list[int] = []
    for idx in included:
        b = bounding_box(alphas[idx])
        r = rects[idx]
        if b and (b[0] < r[0] or b[1] < r[1] or b[2] > r[2] or b[3] > r[3]):
            clipped.append(idx)
    if info is not None:
        info["clipped"] = sorted(clipped)

    shift_x = shift_y = 0
    if getattr(params, "align_center", False):
        shift_x, shift_y = _center_shift(
            [composed[i] for i in valid_keyframes if i in included] or list(composed.values()), params.size
        )

    sprites = []
    for idx in valid_keyframes:
        offset = frame_offsets.get(idx, (0.0, 0.0))
        dx = float(offset[0]) if len(offset) > 0 else 0.0
        dy = float(offset[1]) if len(offset) > 1 else 0.0
        sprites.append((idx, _translate(composed[idx], shift_x + round(dx), shift_y + round(dy))))
    return sprites


def _center_shift(sprites: list[Image.Image], canvas_size: int) -> tuple[int, int]:
    """Desplazamiento (dx, dy) que centra en la celda la unión del contenido
    opaco de todos los sprites: la animación entera se centra como un bloque,
    con el mismo desplazamiento para todos los frames (sin saltos)."""
    union = None
    for sprite in sprites:
        b = sprite.getchannel("A").getbbox()
        if b is None:
            continue
        union = b if union is None else (
            min(union[0], b[0]), min(union[1], b[1]), max(union[2], b[2]), max(union[3], b[3])
        )
    if union is None:
        return 0, 0
    x0, y0, x1, y1 = union
    return round((canvas_size - (x0 + x1)) / 2), round((canvas_size - (y0 + y1)) / 2)


def _translate(sprite: Image.Image, dx: int, dy: int) -> Image.Image:
    if dx == 0 and dy == 0:
        return sprite
    out = Image.new("RGBA", sprite.size, (0, 0, 0, 0))
    out.paste(sprite, (dx, dy))
    return out


def subject_union_bbox(session, params) -> tuple[int, int, int, int] | None:
    """Unión de las cajas del personaje en los frames del rango (sin los
    excluidos): sirve para proponer un recorte fijo ajustado al personaje."""
    keyframes = select_keyframes(params.start, params.end, params.keyframe_count)
    excluded = set(params.excluded or [])
    chroma_rgb = (params.chroma_r, params.chroma_g, params.chroma_b)
    alphas: dict[int, np.ndarray] = {}
    for idx in keyframes:
        if idx in excluded:
            continue
        frame = cv2.imread(str(session.frame_path(idx)))
        if frame is None:
            continue
        alphas[idx] = remove_chroma_background(
            frame, chroma_rgb, params.tolerance, params.feather, despill=False
        )[:, :, 3].copy()
    # Con estabilización, las cajas se llevan a las coordenadas del frame de
    # referencia (restando el desplazamiento de cámara) antes de unirlas: si
    # no, la unión abarcaría todo el recorrido de la cámara.
    stab = stabilization_shifts(
        alphas, getattr(params, "stabilize", "off"), _reference_centroid(session, params, alphas)
    )
    union = None
    for idx, alpha in alphas.items():
        b = bounding_box(alpha)
        if b is None:
            continue
        dx, dy = stab.get(idx, (0, 0))
        b = (b[0] - dx, b[1] - dy, b[2] - dx, b[3] - dy)
        union = b if union is None else (
            min(union[0], b[0]), min(union[1], b[1]), max(union[2], b[2]), max(union[3], b[3])
        )
    if union is None:
        return None
    # El recorte tiene que caber en el vídeo (lo valida la API).
    fh, fw = next(iter(alphas.values())).shape[:2]
    x0, y0, x1, y1 = max(0, union[0]), max(0, union[1]), min(fw, union[2]), min(fh, union[3])
    return (x0, y0, x1, y1) if x1 > x0 and y1 > y0 else None
