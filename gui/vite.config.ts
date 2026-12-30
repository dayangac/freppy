import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

export default defineConfig(({ mode }) => ({
  // `build:demo` lies in a folder of a web server that has only files.
  ...(mode === 'demo' && { base: './', resolve: { alias: { 'demo/jsx-runtime': '/src/demo/jsx-runtime.ts' } } }),
  plugins: [react(mode === 'demo' ? { jsxImportSource: 'demo' } : {})],
  // The API checks Origin: start it with `freppy gui <workspace> --dev-origin http://localhost:5173`.
  server: { proxy: { '/api': 'http://127.0.0.1:8000' } },
  test: { include: ['tests/**/*.test.{ts,mjs}'] },
}))
