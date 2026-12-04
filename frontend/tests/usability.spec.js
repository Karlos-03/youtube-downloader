import { expect, test } from '@playwright/test';

const fixtureUrl = 'https://youtu.be/fixture0001';

test('dispone los controles en escritorio, tableta y móvil sin iniciar al introducir el enlace', async ({ page }, testInfo) => {
  let starts = 0;
  await page.route('**/api/preview?*', route => route.fulfill({
    json: { title: 'Vista previa de prueba', channel: 'Canal de prueba', duration_seconds: 95 },
  }));
  await page.route('**/api/start-download', route => {
    starts++;
    return route.abort();
  });
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/');
  const input = page.getByLabel('Enlace del video');
  const preview = page.getByRole('region', { name: 'Información del video' });
  const formats = page.getByRole('group', { name: 'Formato' });
  const mp3 = formats.getByRole('radio', { name: 'MP3' });
  const m4a = formats.getByRole('radio', { name: 'M4A' });

  await expect(page.getByRole('button', { name: 'Pegar', exact: true })).toHaveCount(0);
  await expect(mp3).toBeChecked();
  await input.focus();
  await page.keyboard.insertText(fixtureUrl);
  await expect(preview).toContainText('Vista previa de prueba');
  await expect(preview).toContainText('Duración 1:35');
  await mp3.focus();
  await page.keyboard.press('ArrowRight');
  await expect(m4a).toBeChecked();
  await expect(page.getByLabel('Calidad de audio')).toHaveValue('');

  for (const width of [1440, 768, 375]) {
    await page.setViewportSize({ width, height: 900 });
    const linkBox = await input.boundingBox();
    const previewBox = await preview.boundingBox();
    const formatBox = await formats.boundingBox();
    if (width === 1440) {
      expect(previewBox.x).toBeGreaterThan(linkBox.x + linkBox.width);
    } else {
      expect(previewBox.y).toBeGreaterThan(linkBox.y + linkBox.height);
      expect(formatBox.y).toBeGreaterThan(previewBox.y + previewBox.height);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
    await page.screenshot({ path: testInfo.outputPath(`interfaz-${width}.png`), fullPage: true });
  }
  await expect(page.getByRole('button', { name: 'Descargar ahora' })).toBeEnabled();
  expect(starts).toBe(0);
});

test('la entrega automática y el enlace manual se coordinan y permiten reintentar', async ({ page }) => {
  const filename = 'Muestra sintética.mp3';
  const methods = [];
  let rejectAutomatic;
  const automatic = new Promise(resolve => { rejectAutomatic = resolve; });
  await page.route('**/api/download/*', async route => {
    if (route.request().method() !== 'HEAD') return route.continue();
    methods.push('HEAD');
    if (methods.length === 1) {
      await automatic;
      return route.fulfill({ status: 503 });
    }
    return route.continue();
  });
  await page.goto('/');
  await page.getByLabel('Enlace del video').fill(fixtureUrl);
  await page.getByRole('checkbox', { name: /Confirmo que tengo permiso/ }).check();
  await page.getByRole('button', { name: 'Descargar Ahora' }).click();
  await expect.poll(() => methods).toEqual(['HEAD']);
  const link = page.getByRole('link', { name: `Bajar: ${filename}` });
  await link.click();
  rejectAutomatic();
  await expect(page.getByRole('alert')).toContainText('servidor no está disponible');
  expect(methods).toEqual(['HEAD']);

  const [download] = await Promise.all([page.waitForEvent('download'), link.click()]);
  expect(download.suggestedFilename()).toBe(filename);
  expect(methods).toEqual(['HEAD', 'HEAD']);
});

test('un archivo que caduca tras la comprobación tampoco se descarga', async ({ page }) => {
  const downloads = [];
  page.on('download', download => downloads.push(download));
  await page.route('**/api/preview?*', route => route.fulfill({ json: { title: 'Prueba' } }));
  await page.route('**/api/start-download', route => route.fulfill({ status: 202, json: { task_id: 'expired' } }));
  await page.route('**/api/status/expired', route => route.fulfill({
    json: { status: 'completado', progress: 100, filename: 'Prueba.mp3' },
  }));
  await page.route('**/api/download/expired', route => route.request().method() === 'HEAD'
    ? route.fulfill({ status: 200 })
    : route.continue());
  await page.goto('/');
  await page.getByLabel('Enlace del video').fill(fixtureUrl);
  await page.getByRole('checkbox', { name: /Confirmo que tengo permiso/ }).check();
  await page.getByRole('button', { name: 'Descargar Ahora' }).click();
  await expect(page.frameLocator('iframe[name="file-delivery"]').locator('body')).toContainText('ha caducado');
  expect(downloads).toHaveLength(0);
});
