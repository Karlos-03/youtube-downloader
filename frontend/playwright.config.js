import { defineConfig } from '@playwright/test';
import { fileURLToPath } from 'node:url';

const python = process.env.PYTHON_TEST_BIN || (
  process.platform === 'win32' ? '.venv\\Scripts\\python.exe' : '.venv/bin/python'
);
const frontendCommand = process.env.PLAYWRIGHT_PREVIEW === '1' ? 'preview' : 'dev';

export default defineConfig({
  testDir: './tests',
  fullyParallel: false,
  workers: 1,
  timeout: 90_000,
  expect: { timeout: 15_000 },
  use: {
    baseURL: 'http://127.0.0.1:5173',
    channel: process.env.PLAYWRIGHT_CHANNEL,
    viewport: { width: 375, height: 740 },
  },
  webServer: [
    {
      command: `"${python}" -m tests.fixture_server`,
      cwd: fileURLToPath(new URL('../backend/', import.meta.url)),
      url: 'http://127.0.0.1:5000/api/health',
      timeout: 120_000,
    },
    {
      command: `npm run ${frontendCommand} -- --host 127.0.0.1 --port 5173 --strictPort`,
      url: 'http://127.0.0.1:5173',
      env: { VITE_API_BASE_URL: '/api' },
      timeout: 120_000,
    },
  ],
});
