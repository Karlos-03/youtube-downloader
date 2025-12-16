<script>
  import { onDestroy } from 'svelte';

  let youtubeUrl = '';
  let selectedFormat = 'mp3';
  let taskStatus = null; 
  let taskId = '';
  let pollingInterval = null;

  // 🔴 CAMBIO IMPORTANTE: Usamos TU dirección IP real
  const API_BASE_URL = 'http://192.168.43.227:5000/api';

  async function startDownload() {
    if (!youtubeUrl || !youtubeUrl.trim()) return;

    taskStatus = { status: 'pendiente', progress: 0 };
    taskId = '';
    clearIntervalIfExists();

    try {
      const res = await fetch(`${API_BASE_URL}/start-download`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: youtubeUrl.trim(), format: selectedFormat })
      });

      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Error al iniciar');

      taskId = data.task_id;
      pollStatus();
      pollingInterval = setInterval(pollStatus, 1500);
    } catch (e) {
      taskStatus = { status: 'error', error: e.message };
    }
  }

  async function pollStatus() {
    if (!taskId) return;
    try {
      const res = await fetch(`${API_BASE_URL}/status/${taskId}`);
      const data = await res.json();
      
      if (data.progress) data.progress = Number(data.progress).toFixed(0);
      taskStatus = data;

      if (data.status === 'completado' || data.status === 'error') {
        clearIntervalIfExists();
      }
    } catch (e) {
      clearIntervalIfExists();
    }
  }

  function clearIntervalIfExists() {
    if (pollingInterval) {
      clearInterval(pollingInterval);
      pollingInterval = null;
    }
  }

  onDestroy(() => clearIntervalIfExists());

  function getDownloadLink() {
    return taskId ? `${API_BASE_URL}/download/${taskId}` : '#';
  }
</script>

<main>
  <div class="card">
    <div class="header">
      <div class="icon">🎵</div>
      <h1>YouTube Downloader</h1>
      <p>Descarga tus videos y música favorita</p>
    </div>

    <form on:submit|preventDefault={startDownload} class="form">
      <div class="input-group">
        <label>Enlace del video</label>
        <input type="text" bind:value={youtubeUrl} placeholder="Pega el link de YouTube aquí..." />
      </div>

      <div class="input-group">
        <label>Formato</label>
        <div class="select-wrapper">
          <select bind:value={selectedFormat}>
            <option value="mp3">🎧 Audio (MP3) - Compatible</option>
            <option value="m4a">✨ Audio (M4A) - Mejor Calidad</option>
            <option value="mp4">🎬 Video (MP4)</option>
          </select>
        </div>
      </div>

      <div class="actions">
        <button type="button" class="btn-secondary" on:click={() => { youtubeUrl=''; taskStatus=null; }}>
          Limpiar
        </button>
        <button type="submit" class="btn-primary" disabled={taskStatus && ['pendiente', 'iniciando', 'descargando'].includes(taskStatus.status)}>
          {taskStatus && taskStatus.status === 'descargando' ? 'Procesando...' : 'Descargar Ahora'}
        </button>
      </div>
    </form>

    {#if taskStatus}
      <div class="status-card {taskStatus.status}">
        {#if taskStatus.status === 'error'}
          <div class="error-msg">❌ {taskStatus.error}</div>
        {:else}
          <div class="info">
            <span class="status-text">
              {#if taskStatus.status === 'pendiente'}Esperando...{/if}
              {#if taskStatus.status === 'iniciando'}Obteniendo información...{/if}
              {#if taskStatus.status === 'descargando'}Descargando...{/if}
              {#if taskStatus.status === 'completado'}¡Listo!{/if}
            </span>
            <span class="percent">{taskStatus.progress || 0}%</span>
          </div>
          
          <div class="progress-bg">
            <div class="progress-fill" style="width: {taskStatus.progress || 0}%"></div>
          </div>

          {#if taskStatus.status === 'completado'}
            <a class="download-btn" href={getDownloadLink()} download>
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
  }

  main {
    width: 100%;
    max-width: 480px;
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
    animation: popIn 0.3s ease;
  }
  
  .download-btn:hover { background: #059669; }

  .error-msg { color: #ef4444; text-align: center; font-weight: bold; }

  @keyframes popIn {
    from { opacity: 0; transform: translateY(10px); }
    to { opacity: 1; transform: translateY(0); }
  }
</style>