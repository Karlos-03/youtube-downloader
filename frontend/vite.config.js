import { defineConfig, loadEnv } from 'vite'
import { svelte } from '@sveltejs/vite-plugin-svelte'

const proxy = { '/api': 'http://127.0.0.1:5000' }

export function validateBuildApiBase(value) {
  const base = value?.trim().replace(/\/+$/, '') || '/api'
  if (/^\/(?:[\w-]+\/)*api$/.test(base)) return base

  const url = URL.parse(base)
  const host = url?.hostname.replace(/\.$/, '') || ''
  const isLocal = /(?:^|\.)localhost$|^127\.|^0\.0\.0\.0$|^\[(?:::1?|::ffff:(?:7f[0-9a-f]{2}|0):[^\]]*)\]$/i.test(host)
  if (!url || url.protocol !== 'https:' || isLocal || url.username || url.password
      || url.search || url.hash || !url.pathname.endsWith('/api')) {
    throw new Error('VITE_API_BASE_URL debe ser una ruta del mismo origen o una URL HTTPS de la API sin loopback y terminada en /api.')
  }
  return url.href
}

export default defineConfig(({ command, mode }) => {
  const config = {
    plugins: [svelte()],
    base: './',
    server: { proxy },
    preview: { proxy },
  }
  if (command === 'build' && mode !== 'development') {
    const env = loadEnv(mode, import.meta.dirname, 'VITE_')
    config.define = {
      'import.meta.env.VITE_API_BASE_URL': JSON.stringify(validateBuildApiBase(env.VITE_API_BASE_URL)),
    }
  }
  return config
})
