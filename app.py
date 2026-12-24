"""Sprite Extractor: app local para convertir un vídeo con chroma key en sprites
con transparencia (spritesheet o PNGs individuales)."""

from __future__ import annotations

import asyncio
import base64
import io
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from backend import sessions
from backend import sprite_processing as sp
from backend.schemas import BBoxResponse, GenerateResponse, PreviewResponse, ProcessParams, SessionInfo

MAX_UPLOAD_SIZE = sessions.MAX_UPLOAD_SIZE
CLEANUP_INTERVAL_SECONDS = 300

# Presupuestos para evitar respuestas y salidas excesivamente grandes.
MAX_PREVIEW_FRAMES = 200
MAX_PROCESS_FRAMES = 500
MAX_OUTPUT_FRAMES = 500
MAX_PREVIEW_PIXELS = 25_000_000
MAX_OUTPUT_PIXELS = 50_000_000
MAX_SPRITESHEET_PIXELS = 50_000_000
MAX_PREVIEW_BYTES = 50 * 1024 * 1024
MAX_OUTPUT_BYTES = 100 * 1024 * 1024


async def _cleanup_sessions_periodically() -> None:
    while True:
        await asyncio.sleep(CLEANUP_INTERVAL_SECONDS)
        await run_in_threadpool(sessions.cleanup_old_sessions)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await run_in_threadpool(sessions.cleanup_old_sessions)
    cleanup_task = asyncio.create_task(_cleanup_sessions_periodically())
    try:
        yield
    finally:
        cleanup_task.cancel()
        with suppress(asyncio.CancelledError):
            await cleanup_task


app = FastAPI(title="Sprite Extractor", lifespan=lifespan)

STATIC_DIR = Path(__file__).resolve().parent / "static"


@app.middleware("http")
async def no_cache_frontend(request, call_next):
    # Sin esto el navegador puede reutilizar un index.html viejo con un
    # app.js nuevo (o al revés) tras actualizar la app: el script falla al
    # arrancar y la subida acaba en un "Error de red" engañoso. "no-cache"
    # obliga a revalidar (con ETag, así que sigue siendo barato en local).
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.post("/api/sessions", response_model=SessionInfo)
async def upload_video(file: UploadFile = File(...)):
    try:
        # UploadFile usa un archivo temporal: create_session lo copia por bloques.
        session = await run_in_threadpool(
            sessions.create_session, file.file, file.filename or "video.mp4"
        )
    except sessions.UploadTooLargeError as e:
        raise HTTPException(status_code=413, detail=str(e))
    except (sessions.VideoTooLongError, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        await file.close()

    return SessionInfo(
        session_id=session.id,
        fps=session.fps,
        frame_count=session.frame_count,
        width=session.width,
        height=session.height,
        duration=session.duration,
    )


def _get_session(session_id: str):
    try:
        return sessions.get_session(session_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Sesión no encontrada")


@app.delete("/api/sessions/{session_id}")
def delete_session(session_id: str):
    try:
        sessions.delete_session(session_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"ok": True}


@app.get("/api/sessions/{session_id}/frames/{index}")
def get_frame(session_id: str, index: int):
    session = _get_session(session_id)
    if index < 0 or index >= session.frame_count:
        raise HTTPException(status_code=404, detail="Frame fuera de rango")
    return FileResponse(session.frame_path(index), media_type="image/png")


def _validate_params(session, params: ProcessParams) -> None:
    if not (0 <= params.start <= params.end < session.frame_count):
        raise HTTPException(status_code=400, detail="Rango de frames inválido")
    if params.crop_w > 0 and params.crop_h > 0:
        if params.crop_x + params.crop_w > session.width or params.crop_y + params.crop_h > session.height:
            raise HTTPException(status_code=400, detail="El área de recorte excede las dimensiones del vídeo")


def _validate_processing_budget(
    params: ProcessParams, max_frames: int, max_pixels: int | None, label: str
) -> None:
    # El número real puede ser menor por duplicados/exclusiones; este es el
    # máximo posible y permite rechazar la solicitud antes de procesarla.
    max_selected = min(params.keyframe_count, params.end - params.start + 1)
    if max_selected > max_frames:
        raise HTTPException(
            status_code=400, detail=f"Demasiados frames para {label} (máximo {max_frames})."
        )
    if max_pixels is not None and max_selected * params.size * params.size > max_pixels:
        raise HTTPException(
            status_code=400, detail=f"La salida de {label} supera el presupuesto de píxeles."
        )


def _image_to_data_url(img) -> str:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


@app.post("/api/sessions/{session_id}/preview", response_model=PreviewResponse)
def preview(session_id: str, params: ProcessParams):
    session = _get_session(session_id)
    _validate_params(session, params)
    _validate_processing_budget(params, MAX_PREVIEW_FRAMES, MAX_PREVIEW_PIXELS, "la previsualización")

    info: dict = {}
    sprites = sp.process_pipeline(session, params, info)
    images: list[str] = []
    total_bytes = 0
    for _, img in sprites:
        data_url = _image_to_data_url(img)
        total_bytes += len(data_url)
        if total_bytes > MAX_PREVIEW_BYTES:
            raise HTTPException(status_code=400, detail="La previsualización supera el límite de respuesta.")
        images.append(data_url)
    return PreviewResponse(
        keyframes=[idx for idx, _ in sprites],
        images=images,
        clipped=info.get("clipped", []),
    )


@app.post("/api/sessions/{session_id}/subject-bbox", response_model=BBoxResponse)
def subject_bbox(session_id: str, params: ProcessParams):
    session = _get_session(session_id)
    _validate_params(session, params)
    _validate_processing_budget(params, MAX_PROCESS_FRAMES, None, "el análisis del sujeto")
    box = sp.subject_union_bbox(session, params)
    if box is None:
        raise HTTPException(status_code=400, detail="No se detecta el personaje con este chroma")
    x0, y0, x1, y1 = box
    return BBoxResponse(x=x0, y=y0, w=x1 - x0, h=y1 - y0)


@app.post("/api/sessions/{session_id}/generate", response_model=GenerateResponse)
def generate(session_id: str, params: ProcessParams):
    session = _get_session(session_id)
    _validate_params(session, params)
    _validate_processing_budget(params, MAX_OUTPUT_FRAMES, MAX_OUTPUT_PIXELS, "la exportación")
    if params.output_mode == "spritesheet":
        sheet_pixels = params.rows * params.cols * params.size * params.size
        if sheet_pixels > MAX_SPRITESHEET_PIXELS:
            raise HTTPException(status_code=400, detail="La spritesheet supera el presupuesto de píxeles.")

    sprites = sp.process_pipeline(session, params)
    if not sprites:
        raise HTTPException(status_code=400, detail="No se generó ningún sprite con estos parámetros")
    if len(sprites) > MAX_OUTPUT_FRAMES:
        raise HTTPException(status_code=400, detail="La exportación supera el número máximo de frames.")
    images = [img for _, img in sprites]

    if params.output_mode == "spritesheet":
        if params.rows * params.cols < len(images):
            raise HTTPException(
                status_code=400,
                detail="La cuadrícula (filas x columnas) es demasiado pequeña para el nº de frames",
            )
        sheet = sp.build_spritesheet(images, params.rows, params.cols, params.size)
        out_file = session.dir / "spritesheet.png"
        sheet.save(out_file)
        if out_file.stat().st_size > MAX_OUTPUT_BYTES:
            out_file.unlink(missing_ok=True)
            raise HTTPException(status_code=400, detail="El archivo generado supera el límite de tamaño.")
        filename = "spritesheet.png"
    elif params.output_mode == "gif":
        data = sp.build_gif(images, params.gif_fps)
        if len(data) > MAX_OUTPUT_BYTES:
            raise HTTPException(status_code=400, detail="El GIF supera el límite de tamaño.")
        out_file = session.dir / "animation.gif"
        out_file.write_bytes(data)
        filename = "animation.gif"
    else:
        data = sp.build_zip(images)
        if len(data) > MAX_OUTPUT_BYTES:
            raise HTTPException(status_code=400, detail="El ZIP supera el límite de tamaño.")
        out_file = session.dir / "sprites.zip"
        out_file.write_bytes(data)
        filename = "sprites.zip"

    return GenerateResponse(download_url=f"/api/sessions/{session_id}/download/{filename}", filename=filename)


@app.get("/api/sessions/{session_id}/download/{filename}")
@app.get("/api/sessions/{session_id}/download")
def download(session_id: str, filename: str | None = None):
    session = _get_session(session_id)
    media_types = {
        "spritesheet.png": "image/png",
        "animation.gif": "image/gif",
        "sprites.zip": "application/zip",
    }
    if filename and filename in media_types:
        target = session.dir / filename
        if target.exists():
            return FileResponse(target, media_type=media_types[filename], filename=filename)

    # Fallback retrocompatible si no se especifica nombre en la URL
    for name, mtype in media_types.items():
        target = session.dir / name
        if target.exists():
            return FileResponse(target, media_type=mtype, filename=name)

    raise HTTPException(status_code=404, detail="Aún no se ha generado ningún archivo para esta sesión")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=False)
