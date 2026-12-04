import { expect, test } from '@playwright/test';

test('muestra las métricas disponibles y habilita otra descarga al cancelar', async ({ page }) => {
  let cancelled = false;
  let deliveryRequests = 0;
  await page.route('**/api/download/*', route => {
    deliveryRequests++;
    return route.abort();
  });
  await page.route('**/api/preview?*', route => route.fulfill({ json: { title: 'Video de prueba' } }));
  await page.route('**/api/start-download', route => route.fulfill({ status: 202, json: { task_id: 'fixture' } }));
  await page.route('**/api/status/fixture', route => route.fulfill({ json: cancelled
    ? { status: 'cancelado', progress: 42 }
    : { status: 'descargando', progress: 42, transfer: {
      downloaded_bytes: 400_000, total_bytes: 1_000_000, speed_bps: 200_000, eta_seconds: 3,
    } },
  }));
  await page.route('**/api/cancel/fixture', route => {
    expect(route.request().method()).toBe('POST');
    cancelled = true;
    return route.fulfill({ status: 202, json: { status: 'cancelando' } });
  });

  await page.goto('/');
  await page.getByLabel('Enlace del video').fill('https://youtu.be/fixture0001');
  await page.getByRole('checkbox', { name: /Confirmo que tengo permiso/ }).check();
  const start = page.getByRole('button', { name: 'Descargar Ahora' });
  await start.click();
  await expect(page.getByText('40%')).toBeVisible();
  await expect(page.getByText('200 KB/s')).toBeVisible();
  await expect(page.getByText(/400 KB.*1 MB/)).toBeVisible();
  await expect(page.getByText('Tiempo restante de la pista')).toBeVisible();
  await expect(page.getByText('≈ 3 s', { exact: true })).toBeVisible();

  await page.getByRole('button', { name: 'Cancelar', exact: true }).click();
  await expect(page.getByText('Procesamiento cancelado')).toBeVisible();
  await expect(page.getByText('200 KB/s')).toHaveCount(0);
  await expect(start).toBeEnabled();
  expect(deliveryRequests).toBe(0);
});
