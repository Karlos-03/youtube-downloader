import assert from 'node:assert/strict';
import test from 'node:test';
import { build } from 'vite';

const variable = 'VITE_API_BASE_URL';
const localAddress = /https?:\/\/(?:[^/\s"'<>]*\.)?localhost\b|https?:\/\/127\.|https?:\/\/0\.0\.0\.0\b|https?:\/\/\[::1?\]/i;

test('la compilación incorpora la API HTTPS o la ruta del mismo origen', async () => {
  const previous = process.env[variable];
  try {
    for (const [configured, expected] of [
      ['', '"/api"'],
      ['https://api.example.com/api/', 'https://api.example.com/api'],
    ]) {
      process.env[variable] = configured;
      const result = await build({ logLevel: 'silent', build: { write: false } });
      const bundle = result.output.map(file => file.type === 'chunk' ? file.code : String(file.source)).join('\n');
      assert.ok(bundle.includes(expected));
      assert.doesNotMatch(bundle, localAddress);
      assert.doesNotMatch(bundle, /karlos-api\.onrender\.com|youtube-downloader-ui/);
    }
    for (const host of ['localhost', 'test.localhost.', '127.0.0.2', '0.0.0.0', '[::1]', '[::ffff:127.0.0.1]']) {
      process.env[variable] = `https://${host}/api`;
      await assert.rejects(build({ logLevel: 'silent', build: { write: false } }), /VITE_API_BASE_URL/);
    }
  } finally {
    if (previous === undefined) delete process.env[variable];
    else process.env[variable] = previous;
  }
});
