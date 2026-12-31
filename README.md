# Sprite Extractor

App **local** (todo se procesa en tu máquina, sin servicios externos) para convertir un vídeo grabado con fondo chroma (pantalla verde/azul) en **sprites con transparencia**:

- 🖼️ **Spritesheet** — un único PNG con los frames en cuadrícula configurable (hasta 50×50)
- 📦 **PNGs individuales** — un .zip con cada frame como archivo aparte
- 🎞️ **GIF animado** — previsualización/exportación de la animación como GIF

Interfaz web de 5 pasos, pensada para animaciones cortas (caminatas, ataques, bucles de ID): subes el clip, eliges el color de fondo con un cuentagotas, recortas el área del personaje y exportas.

---

## Requisitos

- Windows (probado en Windows 11; el servidor funciona en cualquier SO con Python)
- Python 3.11+ — marcar **"Add python.exe to PATH"** durante la instalación
- Dependencias (se instalan solas con `run.bat`):

| Paquete | Para qué |
|---|---|
| `fastapi` | servidor web local |
| `uvicorn[standard]` | ASGI runner |
| `python-multipart` | subida del vídeo |
| `opencv-python-headless` | decodificación de frames y chroma key |
| `numpy` | máscaras y composición |
| `Pillow` | spritesheet, GIF y PNGs |

## Instalación y uso

### Opción rápida (Windows)

Doble clic en **`run.bat`**: crea `.venv`, instala dependencias y arranca el servidor en **http://localhost:8000**. Cierra la ventana (o Ctrl+C) para parar.

### Manual (cualquier SO)

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt        # Windows: .venv\Scripts\pip
.venv/bin/python app.py
```

### Script CLI alternativo

`make_spritesheet.py` procesa un vídeo directamente, sin servidor, con los **mismos parámetros y pipeline que la web** (usa `backend/`, así el resultado es idéntico):

```bash
python make_spritesheet.py clip.mp4 sheet.png --frames 25 --cols 5 --rows 5 --size 256
python make_spritesheet.py clip.mp4 anim.gif --tolerance 50 --size 128
python make_spritesheet.py clip.mp4 sprites.zip --format individual
```

| Parámetro | Equivalente en la web | Default |
|---|---|---|
| `--start` / `--end` | Rango de frames (in/out) | 0 / último frame |
| `--frames` | Nº de frames finales | todos dentro del límite (500 frames, 50 M px) |
| `--chroma "R,G,B"` | Color chroma del cuentagotas | `0,255,0` |
| `--tolerance` | Tolerancia | 50 |
| `--feather` | Feather (suavizado) | 0 |
| `--crop X Y W H` | Área de captura | resolución completa del vídeo |
| `--size` | Tamaño de sprite | 256 |
| `--format spritesheet\|individual\|gif` | Spritesheet / .zip / GIF | spritesheet |
| `--rows` / `--cols` | Filas y columnas | se ajustan a los frames |
| `--margin` | Margen alrededor del sprite | 8% |
| `--no-pixel-art` | Desactiva "Pixel art" | pixel art activado |
| `--reverse` / `--flip-h` | Orden invertido / flip horizontal | off |
| `--exclude 3,7` | Frames excluidos del paso 4 | ninguno |
| `--offset IDX:DX,DY` | Ajuste manual por frame | ninguno |
| `--gif-fps` | FPS del GIF | 12 |
| `--preview` | Vista previa de un frame | off |

---

## Flujo en la web

1. **Subir vídeo** — máx. 200 MB y 2000 frames extraídos. Además hay límites de 4096×4096 px por frame y 200 millones de píxeles extraídos. La sesión se borra automáticamente tras 2 horas sin actividad.
2. **Rango de frames** — marca entrada/salida en la línea de tiempo (el vídeo se muestrea a PNG por frame).
3. **Color y recorte** — elige el chroma con el cuentagotas (RGB), ajusta **tolerancia** (cuánto color similar se considera fondo) y **feather** (suavizado del borde alfa). Al cargar un vídeo, la zona de captura es siempre la resolución completa del vídeo; dibuja otro rectángulo sobre la imagen si quieres recortar.
4. **Extracción** — revisa cada keyframe: excluye los que no sirvan, ajusta la posición individual (desplazamientos por frame) y previsualiza la animación con el slider de FPS.
5. **Exportar** — spritesheet (filas × columnas), PNGs sueltos en .zip o GIF; descarga desde el botón correspondiente.

El margen se recuerda en `localStorage` por sesión; el rectángulo de recorte no: al cargar un vídeo siempre se usa la resolución completa del vídeo como zona de captura.

### Detalles del procesamiento

- **Chroma key HSV** con despill (elimina el tinte verde/azul de los bordes del sujeto).
- **Recorte fijo por defecto**: el rectángulo de recorte (por defecto, la resolución del vídeo) se aplica igual a todos los frames, y cada frame puede corregirse a mano con las flechas del paso 4.
- **Pixel art**: reescalado sin interpolación suave ni alfas parciales para que los píxeles queden nítidos.
- **Margen** configurable alrededor de cada sprite (% del lado de la celda).

### Límites de recursos

Para evitar consumo excesivo de memoria y disco, la app limita la previsualización a 200 frames, 25 millones de píxeles de salida y 50 MB de respuesta; la exportación a 500 frames, 50 millones de píxeles y 100 MB por archivo. Las spritesheets también tienen un presupuesto de 50 millones de píxeles. Las solicitudes que superen estos límites se rechazan con un error 400. El selector del frontend calcula el máximo según el rango, el tamaño del sprite y el presupuesto de previsualización (200 frames como máximo; por ejemplo, 95 frames a 512×512), para no enviar previsualizaciones que el backend rechazaría. El análisis del sujeto usa su propio límite de 500 frames, sin el presupuesto de píxeles de la previsualización.

## Estructura del proyecto

```
app.py                  # FastAPI: endpoints /api/sessions/*, frontend estático
backend/
  sessions.py           # subida de vídeo → PNGs por frame, TTL 2h, límite 2000 frames
  sprite_processing.py  # chroma key, despill, keyframes, estabilización, composición
  schemas.py            # modelos Pydantic (validación de parámetros)
static/
  index.html, app.js, style.css   # wizard de 5 pasos (vanilla JS)
make_spritesheet.py     # CLI sin servidor
run.bat                 # arranque en Windows
requirements.txt
```

## API (resumen)

| Método | Ruta | Qué hace |
|---|---|---|
| `POST` | `/api/sessions` | sube el vídeo y extrae los frames |
| `GET` | `/api/sessions/{id}/frames/{index}` | PNG de un frame (para el monitor) |
| `POST` | `/api/sessions/{id}/preview` | renders de previsualización |
| `POST` | `/api/sessions/{id}/subject-bbox` | bounding box del sujeto (auto-recorte) |
| `POST` | `/api/sessions/{id}/generate` | genera el output final |
| `GET` | `/api/sessions/{id}/download` | descarga el resultado |
| `DELETE` | `/api/sessions/{id}` | borra la sesión |

Las sesiones expiran tras 2 horas sin actividad; la limpieza periódica también elimina carpetas huérfanas. Si recargas con una sesión vieja, vuelve a subir el vídeo.

## Privacidad

Ningún archivo sale de tu equipo: el vídeo, los frames y los resultados se procesan localmente y se eliminan al expirar o borrar la sesión.