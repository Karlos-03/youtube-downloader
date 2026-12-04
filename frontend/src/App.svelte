<script>
  import { onDestroy } from 'svelte';
  import Icon from './lib/Icon.svelte';
  import './studio.css';

  const apiBase = (import.meta.env.VITE_API_BASE_URL?.trim() || '/api').replace(/\/+$/, '');
  const maxUrlLength = 2048;
  const formats = [
    { id: 'mp3', label: 'MP3', detail: 'Audio universal', icon: 'headphones' },
    { id: 'm4a', label: 'M4A', detail: 'Audio AAC', icon: 'wave' },
    { id: 'mp4', label: 'MP4', detail: 'Video y audio', icon: 'video' },
  ];
  const shortHosts = new Set(['youtu.be', 'www.youtu.be']);
  const youtubeHosts = new Set(['youtube.com', 'www.youtube.com', 'm.youtube.com', 'music.youtube.com',
    'youtube-nocookie.com', 'www.youtube-nocookie.com', ...shortHosts]);
  const defaultQualities = {
    mp3: [320, 256, 192, 128].map(value => ({ value, label: `${value} kbps` })),
    m4a: [{ value: null, label: 'AAC automático' }],
    mp4: [{ value: null, label: 'Mejor calidad disponible' }],
  };
  const numberFormat = new Intl.NumberFormat('es', { maximumFractionDigits: 1 });
  const statusMessages = {
    pendiente: 'Preparando…',
    iniciando: 'Preparando…',
    descargando: 'Descargando...',
    procesando: 'Convirtiendo el archivo...',
    finalizando: 'Finalizando…',
    cancelando: 'Cancelando…',
    cancelado: 'Procesamiento cancelado',
    completado: '¡Listo!',
    error: 'Error',
  };

  let youtubeUrl = $state('');
  let selectedFormat = $state('mp3');
  let taskStatus = $state(null);
  let taskId = $state('');
  let busy = $state(false);
  let cancelPending = $state(false);
  let cancelError = $state('');
  let fileError = $state('');
  let previewState = $state(null);
  let chosenQuality = $state(null);
  let approvalVideoId = $state(null);
  let approvalCode = $state('');
  let permissionConfirmed = $state(false);
  let videoId = $derived(parseVideoId(youtubeUrl));
  let needsApproval = $derived(approvalVideoId !== null && approvalVideoId === videoId);
  let currentPreview = $derived(previewState?.id === videoId ? previewState : null);
  let preview = $derived(currentPreview?.data);
  let qualities = $derived(preview?.qualities?.[selectedFormat] ?? defaultQualities[selectedFormat]);
  let quality = $derived((chosenQuality?.id === videoId && chosenQuality?.format === selectedFormat
    ? qualities.find(option => option.value === chosenQuality.value) : null) ?? qualities[0]);
  let activeRequest = null;
  let fileRequest = null;
  let downloadFrame;
  let pollTimer;
  let progress = $derived.by(() => {
    if (taskStatus?.status === 'completado') return 100;
    const transfer = taskStatus?.transfer;
    if (transfer?.downloaded_bytes == null || !(transfer.total_bytes > 0)) return undefined;
    return Math.min(100, Math.round(100 * transfer.downloaded_bytes / transfer.total_bytes));
  });

  function parseVideoId(value) {
    const link = value.trim();
    const host = /^https?:\/\/([a-z0-9.-]+)(?=[/?#]|$)/i.exec(link)?.[1].toLowerCase();
    if (!youtubeHosts.has(host) || /\s/.test(link)) return null;
    let url;
    try { url = new URL(link); } catch { return null; }
    const path = url.pathname.replace(/^\/+|\/+$/g, '').split('/');
    let id;
    if (shortHosts.has(host) && path.length === 1) id = path[0];
    else if (path.length === 1 && path[0] === 'watch' && !host.endsWith('youtube-nocookie.com')) {
      const ids = url.searchParams.getAll('v');
      if (ids.length === 1) id = ids[0];
    } else if (path.length === 2 && ['shorts', 'live', 'embed', 'v'].includes(path[0])) id = path[1];
    return id && /^[\w-]{11}$/.test(id) ? id : null;
  }

  $effect(() => {
    const id = videoId;
    if (!id) {
      previewState = null;
      return;
    }
    const controller = new AbortController();
    let current = true;
    previewState = { id, loading: true };
    const timer = setTimeout(async () => {
      const url = `https://www.youtube.com/watch?v=${id}`;
      try {
        const data = await fetchApi(`/preview?url=${encodeURIComponent(url)}`, controller);
        if (current) previewState = { id, data };
      } catch (error) {
        if (current) previewState = { id, error: error.message, data: error.cause };
      }
    }, 350);
    return () => {
      current = false;
      clearTimeout(timer);
      controller.abort();
    };
  });

  function formatDuration(value) {
    if (!(value > 0)) return 'No disponible';
    const seconds = Math.round(value);
    const parts = [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60];
    if (!parts[0]) parts.shift();
    return parts.map((part, index) => index ? String(part).padStart(2, '0') : part).join(':');
  }

  function formatSize(bytes) {
    if (!(bytes > 0)) return 'No disponible';
    return bytes >= 1024 ** 2
      ? `≈ ${numberFormat.format(bytes / 1024 ** 2)} MiB`
      : `≈ ${numberFormat.format(bytes / 1024)} KiB`;
  }

  async function fetchApi(path, controller, options = {}) {
    const timeout = setTimeout(() => controller.abort(), 35_000);
    try {
      const response = await fetch(`${apiBase}${path}`, {
        credentials: 'same-origin', ...options, signal: controller.signal,
      });
      const data = options.method === 'HEAD' ? null : await response.json().catch(() => null);
      if (!response.ok || (options.method !== 'HEAD' && !data)) {
        const message = {
          404: 'El archivo ha caducado o ya no está disponible. Inicia otra descarga.',
          429: 'El servidor está ocupado. Inténtalo más tarde.',
        }[response.status];
        throw new Error(data?.error || message || 'El servidor no está disponible o devolvió una respuesta inesperada.', { cause: data });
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
    const requestData = { url, format: selectedFormat, quality: quality?.value ?? null };
    if (needsApproval) {
      requestData.video_approval_code = approvalCode.trim();
      requestData.download_permission_confirmed = permissionConfirmed;
      approvalCode = '';
      permissionConfirmed = false;
    }

    cancelRequests();
    const controller = new AbortController();
    activeRequest = controller;
    busy = true;
    cancelError = '';
    fileError = '';
    taskStatus = { status: 'pendiente', progress: 0 };
    taskId = '';
    const deadline = Date.now() + 25 * 60 * 1000;
    try {
      const data = await fetchApi('/start-download', controller, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(requestData),
      });
      if (activeRequest !== controller) return;
      if (typeof data.task_id !== 'string' || !data.task_id) throw new Error('El servidor no devolvió una tarea válida.');
      clearVideoApproval();
      taskId = data.task_id;
      await pollStatus(controller, taskId, deadline);
    } catch (error) {
      if (activeRequest === controller && youtubeUrl.trim() === url && error.cause?.code === 'video_approval_required') {
        approvalVideoId = videoId;
      }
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
      if (['completado', 'error', 'cancelado'].includes(data.status)) {
        activeRequest = null;
        busy = false;
        if (data.status === 'completado') void requestFile(id);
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

  function transferSize(bytes) {
    return bytes >= 1_000_000
      ? numberFormat.format(bytes / 1_000_000) + ' MB'
      : numberFormat.format(bytes / 1000) + ' KB';
  }

  async function cancelTask() {
    const id = taskId;
    if (!id || cancelPending) return;
    cancelPending = true;
    cancelError = '';
    const controller = new AbortController();
    const previous = activeRequest;
    clearTimeout(pollTimer);
    activeRequest = controller;
    previous?.abort();
    try {
      const data = await fetchApi('/cancel/' + encodeURIComponent(id), controller, { method: 'POST' });
      if (activeRequest === controller && data.status === 'cancelando') {
        taskStatus = { status: 'cancelando' };
      }
    } catch (error) {
      if (activeRequest === controller) cancelError = error.message;
    } finally {
      cancelPending = false;
      if (activeRequest === controller) {
        const polling = new AbortController();
        activeRequest = polling;
        await pollStatus(polling, id, Date.now() + 25 * 60 * 1000);
      }
    }
  }

  function clearForm() {
    cancelRequests();
    clearVideoApproval();
    youtubeUrl = '';
    cancelError = '';
    fileError = '';
    chosenQuality = null;
    taskStatus = null;
    taskId = '';
    busy = false;
  }

  function clearVideoApproval() {
    approvalVideoId = null;
    approvalCode = '';
    permissionConfirmed = false;
  }

  function downloadPath(id) {
    return `/download/${encodeURIComponent(id)}`;
  }

  function downloadFile(event) {
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    void requestFile(taskId);
  }

  async function requestFile(id) {
    if (fileRequest || id !== taskId || taskStatus?.status !== 'completado') return;
    fileError = '';
    const controller = new AbortController();
    fileRequest = controller;
    const path = downloadPath(id);
    try {
      await fetchApi(path, controller, { method: 'HEAD', cache: 'no-store' });
      if (fileRequest === controller) {
        // Only the server's attachment response should trigger a save.
        downloadFrame.src = apiBase + path;
      }
    } catch (error) {
      if (fileRequest === controller) {
        fileError = error.message;
      }
    } finally {
      if (fileRequest === controller) fileRequest = null;
    }
  }

  onDestroy(cancelRequests);
</script>

<iframe bind:this={downloadFrame} name="file-delivery" title="Entrega de archivos" hidden></iframe>

<header class="site-header">
  <div class="site-width header-inner">
    <div class="brand"><span class="brand-mark"><Icon name="download" size={21} /></span> YouTube Downloader</div>
    <p class="usage"><Icon name="shield" size={16} /> <span>Contenido autorizado</span></p>
  </div>
</header>

<main class="site-width">
  <div class="intro">
    <h1>Descarga video y audio</h1>
    <p>Introduce un enlace de YouTube y elige cómo quieres guardar el archivo.</p>
  </div>

  <div class="workspace">
    <form class="panel setup" onsubmit={startDownload}>
      <section class="source">
        <label for="video-url" class="field-label">Enlace del video</label>
        <div class="url-field">
          <Icon name="link" size={19} />
          <input id="video-url" type="text" inputmode="url" autocomplete="off" spellcheck="false"
            maxlength={maxUrlLength} bind:value={youtubeUrl} placeholder="https://www.youtube.com/watch?v=…" oninput={clearVideoApproval} />
        </div>
      </section>

      <div class="settings">
        <fieldset>
          <legend class="field-label">Formato</legend>
          <div class="format-options">
            {#each formats as format (format.id)}
              <label class="format-option">
                <input type="radio" name="format" value={format.id} aria-label={format.label} bind:group={selectedFormat} />
                <span class="format-content">
                  <span class="format-icon"><Icon name={format.icon} size={21} /></span>
                  <span class="format-choice"><Icon name="check" size={11} /></span>
                  <strong>{format.label}</strong>
                  <span class="format-detail">{format.detail}</span>
                </span>
              </label>
            {/each}
          </div>
        </fieldset>

        <div class="quality">
          <label for="download-quality" class="field-label">{selectedFormat === 'mp4' ? 'Resolución' : 'Calidad de audio'}</label>
          <div class="select-field">
            <select id="download-quality" value={String(quality?.value ?? '')} onchange={event => {
              const value = event.currentTarget.value;
              chosenQuality = { id: videoId, format: selectedFormat, value: value ? Number(value) : null };
            }}>
              {#each qualities as option (option.value)}
                <option value={String(option.value ?? '')}>{option.label}</option>
              {/each}
            </select>
            <span class="select-icon"><Icon name="chevron" size={17} /></span>
          </div>
          {#if selectedFormat === 'm4a'}
            <p class="quality-note">Los perfiles indican un máximo. El resultado depende del bitrate de origen.</p>
          {:else if selectedFormat === 'mp3'}
            <p class="quality-note">La calidad está limitada por el audio de origen.</p>
          {:else if quality?.value && !quality.verified}
            <p class="quality-note">La salida puede ser menor. El servidor comprueba la pista al iniciar.</p>
          {/if}
        </div>
      </div>

      <div class="form-end">
        {#if needsApproval}
          <fieldset class="approval">
            <legend class="field-label">Autorizar este video</legend>
            <label for="video-approval-code">Código de autorización del servicio</label>
            <div class="url-field">
              <input id="video-approval-code" type="password" maxlength="128" autocomplete="off"
                bind:value={approvalCode} required disabled={busy} />
            </div>
            <label class="approval-confirmation">
              <input type="checkbox" bind:checked={permissionConfirmed} required disabled={busy} />
              <span>Confirmo que tengo permiso para descargar y convertir este video y que el acceso desde el servicio está autorizado.</span>
            </label>
          </fieldset>
        {/if}
        <p class="estimated-size" aria-live="polite"><span>Tamaño estimado</span><strong>{formatSize(quality?.estimated_bytes)}</strong></p>
        <div class="actions">
          <button type="button" class="button secondary" onclick={clearForm} disabled={cancelPending || taskStatus?.status === 'cancelando'}>Limpiar</button>
          <button type="submit" class="button primary" disabled={busy}>
            <Icon name="download" size={18} /> {busy ? 'Procesando...' : 'Descargar ahora'}
          </button>
        </div>
      </div>
    </form>

    <div class="details">
      <section class="panel preview-panel" aria-label="Información del video">
        <h2><Icon name="video" size={19} /> Vista previa</h2>
        {#if currentPreview?.loading}
          <div class="preview-placeholder" role="status">
            <span class="spinner" aria-hidden="true"></span>
            <p>Cargando información del video…</p>
          </div>
        {:else if currentPreview?.error}
          <div class="preview-placeholder" role="status">
            <Icon name="alert" size={27} />
            <p>{currentPreview.error}</p>
          </div>
        {:else if preview}
          <div class="preview">
            {#if preview.thumbnail_url}
              <img class="thumbnail" src={preview.thumbnail_url} alt="" referrerpolicy="no-referrer" />
            {:else}
              <div class="thumbnail thumbnail-fallback"><Icon name="video" size={30} /></div>
            {/if}
            <div class="preview-info">
              <h3>{preview.title || 'Título no disponible'}</h3>
              <p>{preview.channel || 'Canal no disponible'}</p>
              <p class="duration"><Icon name="clock" size={14} /> <span>Duración {formatDuration(preview.duration_seconds)}</span></p>
            </div>
          </div>
          {#if preview.notice}<p class="preview-message" role="status">{preview.notice}</p>{/if}
        {:else}
          <div class="preview-placeholder">
            <span class="preview-icon"><Icon name="video" size={26} /></span>
            <p>Introduce un enlace para ver la información del video.</p>
          </div>
        {/if}
      </section>

      {#if taskStatus}
        <section class="panel processing" aria-label="Procesamiento">
          <h2><Icon name="wave" size={19} /> Procesamiento</h2>
          {#if taskStatus.status === 'error'}
            {@render errorMessage(taskStatus.error || 'No se pudo completar la descarga.')}
          {:else}
            <div class="status-line">
              <span class="task-phase" role="status">
                {#if taskStatus.status === 'completado'}<Icon name="check" size={16} />
                {:else if busy}<span class="status-dot" aria-hidden="true"></span>{/if}
                {statusMessages[taskStatus.status]}
              </span>
              {#if progress !== undefined}
                <strong class="percent">{taskStatus.transfer?.total_estimated ? '≈ ' : ''}{progress}%</strong>
              {/if}
            </div>
            {#if busy || progress !== undefined}
              <div class="progress-track" class:indeterminate={progress === undefined}
                role="progressbar" aria-label={taskStatus.transfer ? 'Progreso de la pista' : 'Progreso de la descarga'} aria-valuenow={progress}>
                <div class="progress-fill" style:width={(progress ?? 32) + '%'}></div>
              </div>
            {/if}

            {#if taskStatus.transfer}
              {@const transfer = taskStatus.transfer}
              {#if transfer.downloaded_bytes || transfer.total_bytes || transfer.speed_bps || transfer.eta_seconds != null}
                <dl class="metrics" aria-label="Datos de la transferencia actual">
                  {#if transfer.downloaded_bytes || transfer.total_bytes}
                    <div class="metric metric-size">
                      <dt>Tamaño de la pista</dt>
                      <dd>{transfer.downloaded_bytes ? transferSize(transfer.downloaded_bytes) : '—'}{transfer.total_bytes ? ' / ' + (transfer.total_estimated ? '≈ ' : '') + transferSize(transfer.total_bytes) : ''}</dd>
                    </div>
                  {/if}
                  {#if transfer.speed_bps}
                    <div class="metric"><dt>Velocidad</dt><dd>{transferSize(transfer.speed_bps)}/s</dd></div>
                  {/if}
                  {#if transfer.eta_seconds != null}
                    <div class="metric">
                      <dt>Tiempo restante de la pista</dt>
                      <dd>≈ {transfer.eta_seconds < 60 ? Math.ceil(transfer.eta_seconds) + ' s' : formatDuration(transfer.eta_seconds)}</dd>
                    </div>
                  {/if}
                </dl>
              {/if}
            {/if}

            {#if busy}
              <button type="button" class="button secondary cancel-button" onclick={cancelTask}
                disabled={!taskId || cancelPending || taskStatus.status === 'cancelando'}><Icon name="close" size={16} /> Cancelar</button>
            {/if}
            {#if cancelError}{@render errorMessage(cancelError)}{/if}
            {#if taskStatus.status === 'completado'}
              <a class="button secondary manual-download" href={apiBase + downloadPath(taskId)} target="file-delivery" onclick={downloadFile}>
                <Icon name="download" size={18} /> <span>Bajar: {taskStatus.filename}</span>
              </a>
              {#if fileError}{@render errorMessage(fileError)}{/if}
            {/if}
          {/if}
        </section>
      {/if}
    </div>
  </div>
</main>

{#snippet errorMessage(message)}
  <div class="error-message" role="alert"><Icon name="alert" size={18} /><p>{message}</p></div>
{/snippet}
