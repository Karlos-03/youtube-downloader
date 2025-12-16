# 1. Usar una imagen base de Python ligera
FROM python:3.9-slim

# 2. Instalar FFmpeg (esto es lo que nos faltaba en Render)
RUN apt-get update && \
    apt-get install -y ffmpeg && \
    rm -rf /var/lib/apt/lists/*

# 3. Crear carpeta de trabajo
WORKDIR /app

# 4. Copiar los archivos del proyecto al servidor
COPY . .

# 5. Instalar las librerías de Python
RUN pip install --no-cache-dir -r requirements.txt

# 6. Crear la carpeta de descargas por si acaso
RUN mkdir -p downloads

# 7. Comando para iniciar el servidor (Usamos Gunicorn en lugar de py app.py)
CMD gunicorn --bind 0.0.0.0:$PORT app:app