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
| `YOUTUBE_DATA_API_KEY` | Clave opcional de YouTube Data API v3. Actívala solo en el entorno del backend para obtener duración además de título, canal y miniatura. |
| `VIDEO_APPROVAL_CODE` | Código del operador para aprobar una descarga desde la interfaz alojada. El Blueprint lo genera en Render. |
| `YOUTUBE_AUTHORIZED_VIDEO_IDS` | Lista opcional de IDs con permiso expreso de acceso y descarga. Permite preautorizar esos videos y consultar sus pistas. |

Configura los límites antes de iniciar Flask o Gunicorn. Deben cumplir `DOWNLOAD_WORKERS <= MAX_PENDING_TASKS <= MAX_TRACKED_TASKS`. El límite de altura se aplica al archivo que se entrega, incluso cuando el video de origen requiere reducir su resolución.

La vista previa consulta metadatos sin iniciar una descarga. oEmbed puede proporcionar título, canal y miniatura. YouTube Data API v3 añade la duración. Para activarla en Windows, establece `YOUTUBE_DATA_API_KEY` en la terminal que ejecuta `iniciar.bat` y reinicia el backend. Mantén la clave en el entorno del servidor. Si la API falla, se muestra la ficha básica de oEmbed cuando está disponible. [YouTube Data API](https://developers.google.com/youtube/v3/docs/videos/list)

Los perfiles MP4 se limitan a `MAX_VIDEO_HEIGHT`. Una pista confirmada a la altura seleccionada aparece como «verificada». Los demás perfiles fijan una altura máxima y pueden producir un archivo de menor resolución. La consulta de pistas se habilita únicamente para los videos indicados en `YOUTUBE_AUTHORIZED_VIDEO_IDS`, con la autorización de acceso correspondiente. [Condiciones de acceso de YouTube](https://www.youtube.com/t/terms)

MP3 permite elegir el bitrate de salida. M4A ofrece AAC automático y perfiles de hasta 128, 192 y 256 kbps. Conserva el AAC de origen si su bitrate ya cumple el perfil y limita la conversión según la pista. El tamaño es aproximado y aparece como «No disponible» cuando faltan datos para calcularlo.

Ejecuta estos comandos en `frontend` para comprobar el resultado compilado con el backend local activo.

```powershell
npm.cmd ci
npm.cmd run build
npm.cmd run preview
```

Vite genera `frontend/dist` con rutas relativas para sus recursos. Si frontend y backend se alojan en dominios distintos, configura la URL HTTPS de la API con `VITE_API_BASE_URL` al compilar y el origen del frontend con `CORS_ORIGINS` en el backend. La compilación de producción rechaza direcciones de loopback. Para un solo dominio, dirige `/api` a Flask desde el proxy de ese alojamiento. En la interfaz, **Limpiar** restablece el formulario y detiene el seguimiento. Las tareas ya aceptadas por el servidor siguen su curso.

## Publicación en Render Free

Render construye el frontend con `VITE_API_BASE_URL=/api` y Gunicorn sirve la interfaz, la API y los archivos en la misma dirección HTTPS. Cualquiera que abra la URL puede usar la aplicación sin iniciar sesión. Una cookie anónima vincula cada tarea al navegador que la inició y permite consultar el progreso, cancelar y recibir el archivo. La configuración de Windows conserva sus límites y su inicio habitual.

### 1. Subir a un repositorio privado de GitHub

Crea en GitHub un repositorio **privado y vacío** dedicado a este proyecto, sin README, licencia ni `.gitignore` generados por GitHub. Abre PowerShell en la raíz de **YouTube Downloader**. Revisa primero lo que se incluirá en el commit. [Subir un proyecto existente a GitHub](https://docs.github.com/en/migrations/importing-source-code/using-the-command-line-to-import-source-code/adding-locally-hosted-code-to-github?platform=windows)

```powershell
$git = '.\.tools\mingit-2.56.1\ucrt64\bin\git.exe'
& $git status --short
& $git add -A -- .
& $git diff --cached --name-status
```

Comprueba que la lista excluya credenciales, `.tools`, `.venv`, `node_modules`, `.local`, registros y descargas. Cuando esté correcta, sustituye `TU_USUARIO` y `TU_REPO_PRIVADO` en estos comandos. La rama local de recuperación se queda en tu equipo.

```powershell
& $git commit -m "Preparar YouTube Downloader para Render"
& $git remote add render-github https://github.com/TU_USUARIO/TU_REPO_PRIVADO.git
& $git remote get-url render-github
& $git push -u render-github main
```

Si MinGit te solicita usuario y contraseña para HTTPS, usa tu usuario de GitHub y un token de acceso personal de alcance limitado a ese repositorio con permiso **Contents: Read and write**. Introduce el token únicamente en el diálogo de Git. [Autenticación de GitHub por HTTPS](https://docs.github.com/en/get-started/git-basics/about-remote-repositories#cloning-with-https-urls)

### 2. Configurar Render cuando decidas desplegar

1. En Render, conecta GitHub desde **Account Settings → Git Deployment Credentials**. En el selector de repositorios de la aplicación de Render, concede acceso únicamente al repositorio privado de YouTube Downloader. [Conectar GitHub a Render](https://render.com/docs/git-provider)
2. Ve a **New → Blueprint**, conecta ese repositorio, selecciona `main` y escribe `backend/render.yaml` en **Blueprint Path**. Comprueba que la vista previa muestre un solo **Web Service**, runtime **Docker** y plan **Free**. El contexto de compilación es la raíz del repositorio y el Dockerfile es `./backend/Dockerfile`. [Crear un Blueprint](https://render.com/docs/infrastructure-as-code)
3. El Blueprint genera `VIDEO_APPROVAL_CODE` automáticamente. Una vez creado el servicio, consulta su valor en **Environment**. Compártelo solo con quienes puedan verificar los permisos y autorizar descargas. [Variables de Blueprint](https://render.com/docs/blueprint-spec#generating-random-secrets)
4. Aplica el Blueprint solo cuando quieras iniciar el primer despliegue. Después, en **Settings** del Blueprint, selecciona **Auto Sync → No** para controlar también cuándo se aplican cambios del YAML. Para publicar código posterior, usa **Manual Deploy → Deploy latest commit** en el servicio. Puedes añadir `YOUTUBE_DATA_API_KEY` en **Environment** si quieres habilitar la consulta de duración por Data API. [Configuración de Blueprint](https://render.com/docs/infrastructure-as-code), [Despliegue manual](https://render.com/docs/deploys)

Para incorporar el código en un servicio que ya usa el Blueprint, aplica **Manual Sync** cuando quieras actualizarlo. Si administras el servicio directamente desde el panel, crea `VIDEO_APPROVAL_CODE` en **Environment** con un valor aleatorio de 32 bytes codificado en Base64. La lista anterior de IDs puede seguir en **Environment** si quieres conservar esos videos preautorizados. Para la comprobación de salud puedes usar TCP o la ruta pública `/api/health`. [Sincronización de Blueprint](https://render.com/docs/infrastructure-as-code), [Comprobaciones de Render](https://render.com/docs/health-checks)

### Autorizar una descarga desde la aplicación

Abre la URL de la aplicación, pega el enlace de un video y elige el formato y la calidad. Pulsa **Descargar ahora**. Si el video necesita aprobación, aparece **Autorizar este video** en el formulario. El operador verifica que la descarga, la conversión y el acceso desde el servicio estén permitidos, introduce el código de Render, marca la confirmación y vuelve a pulsar **Descargar ahora**. La aprobación se aplica a esa solicitud. Si falta el código y el video no está preautorizado, el servidor rechaza la descarga.

La aplicación comprueba el código y la confirmación para cada solicitud que requiera aprobación. El procesamiento sigue sujeto a las restricciones de acceso de YouTube. Mantén el código fuera de Git y úsalo en la URL HTTPS del servicio. [Condiciones de acceso de YouTube](https://www.youtube.com/t/terms)

### 3. Comprobar el primer despliegue

- Abre la URL HTTPS en una ventana privada y comprueba que se muestra directamente la aplicación.
- Prueba una descarga corta con un video autorizado. En las herramientas de red del navegador, comprueba que `/api/preview`, `/api/start-download` y la entrega usan el mismo host que el frontend. Comprueba que MP4 ofrezca como máximo 720p y que otro perfil del navegador reciba un 404 al abrir el enlace de descarga.
- Consulta **Logs** y **Metrics** en Render para detectar problemas de extracción, CPU o memoria. Una restricción de YouTube debe mantenerse aunque el video figure en la lista autorizada.

El Blueprint admite una conversión activa y hasta dos tareas entre ejecución y espera. Los archivos caducan a los 15 minutos y se limpian cada 30 segundos. Gunicorn usa un proceso con cuatro hilos para compartir el registro de tareas. Render Free dispone de CPU y RAM limitadas, suspende el servicio tras 15 minutos de inactividad y usa almacenamiento efímero. Valida allí la disponibilidad de YouTube y el rendimiento real a 720p. [Limitaciones del plan Free](https://render.com/docs/free)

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
