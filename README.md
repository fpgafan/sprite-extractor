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

`make_spritesheet.py` procesa un vídeo directamente, sin servidor:

```bash
python make_spritesheet.py clip.mp4 sheet.png --frames 25 --cols 5 --rows 5 --cell 256
```

Opciones útiles: `--tolerance`, `--feather`, `--bg-color "0,255,0"`, `--anchor center|bottom`, `--center-mode global|individual`, `--preview`.

`--frames` se limita al número de frames disponibles, sin repetir el último, y la cuadrícula debe tener capacidad suficiente para todos los frames seleccionados.

---

## Flujo en la web

1. **Subir vídeo** — máx. 200 MB y 2000 frames extraídos. Además hay límites de 4096×4096 px por frame y 200 millones de píxeles extraídos. La sesión se borra automáticamente tras 2 horas sin actividad.
2. **Rango de frames** — marca entrada/salida en la línea de tiempo (el vídeo se muestrea a PNG por frame).
3. **Color y recorte** — elige el chroma con el cuentagotas (RGB), ajusta **tolerancia** (cuánto color similar se considera fondo) y **feather** (suavizado del borde alfa). Dibuja el rectángulo de recorte sobre el vídeo; se recuerda por sesión.
4. **Extracción** — revisa cada keyframe: excluye los que no sirvan, ajusta la posición individual (desplazamientos por frame) y previsualiza la animación con el slider de FPS.
5. **Exportar** — spritesheet (filas × columnas), PNGs sueltos en .zip o GIF; descarga desde el botón correspondiente.

Los ajustes de recorte se guardan en `localStorage` por sesión.

### Detalles del procesamiento

- **Chroma key HSV** con despill (elimina el tinte verde/azul de los bordes del sujeto).
- **Desplazamiento por frame** y **centrado global opcional**: alinear todas las celdas con el bounding box de la animación completa, sin saltos entre frames.
- **Estabilización de cámara opcional** (`x` o `xy`): el recorte sigue al personaje por centro de masa en vez de quedarse fijo — útil si el vídeo se grabó a pulso.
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