import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { app, BrowserWindow } from 'electron'

const SIZE = 1024
// Apple's grid leaves this margin around the shape of an icon.
const INNER = process.platform === 'darwin' ? 824 : SIZE
const mark = readFileSync(new URL('../icon.svg', import.meta.url)).toString('base64')
const page = `<style>*{margin:0}body{width:${SIZE}px;height:${SIZE}px;display:grid;place-items:center;background:transparent}</style>
<img width="${INNER}" height="${INNER}" src="data:image/svg+xml;base64,${mark}">`

app.commandLine.appendSwitch('force-device-scale-factor', '1')
app.dock?.hide()
// Electron is ready only after this file has run to its end, so nothing here may wait for it.
app.whenReady().then(async () => {
  const window = new BrowserWindow({
    width: SIZE, height: SIZE, show: false, frame: false, transparent: true, useContentSize: true, enableLargerThanScreen: true,
    webPreferences: { offscreen: true, sandbox: true },
  })
  await window.loadURL(`data:text/html;base64,${Buffer.from(page).toString('base64')}`)
  const picture = (await window.webContents.capturePage({ x: 0, y: 0, width: SIZE, height: SIZE })).resize({ width: SIZE, height: SIZE })
  mkdirSync(new URL('../dist/', import.meta.url), { recursive: true })
  writeFileSync(fileURLToPath(new URL('../dist/icon.png', import.meta.url)), picture.toPNG())
  app.exit(0)
})
