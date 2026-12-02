<script>
  import { onDestroy } from 'svelte';

  const apiBase = (import.meta.env.VITE_API_BASE_URL?.trim() || '/api').replace(/\/+$/, '');
  const statusMessages = {
    pendiente: 'Esperando...',
    iniciando: 'Obteniendo información...',
    descargando: 'Descargando...',
    procesando: 'Convirtiendo el archivo...',
    completado: '¡Listo!',
    error: 'Error',
  };

  let youtubeUrl = $state('');
  let selectedFormat = $state('mp3');
  let taskStatus = $state(null);
  let taskId = $state('');
  let busy = $state(false);
  let activeRequest = null;
  let fileRequest = null;
  let pollTimer;
  let progress = $derived(Math.max(0, Math.min(100, Math.round(Number(taskStatus?.progress) || 0))));

  async function fetchApi(path, controller, options = {}) {
    const timeout = setTimeout(() => controller.abort(), 35_000);
    try {
      const response = await fetch(`${apiBase}${path}`, { ...options, signal: controller.signal });
      const data = options.method === 'HEAD' ? null : await response.json().catch(() => null);
      if (!response.ok || (options.method !== 'HEAD' && !data)) {
        throw new Error(data?.error || 'El servidor no está disponible o devolvió una respuesta inesperada.');
      }
      return data;
    } catch (error) {
      if (controller.signal.aborted) throw new Error('El servidor tardó demasiado en responder. Inténtalo de nuevo.');
      if (error instanceof TypeError) throw new Error('No se pudo conectar con el servidor. Revisa tu conexión.');
      throw error;
    } finally {
      clearTimeout(timeout);
    }
  }

  async function startDownload(event) {
    event.preventDefault();
    if (busy) return;
    const url = youtubeUrl.trim();
    if (!url) {
      taskStatus = { status: 'error', error: 'Introduce el enlace de un video de YouTube.' };
      return;
    }

    cancelRequests();
    const controller = new AbortController();
    activeRequest = controller;
    busy = true;
    taskStatus = { status: 'pendiente', progress: 0 };
    taskId = '';
    const deadline = Date.now() + 25 * 60 * 1000;
    try {
      const data = await fetchApi('/start-download', controller, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url, format: selectedFormat }),
      });
      if (activeRequest !== controller) return;
      if (typeof data.task_id !== 'string' || !data.task_id) throw new Error('El servidor no devolvió una tarea válida.');
      taskId = data.task_id;
      await pollStatus(controller, taskId, deadline);
    } catch (error) {
      showError(controller, error);
    }
  }

  async function pollStatus(controller, id, deadline) {
    try {
      if (Date.now() >= deadline) throw new Error('La tarea demoró demasiado. Inténtalo de nuevo.');
      const data = await fetchApi(`/status/${encodeURIComponent(id)}`, controller);
      if (activeRequest !== controller) return;
      if (!Object.hasOwn(statusMessages, data.status)) throw new Error('El servidor devolvió un estado desconocido.');
      taskStatus = data;
      if (data.status === 'completado' || data.status === 'error') {
        activeRequest = null;
        busy = false;
      } else {
        pollTimer = setTimeout(() => pollStatus(controller, id, deadline), 1500);
      }
    } catch (error) {
      showError(controller, error);
    }
  }

  function showError(controller, error) {
    if (activeRequest !== controller) return;
    taskStatus = { status: 'error', error: error.message };
    activeRequest = null;
    busy = false;
  }

  function cancelRequests() {
    clearTimeout(pollTimer);
    activeRequest?.abort();
    fileRequest?.abort();
    activeRequest = null;
    fileRequest = null;
  }

  function clearForm() {
    cancelRequests();
    youtubeUrl = '';
    taskStatus = null;
    taskId = '';
    busy = false;
  }

  async function downloadFile(event) {
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    if (fileRequest) return;
    const controller = new AbortController();
    fileRequest = controller;
    const path = `/download/${encodeURIComponent(taskId)}`;
    const link = event.currentTarget.cloneNode();
    try {
      await fetchApi(path, controller, { method: 'HEAD' });
      if (fileRequest === controller) {
        document.body.append(link);
        link.click();
        link.remove();
      }
    } catch {
      if (fileRequest === controller) {
        taskStatus = { status: 'error', error: 'No se pudo obtener el archivo. Puede haber caducado. Inicia otra descarga.' };
      }
    } finally {
      if (fileRequest === controller) fileRequest = null;
    }
  }

  onDestroy(cancelRequests);
</script>

<main>
  <div class="card">
    <div class="header">
      <div class="icon">🎵</div>
      <h1>YouTube Downloader</h1>
      <p>Descarga tus videos y música autorizados</p>
    </div>

    <form onsubmit={startDownload} class="form">
      <div class="input-group">
        <label for="video-url">Enlace del video</label>
        <input id="video-url" type="text" inputmode="url" maxlength="2048" bind:value={youtubeUrl} placeholder="Pega el link de YouTube aquí..." />
      </div>

      <div class="input-group">
        <label for="download-format">Formato</label>
        <div class="select-wrapper">
          <select id="download-format" bind:value={selectedFormat}>
            <option value="mp3">🎧 Audio (MP3) - Compatible</option>
            <option value="m4a">✨ Audio (M4A) - Mejor Calidad</option>
            <option value="mp4">🎬 Video (MP4)</option>
          </select>
        </div>
      </div>

      <div class="actions">
        <button type="button" class="btn-secondary" onclick={clearForm}>
          Limpiar
        </button>
        <button type="submit" class="btn-primary" disabled={busy}>
          {busy ? 'Procesando...' : 'Descargar Ahora'}
        </button>
      </div>
    </form>

    {#if taskStatus}
      <div class="status-card {taskStatus.status}">
        {#if taskStatus.status === 'error'}
          <div class="error-msg" role="alert">❌ {taskStatus.error || 'No se pudo completar la descarga.'}</div>
        {:else}
          <div class="info">
            <span class="status-text" role="status">{statusMessages[taskStatus.status]}</span>
            <span class="percent">{progress}%</span>
          </div>
          
          <div class="progress-bg" role="progressbar" aria-label="Progreso de la descarga" aria-valuenow={progress}>
            <div class="progress-fill" style:width={`${progress}%`}></div>
          </div>

          {#if taskStatus.status === 'completado'}
            <a class="download-btn" href={`${apiBase}/download/${encodeURIComponent(taskId)}`} download onclick={downloadFile}>
              ⬇️ Bajar: {taskStatus.filename}
            </a>
          {/if}
        {/if}
      </div>
    {/if}
  </div>
</main>

<style>
  :global(body) {
    background: #0f172a;
    color: #e2e8f0;
    margin: 0;
    font-family: 'Inter', system-ui, sans-serif;
    display: flex;
    justify-content: center;
    align-items: center;
    min-height: 100vh;
    min-height: 100dvh;
  }

  :global(#app) {
    width: 100%;
    max-width: 512px;
    text-align: center;
  }

  main {
    box-sizing: border-box;
    width: 100%;
    padding: 1rem;
  }

  .card {
    background: #1e293b;
    border-radius: 20px;
    padding: 2rem;
    box-shadow: 0 10px 40px rgba(0, 0, 0, 0.5);
    border: 1px solid #334155;
  }

  .header {
    text-align: center;
    margin-bottom: 2rem;
  }

  .icon { font-size: 3rem; margin-bottom: 0.5rem; }
  
  h1 {
    margin: 0;
    font-size: 1.8rem;
    background: linear-gradient(to right, #4ade80, #3b82f6);
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
    font-weight: 800;
  }

  p { color: #94a3b8; margin-top: 0.5rem; font-size: 0.9rem; }

  .form { display: flex; flex-direction: column; gap: 1.2rem; }

  .input-group label {
    display: block;
    margin-bottom: 0.5rem;
    font-size: 0.85rem;
    font-weight: 600;
    color: #cbd5e1;
  }

  input, select {
    width: 100%;
    padding: 0.8rem;
    background: #0f172a;
    border: 1px solid #334155;
    border-radius: 10px;
    color: white;
    font-size: 1rem;
    outline: none;
    transition: 0.2s;
    box-sizing: border-box;
  }

  input:focus, select:focus {
    border-color: #3b82f6;
    box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.2);
  }

  .actions { display: grid; grid-template-columns: 1fr 2fr; gap: 1rem; margin-top: 1rem; }

  button {
    padding: 0.8rem;
    border-radius: 10px;
    border: none;
    font: inherit;
    font-weight: 600;
    cursor: pointer;
    transition: transform 0.1s;
  }

  button:active { transform: scale(0.98); }

  .btn-secondary { background: #334155; color: white; }
  .btn-secondary:hover { background: #475569; }

  .btn-primary {
    background: linear-gradient(135deg, #2563eb, #7c3aed);
    color: white;
  }
  .btn-primary:hover { opacity: 0.9; }
  .btn-primary:disabled { opacity: 0.5; cursor: not-allowed; background: #475569; }

  /* Status Card */
  .status-card {
    margin-top: 1.5rem;
    background: #0f172a;
    padding: 1rem;
    border-radius: 12px;
    border: 1px solid #334155;
  }

  .info { display: flex; justify-content: space-between; font-size: 0.9rem; margin-bottom: 0.5rem; }
  .percent { font-weight: bold; color: #4ade80; }

  .progress-bg {
    height: 8px;
    background: #334155;
    border-radius: 4px;
    overflow: hidden;
  }

  .progress-fill {
    height: 100%;
    background: linear-gradient(90deg, #4ade80, #3b82f6);
    transition: width 0.3s ease;
  }

  .download-btn {
    display: block;
    margin-top: 1rem;
    background: #10b981;
    color: white;
    text-align: center;
    padding: 0.8rem;
    border-radius: 10px;
    text-decoration: none;
    font-weight: bold;
    overflow-wrap: anywhere;
    animation: popIn 0.3s ease;
  }
  
  .download-btn:hover { background: #059669; }

  .error-msg { color: #ef4444; text-align: center; font-weight: bold; }

  @keyframes popIn {
    from { opacity: 0; transform: translateY(10px); }
    to { opacity: 1; transform: translateY(0); }
  }

  @media (max-width: 420px) {
    .card { padding: 1.25rem; }
    .actions { gap: 0.5rem; }
  }
</style>
