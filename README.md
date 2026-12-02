# YouTube Downloader

Aplicación en español para convertir videos de YouTube en MP3, M4A o MP4. Usa contenido propio o con permiso expreso para descargarlo y respeta las restricciones de acceso de YouTube.

## Requisitos

- Python 3.14. La imagen Docker usa 3.14.10. [Descargas de Python](https://www.python.org/downloads/)
- Node.js 24 LTS recomendado. El frontend admite Node 22.12 o superior dentro de la rama 22 y Node 24 en adelante. Node también ejecuta el componente JavaScript de yt-dlp. [Versiones de Node.js](https://nodejs.org/en/about/previous-releases), [documentación de yt-dlp EJS](https://github.com/yt-dlp/yt-dlp/wiki/EJS)
- FFmpeg y FFprobe en el `PATH`, con los codificadores `libmp3lame`, `aac` y `libx264`. [Descargas de FFmpeg](https://ffmpeg.org/download.html)

## Inicio local en Windows

Abre PowerShell en la raíz del proyecto con Node.js y npm disponibles en el `PATH`. Ejecuta los BAT en este orden.

```powershell
.\instalar.bat
.\iniciar.bat
```

- `instalar.bat` reutiliza Python 3.14 y FFmpeg/FFprobe compatibles de una ubicación permanente. Si faltan, prepara Python 3.14.10 y FFmpeg/FFprobe 9.1 para Windows x64 en `.tools/`. Verifica los paquetes descargados y crea `backend/.venv` con las versiones de `requirements.txt`. Usa `npm ci` cuando `node_modules` falta o no coincide con el archivo de bloqueo. Repite este paso si cambian las dependencias.
- `iniciar.bat` inicia Flask en `127.0.0.1:5000` y Vite en `127.0.0.1:5173`. Comprueba `/api/health` a través del proxy de Vite y abre el navegador. Si ya están activos los servicios de este proyecto, informa su estado. Si un puerto está ocupado por otro proceso, informa del conflicto.
- `detener.bat` cierra los servicios que registró `iniciar.bat` y sus procesos hijos. En el arranque manual, pulsa **Ctrl+C** en cada una de las terminales que usaste.

La app se abre en `http://127.0.0.1:5173/`. Los registros se guardan por sesión en `.local/logs/`. Consulta `backend.stderr.log` para errores de procesamiento y `frontend.stderr.log` para errores de Vite. Los BAT dejan disponibles los mensajes en la terminal desde la que se ejecutan.

Para ejecutar Flask a mano con las herramientas locales, usa los siguientes comandos desde la raíz. Si `instalar.bat` reutilizó FFmpeg del sistema, basta con tenerlo en el `PATH`.

```powershell
$env:PATH = "$(Join-Path $PWD '.tools\ffmpeg-9.1-essentials_build\bin');$env:PATH"
cd backend
.\.venv\Scripts\python.exe app.py
```

En otra terminal desde la raíz, inicia Vite.

```powershell
cd frontend
$env:VITE_API_BASE_URL = '/api'
npm.cmd run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

## Configuración y compilación

| Variable | Uso |
| --- | --- |
| `VITE_API_BASE_URL` | URL pública de la API que termina en `/api`. Si se omite, el frontend usa `/api` en el mismo origen. Vite incorpora el valor al compilar. |
| `CORS_ORIGINS` | Lista de orígenes concretos separados por coma. Incluye esquema y puerto cuando corresponda. Los valores predeterminados son localhost y 127.0.0.1 en los puertos 5173 y 4173. |
| `HOST`, `PORT` | Flask local usa `127.0.0.1:5000` por defecto. Docker escucha en `0.0.0.0` y usa `PORT` o 10000. |
| `DOWNLOAD_DIR` | Directorio de trabajo escribible y exclusivo de la instancia. Por defecto, `backend/downloads`. |
| `DOWNLOAD_WORKERS` | Conversiones simultáneas. Valor por defecto 2, rango 1–4. |
| `MAX_PENDING_TASKS` | Tareas activas y en espera. Valor por defecto 4, rango 1–16. |
| `MAX_TRACKED_TASKS` | Tareas activas, pendientes y finalizadas que aún se conservan. Valor por defecto 24, rango 1–24. |
| `DOWNLOAD_TTL_SECONDS` | Vigencia desde el fin de la tarea. Valor por defecto 900 segundos, rango 1–3600. |
| `MAX_VIDEO_HEIGHT` | Altura máxima de MP4. Valor por defecto 1080 píxeles, rango 144–1080. |

Configura los límites antes de iniciar Flask o Gunicorn. Deben cumplir `DOWNLOAD_WORKERS <= MAX_PENDING_TASKS <= MAX_TRACKED_TASKS`. El límite de altura se aplica al archivo que se entrega, incluso cuando el video de origen requiere reducir su resolución.

Ejecuta estos comandos en `frontend` para comprobar el resultado compilado con el backend local activo.

```powershell
npm.cmd ci
npm.cmd run build
npm.cmd run preview
```

Vite genera `frontend/dist` con rutas relativas para sus recursos. Si frontend y backend se alojan en dominios distintos, configura la URL HTTPS de la API con `VITE_API_BASE_URL` al compilar y el origen del frontend con `CORS_ORIGINS` en el backend. La compilación de producción rechaza direcciones de loopback. Para un solo dominio, dirige `/api` a Flask desde el proxy de ese alojamiento. En la interfaz, **Limpiar** restablece el formulario y detiene el seguimiento. Las tareas ya aceptadas por el servidor siguen su curso.

## Backend con Docker y Render

Desde la raíz, para una prueba local con Docker.

```powershell
docker build -t youtube-downloader-local ./backend
docker run --rm -p 127.0.0.1:5000:10000 youtube-downloader-local
```

El Dockerfile fija la versión de FFmpeg y FFprobe del paquete de Debian trixie. Cuando Debian publique un parche, actualiza el valor de `FFMPEG_VERSION` y vuelve a verificar los tres formatos. [Paquete de FFmpeg en Debian](https://packages.debian.org/trixie/ffmpeg)

En Render, el Blueprint está en `backend/render.yaml`. Selecciona esa ruta si usas Blueprints. Si administras el servicio existente desde el panel, comprueba su nombre y configura Docker con raíz `backend`, Dockerfile `./Dockerfile`, contexto `.` y comprobación `/api/health`. Ajusta `CORS_ORIGINS` al origen del frontend cuando esté en otro dominio. Sin esa variable en Render, la API permite solicitudes del mismo origen. El YAML desactiva el despliegue automático y fija una instancia para escalado manual. Si el servicio ya tiene escalado automático habilitado, configura una sola instancia en el panel antes de usar tareas en memoria. [Referencia de Render Blueprints](https://render.com/docs/blueprint-spec)

Gunicorn ejecuta un proceso con cuatro hilos para que las solicitudes vean el mismo registro en memoria. Las tareas y sus enlaces se pierden al reiniciar el proceso. La limpieza revisa los archivos cada 30 segundos y deja terminar las descargas ya abiertas. El límite por video es de 20 minutos y 150 MiB de origen. Cada archivo final tiene un límite de 100 MiB.

El Blueprint empieza con una conversión activa, hasta dos tareas admitidas y MP4 de hasta 720p. Antes de aumentar esos valores, mide las conversiones con los recursos del plan elegido. `docker stats` muestra CPU y RAM del contenedor y `docker exec <contenedor> du -sh /app/downloads` mide el espacio de sus archivos de trabajo. [Planes de Render](https://render.com/docs/compute-plans), [Docker stats](https://docs.docker.com/reference/cli/docker/container/stats/)

## Pruebas

Las pruebas generan video y audio sintéticos, sustituyen el extractor remoto durante la prueba y sirven las pistas por HTTP en localhost. El procesamiento pasa por yt-dlp y FFmpeg reales. FFprobe verifica los códecs, el contenedor y la duración de los archivos que entrega la API.

En `backend`, usa el entorno virtual creado antes.

```powershell
# Omite este paso si FFmpeg y FFprobe ya están en el PATH del sistema.
$env:PATH = "$(Join-Path (Split-Path -Parent $PWD) '.tools\ffmpeg-9.1-essentials_build\bin');$env:PATH"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Desde la misma terminal, con los puertos 5000 y 5173 libres, entra en `frontend` y ejecuta las pruebas de compilación y navegador.

```powershell
cd ..\frontend
$env:PLAYWRIGHT_CHANNEL = 'chrome'
npm.cmd run test:build
npm.cmd run test:e2e
```

Si prefieres el Chromium de Playwright, ejecuta `npx.cmd playwright install chromium` y omite `PLAYWRIGHT_CHANNEL`. Si Python está en otra ubicación, indica la ruta del ejecutable con `PYTHON_TEST_BIN`. Para probar la compilación, ejecuta `npm.cmd run build` con el valor predeterminado de `VITE_API_BASE_URL`, define `$env:PLAYWRIGHT_PREVIEW='1'` y vuelve a ejecutar las pruebas. Para una prueba con YouTube, utiliza un video que tengas permiso expreso de descargar y comprueba que la plataforma permita el acceso desde el servidor que vas a usar.
