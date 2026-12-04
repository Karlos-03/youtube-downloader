import { expect, test } from '@playwright/test';

test('mantiene la vista previa actual y ajusta la estimación a la calidad elegida', async ({ page }) => {
  const oldId = 'fixture0001';
  const newId = 'fixture0002';
  const mp3 = [320, 256, 192, 128].map(value => ({
    value, label: `${value} kbps`, estimated_bytes: value * 10_000,
  }));
  const qualities = {
    mp3,
    m4a: [
      { value: null, label: 'AAC automático · conserva el origen', estimated_bytes: 960_000 },
      { value: 128, label: 'Hasta 128 kbps', estimated_bytes: 700_000 },
      { value: 192, label: 'Hasta 192 kbps', estimated_bytes: 960_000 },
      { value: 256, label: 'Hasta 256 kbps', estimated_bytes: 960_000 },
    ],
    mp4: [
      { value: null, label: 'Mejor calidad disponible', estimated_bytes: 5_000_000 },
      { value: 360, label: '360p · verificada', verified: true, estimated_bytes: 2_000_000 },
      { value: 720, label: 'Hasta 720p · sin pista nativa', verified: false, estimated_bytes: null },
    ],
  };
  let releaseOld;
  const oldResponse = new Promise(resolve => { releaseOld = resolve; });
  const requested = [];
  const confirmedPreviews = [];
  const starts = [];
  await page.route('https://i.ytimg.com/**', route => route.fulfill({ status: 204 }));
  await page.route('**/api/preview?*', async route => {
    const url = new URL(route.request().url()).searchParams.get('url');
    const id = new URL(url).searchParams.get('v');
    requested.push(id);
    if (id === oldId) await oldResponse;
    await route.fulfill({ json: {
      title: id === oldId ? 'Video anterior' : 'Video actual', channel: 'Canal sintético',
      thumbnail_url: `https://i.ytimg.com/vi/${id}/hqdefault.jpg`, duration_seconds: 95,
      formats_verified: true, qualities,
    } });
  });
  await page.route('**/api/start-download', route => {
    starts.push(route.request().postDataJSON());
    return route.fulfill({ status: 429, json: { error: 'Solicitud de prueba recibida' } });
  });
  await page.route('**/api/preview', route => {
    confirmedPreviews.push(route.request().postDataJSON());
    return route.fulfill({ json: { title: 'Video confirmado', formats_verified: true, qualities } });
  });

  await page.goto('/');
  const urlInput = page.getByLabel('Enlace del video');
  await urlInput.fill(`https://youtu.be/${oldId}`);
  await expect(page.getByText('Cargando información del video…')).toBeVisible();
  await expect.poll(() => requested).toEqual([oldId]);
  await urlInput.fill(`https://youtu.be/${newId}`);
  const preview = page.getByRole('region', { name: 'Información del video' });
  await expect(preview).toContainText('Video actual');
  await expect(preview).toContainText('Canal sintético');
  await expect(preview).toContainText('Duración 1:35');
  await expect(preview.locator('img')).toHaveAttribute('src', new RegExp(newId));
  releaseOld();
  await urlInput.fill(`https://www.youtube.com/watch?v=${newId}&t=12`);

  const size = page.locator('.estimated-size');
  const initialSize = await size.textContent();
  await page.getByLabel('Calidad de audio').selectOption('128');
  await expect(size).not.toHaveText(initialSize);
  await expect(size).toContainText('≈');
  await page.getByRole('radio', { name: 'M4A' }).check();
  const audio = page.getByLabel('Calidad de audio');
  await expect(audio.locator('option')).toHaveText([
    'AAC automático · conserva el origen', 'Hasta 128 kbps', 'Hasta 192 kbps', 'Hasta 256 kbps',
  ]);
  await audio.selectOption('128');
  await expect(size).toContainText('KiB');
  await page.getByRole('radio', { name: 'MP4' }).check();
  const resolution = page.getByLabel('Resolución');
  await expect(resolution.locator('option')).toHaveText([
    'Mejor calidad disponible', '360p · verificada', 'Hasta 720p · sin pista nativa',
  ]);
  await resolution.selectOption('720');
  await expect(size).toContainText('No disponible');
  await expect(preview).toContainText('Video actual');
  expect(requested).toEqual([oldId, newId]);
  expect(starts).toHaveLength(0);
  const submit = page.getByRole('button', { name: 'Descargar Ahora' });
  const permission = page.getByRole('checkbox', { name: /Confirmo que tengo permiso/ });
  await submit.click();
  await expect(permission).toBeFocused();
  expect(starts).toHaveLength(0);
  expect(confirmedPreviews).toHaveLength(0);
  await permission.check();
  await expect(preview).toContainText('Video confirmado');
  expect(confirmedPreviews).toEqual([{ url: `https://www.youtube.com/watch?v=${newId}`, download_permission_confirmed: true }]);
  await submit.click();
  await expect(page.getByRole('alert')).toContainText('Solicitud de prueba recibida');
  expect(starts).toEqual([{
    url: `https://www.youtube.com/watch?v=${newId}&t=12`, format: 'mp4', quality: 720, download_permission_confirmed: true,
  }]);
  await urlInput.fill(`https://youtu.be/${oldId}`);
  await expect(permission).not.toBeChecked();
});

test('la ficha básica mantiene perfiles seleccionables y tamaños desconocidos', async ({ page }) => {
  await page.route('**/api/preview?*', route => route.fulfill({ json: {
    title: 'Ficha básica', channel: 'Canal', duration_seconds: null,
    qualities: {
      mp4: [
        { value: null, label: 'Mejor calidad disponible', estimated_bytes: null },
        ...[360, 480].map(value => ({ value, label: `Hasta ${value}p · sin verificar`, verified: false, estimated_bytes: null })),
      ],
      m4a: [
        { value: null, label: 'AAC automático', estimated_bytes: null },
        ...[128, 192, 256].map(value => ({ value, label: `Hasta ${value} kbps`, estimated_bytes: null })),
      ],
    },
  } }));
  await page.goto('/');
  await page.getByLabel('Enlace del video').fill('https://youtu.be/fixture0001');
  await expect(page.getByRole('region', { name: 'Información del video' })).toContainText('Duración No disponible');
  await page.getByRole('radio', { name: 'MP4' }).check();
  const resolution = page.getByLabel('Resolución');
  await expect(resolution.locator('option')).toHaveText([
    'Mejor calidad disponible', 'Hasta 360p · sin verificar', 'Hasta 480p · sin verificar',
  ]);
  await resolution.selectOption('480');
  await expect(page.getByText('La salida puede ser menor.', { exact: false })).toBeVisible();
  await page.getByRole('radio', { name: 'M4A' }).check();
  const audio = page.getByLabel('Calidad de audio');
  await expect(audio.locator('option')).toHaveText(['AAC automático', 'Hasta 128 kbps', 'Hasta 192 kbps', 'Hasta 256 kbps']);
  await audio.selectOption('256');
  await expect(page.locator('.estimated-size')).toContainText('No disponible');
});
