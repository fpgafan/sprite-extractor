# Sprite Extractor

App local para convertir un vídeo con fondo chroma (pantalla verde/azul) en sprites con transparencia: PNGs individuales (.zip), spritesheet (PNG en cuadrícula) o GIF animado.

## Requisitos

- Python 3.11+ (marcar "Add python.exe to PATH" al instalar)
- Dependencias en `requirements.txt` (FastAPI, uvicorn, opencv-python-headless, numpy, Pillow)

## Uso

1. Doble clic en `run.bat`: crea el entorno virtual, instala dependencias y arranca el servidor en http://localhost:8000
2. O manual:
   ```
   python -m venv .venv
   .venv\Scripts\pip install -r requirements.txt
   .venv\Scripts\python app.py
   ```

## Flujo en la web

1. Subir el vídeo (máx. 200 MB / 2000 frames)
2. Marcar el rango de frames (timeline, entrada/salida)
3. Elegir el color chroma con el cuentagotas, ajustar tolerancia/feather y dibujar el recorte
4. Extraer los frames: excluir miniaturas, ajustar posición por frame, previsualizar animación
5. Exportar: spritesheet, PNGs individuales o GIF

## Script CLI alternativo

`make_spritesheet.py` procesa un vídeo directamente desde la línea de comandos (sin servidor).