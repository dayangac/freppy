import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

export const pythonIn = (runtime, system = process.platform) =>
  (system === 'win32' ? join(runtime, 'python.exe') : join(runtime, 'bin', 'python3'))

/** Where the parts of the app lie: in a finished app, or in a checkout after `npm run start`. */
export function filesOf(app) {
  const dist = fileURLToPath(new URL('../dist', import.meta.url))
  const at = app.isPackaged ? process.resourcesPath : dist
  return {
    python: pythonIn(join(at, 'python')),
    script: app.isPackaged ? join(at, 'serve.py') : fileURLToPath(new URL('../serve.py', import.meta.url)),
    icon: join(at, 'icon.png'),
    licences: join(at, 'licences.txt'),
    chromium: join(at, 'licences-chromium.html'),
  }
}
