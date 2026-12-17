# Sprite Extractor

App web local (Python) para convertir un vídeo corto con fondo de chroma key
(verde u otro color) en sprites con transparencia, listos para un motor de
juego o una animación: elige el rango de frames, el color del chroma, el
recorte manual, el nº de frames y exporta un spritesheet PNG
o un ZIP de PNGs individuales.

## Requisitos

- Python 3.11 o superior (con `pip`), en el PATH.

## Ejecutar (forma rápida)

Haz doble clic en `run.bat` (o ejecútalo desde una terminal). Crea el
entorno virtual la primera vez, instala/actualiza las dependencias, arranca
el servidor y abre `http://localhost:8000` en el navegador predeterminado.

## Instalación y ejecución manual

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Abre `http://localhost:8000` en el navegador.

## Uso

1. **Subir vídeo**: arrastra o selecciona un vídeo corto (fondo de chroma key).
2. **Rango de frames**: ajusta inicio/fin con los sliders; el "frame de
   referencia" es el que se usa para el cuentagotas y la vista previa en vivo.
3. **Chroma key**: haz clic sobre el frame para elegir el color exacto del
   fondo, ajusta tolerancia y feather (suavizado del borde), tamaño del
   sprite (64/128/256/512) y el **recorte manual**: arrastra sobre la imagen
   para dibujar el rectángulo (o escribe X/Y/ancho/alto). Se usa el mismo
   rectángulo en todos los frames y se recuerda entre vídeos.
4. **Nº de frames**: reduce el nº de frames del rango elegido (se muestrean
   equiespaciados).
5. **Salida**: spritesheet (filas × columnas, con sugerencia automática) o
   ZIP de PNGs individuales.
6. **Previsualizar** para ver la cuadrícula de resultados y la animación, y
   **Generar y descargar** para obtener el archivo final.

Las sesiones (frames extraídos y archivos generados) se guardan en
`sessions/<id>/` y no se limpian automáticamente; puedes borrar esa carpeta
cuando quieras liberar espacio.
