import { expect, test } from '@playwright/test';
import { stat } from 'node:fs/promises';

const fixtureUrl = 'https://youtu.be/fixture0001';

for (const format of ['mp3', 'm4a', 'mp4']) {
  test(`descarga ${format} a través de la interfaz móvil`, async ({ page }) => {
    await page.goto('/');
    await expect(page.getByRole('heading', { name: 'YouTube Downloader' })).toBeVisible();
    await page.getByLabel('Enlace del video').fill(fixtureUrl);
    await page.getByLabel('Formato', { exact: true }).selectOption(format);
    await page.getByRole('button', { name: 'Descargar Ahora' }).click();
    await expect(page.getByRole('button', { name: 'Procesando...' })).toBeDisabled();
    await expect(page.getByText('Descargando...', { exact: true })).toBeVisible();
    await expect(page.getByRole('progressbar')).toHaveAttribute('aria-valuenow', /^[1-9]\d?$/);
    await expect(page.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '100', { timeout: 60_000 });
    const [download] = await Promise.all([
      page.waitForEvent('download'),
      page.getByRole('link', { name: `Bajar: Muestra sintética.${format}` }).click(),
    ]);
    expect(download.suggestedFilename()).toBe(`Muestra sintética.${format}`);
    expect((await stat(await download.path())).size).toBeGreaterThan(0);
  });
}

test('evita envíos duplicados, detiene el seguimiento y limpia el formulario', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  await page.goto('/');
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
  expect(overflow).toBe(false);
  let posts = 0;
  let polls = 0;
  page.on('request', request => {
    if (request.url().includes('/api/start-download')) posts++;
    if (request.url().includes('/api/status/')) polls++;
  });
  const input = page.getByLabel('Enlace del video');
  await input.fill(fixtureUrl);
  await page.getByRole('button', { name: 'Descargar Ahora' }).evaluate(button => {
    button.click();
    button.click();
  });
  await expect.poll(() => polls).toBeGreaterThan(0);
  await page.getByRole('button', { name: 'Limpiar' }).click();
  const stoppedAt = polls;
  await expect(input).toHaveValue('');
  await expect(page.getByRole('progressbar')).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Descargar Ahora' })).toBeEnabled();
  // The former implementation scheduled a new poll after 1.5 seconds.
  await new Promise(resolve => setTimeout(resolve, 1700));
  expect(polls).toBe(stoppedAt);
  expect(posts).toBe(1);
});

test('explica los errores de validación, de conexión y de acceso', async ({ page }) => {
  await page.goto('/');
  const input = page.getByLabel('Enlace del video');
  const submit = page.getByRole('button', { name: 'Descargar Ahora' });
  await input.fill('https://example.org/video');
  await submit.click();
  await expect(page.getByRole('alert')).toContainText('enlace válido');

  const startRoute = '**/api/start-download';
  await page.route(startRoute, route => route.abort('failed'));
  await input.fill(fixtureUrl);
  await submit.click();
  await expect(page.getByRole('alert')).toContainText('No se pudo conectar');
  await page.unroute(startRoute);

  await input.fill('https://youtu.be/fixture0003');
  await submit.click();
  await expect(page.getByRole('alert')).toContainText('YouTube restringió el acceso');
});

test('termina el seguimiento si falla el servidor de estado', async ({ page }) => {
  await page.route('**/api/status/*', route => route.fulfill({ status: 500, body: '<h1>Server error</h1>' }));
  await page.goto('/');
  await page.getByLabel('Enlace del video').fill(fixtureUrl);
  const submit = page.getByRole('button', { name: 'Descargar Ahora' });
  await submit.click();
  await expect(page.getByRole('alert')).toContainText('respuesta inesperada');
  await expect(submit).toBeEnabled();
});

test('muestra un aviso cuando el archivo final ha caducado', async ({ page }) => {
  await page.route('**/api/status/*', route => route.fulfill({
    json: { status: 'completado', progress: 100, filename: 'Muestra sintética.mp3' },
  }));
  await page.route('**/api/download/*', route => route.fulfill({ status: 404 }));
  await page.goto('/');
  await page.getByLabel('Enlace del video').fill(fixtureUrl);
  await page.getByRole('button', { name: 'Descargar Ahora' }).click();
  await page.getByRole('link', { name: 'Bajar: Muestra sintética.mp3' }).click();
  await expect(page.getByRole('alert')).toContainText('Puede haber caducado');
});
