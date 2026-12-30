import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { app, BrowserWindow, clipboard, dialog, Menu, screen, session, shell } from 'electron'
import { serverEnv } from './environment.js'
import { working } from './jobs.js'
import { guestRule, isApp, openRule, originOf, pageRule, permissionRule } from './links.js'
import { contextMenu, menuOf } from './menu.js'
import { filesOf } from './places.js'
import { Server } from './server.js'
import { folderProblem, isFolder, placeOf, Settings, usualFolder } from './settings.js'

const BLACK = '#0a0a0a'
const files = filesOf(app)
// No preload script and no channel to the system: the page can do what it can in a browser.
const SAFE = {
  contextIsolation: true, sandbox: true, nodeIntegration: false, webviewTag: false,
  // Only this shows PDF files, such as datasheets.
  plugins: true,
}
const guests = new Map()
let settings, server, window, leaving = false, asking = false

const origin = () => server?.origin ?? null
const outside = (url) => { if (originOf(url)) void shell.openExternal(url) }

function ask(options) {
  const all = { message: '', noLink: true, ...options }
  return window && !window.isDestroyed() ? dialog.showMessageBox(window, all) : dialog.showMessageBox(all)
}

async function pickFolder(start) {
  for (;;) {
    const { filePaths: [folder] } = await dialog.showOpenDialog({
      title: 'Folder for your designs', message: 'Choose or create the folder for your designs.',
      buttonLabel: 'Use This Folder', defaultPath: start, properties: ['openDirectory', 'createDirectory'],
    })
    if (!folder) return null
    const problem = folderProblem(folder)
    if (!problem) return folder
    await ask({ type: 'warning', message: 'This folder does not fit', detail: problem })
  }
}

async function firstFolder() {
  const last = settings.now.folder
  if (last && !folderProblem(last)) return last
  const usual = usualFolder()
  const { response } = await ask({
    type: 'question',
    message: last ? 'The folder with your designs is missing' : 'Where should freppy keep your designs?',
    detail: last
      ? `${last}\n\nIf it is on another disk, connect that and start freppy again.`
      : `freppy suggests ${isFolder(usual) ? 'the' : 'a new'} folder\n${usual}\n\nYou can open another one at any time in the menu File.`,
    buttons: last ? ['Choose Another Folder…', 'Quit'] : ['Use This Folder', 'Choose Another Folder…', 'Quit'],
    defaultId: 0, cancelId: last ? 1 : 2,
  })
  if (!last && response === 0) {
    mkdirSync(usual, { recursive: true })
    return usual
  }
  return response === (last ? 0 : 1) ? pickFolder(app.getPath('home')) : null
}

/** Whether the server may be stopped now. */
async function mayStop(button) {
  if (!origin()) return true
  const lines = await working(origin(), server.jobs())
  if (!lines.length) return true
  const { response } = await ask({
    type: 'warning', message: lines[0],
    detail: [...lines.slice(1), 'It stops if you go on. A build or check keeps its finished steps, and you can resume it later. Other work starts from the beginning.'].join('\n'),
    buttons: ['Keep Working', button], defaultId: 0, cancelId: 0,
  })
  return response === 1
}

async function leave() {
  if (leaving || asking) return
  asking = true
  try {
    if (!await mayStop('Stop and Close')) return
  } finally {
    asking = false
  }
  leaving = true
  for (const w of BrowserWindow.getAllWindows()) w.hide()
  session.defaultSession.flushStorageData()
  await server?.stop()
  app.exit(0)
}

async function serve(folder) {
  const port = await server.start(folder, settings.now.port)
  settings.save({ folder, port })
  if (window.isDestroyed()) return
  window.setRepresentedFilename?.(folder)
  await window.loadURL(`${origin()}/`)
}

/** Starts the server, and offers to try again as long as that fails. */
async function run(folder) {
  for (;;) {
    try {
      return await serve(folder)
    } catch (error) {
      if (leaving) return
      const { response } = await ask({
        type: 'error', message: 'freppy did not start', detail: [error.message, server.said].filter(Boolean).join('\n\n').slice(-2000),
        buttons: ['Try Again', 'Quit'], defaultId: 0, cancelId: 1,
      })
      if (response === 1) return leave()
    }
  }
}

async function lost(said) {
  if (leaving) return
  const { response } = await ask({
    type: 'error', message: 'freppy has stopped by itself',
    detail: ['Your designs are safe. A build or check that was running can be resumed.', said].filter(Boolean).join('\n\n').slice(-2000),
    buttons: ['Start Again', 'Quit'], defaultId: 0, cancelId: 1,
  })
  if (response === 1) return leave()
  await run(settings.now.folder)
}

async function another() {
  if (asking || leaving || !origin()) return
  asking = true
  let folder
  try {
    folder = await pickFolder(settings.now.folder)
    if (!folder || folder === settings.now.folder || !await mayStop('Stop and Open')) return
  } finally {
    asking = false
  }
  for (const w of BrowserWindow.getAllWindows()) if (w !== window) w.destroy()
  await server.stop()
  await run(folder)
}

function watchGuest(contents) {
  const state = { home: null, loaded: false }
  guests.set(contents.id, state)
  contents.once('destroyed', () => guests.delete(contents.id))
  contents.on('did-navigate', (_, url) => {
    if (originOf(url)) Object.assign(state, { home: originOf(url), loaded: true })
  })
  const check = (event) => {
    if (!event.isMainFrame) return
    // Until a site has loaded, its address may still send the window on to another one.
    const rule = guestRule(event.url, { app: origin(), home: state.loaded ? state.home : null })
    if (rule === 'stay') return
    event.preventDefault()
    if (rule === 'browser') outside(event.url)
  }
  contents.on('will-frame-navigate', check)
  contents.on('will-redirect', check)
}

function watchPage(contents) {
  const check = (event) => {
    const rule = pageRule(event.url, origin())
    if (rule === 'stay') return
    event.preventDefault()
    if (rule === 'browser' && event.isMainFrame) outside(event.url)
  }
  contents.on('will-frame-navigate', check)
  contents.on('will-redirect', check)
}

function watch(contents, guest) {
  guest ? watchGuest(contents) : watchPage(contents)
  contents.on('will-attach-webview', (event) => event.preventDefault())
  contents.on('context-menu', (_, at) => {
    const entries = contextMenu(at, contents, (text) => void clipboard.writeText(text))
    if (entries.length) Menu.buildFromTemplate(entries).popup()
  })
  contents.setWindowOpenHandler(({ url }) => {
    const rule = openRule(url, { app: origin(), guest, home: guests.get(contents.id)?.home ?? null })
    if (rule === 'browser') outside(url)
    if (rule === 'browser' || rule === 'deny') return { action: 'deny' }
    return {
      action: 'allow',
      overrideBrowserWindowOptions: { width: 1200, height: 860, backgroundColor: guest ? '#ffffff' : BLACK, webPreferences: SAFE },
    }
  })
  contents.on('did-create-window', (child, { url }) => {
    watch(child.webContents, guest || !isApp(url, origin()))
  })
}

function limitSession(all) {
  all.setPermissionCheckHandler((_, permission, from) => permissionRule(permission, originOf(from), origin()) === 'yes')
  const answers = new Map()
  all.setPermissionRequestHandler((contents, permission, done, { requestingUrl }) => {
    const from = originOf(requestingUrl)
    const rule = from ? permissionRule(permission, from, origin()) : 'no'
    if (rule !== 'ask') return done(rule === 'yes')
    if (!answers.has(from)) {
      const options = {
        type: 'question', message: `${new URL(from).host} wants to reach programs on your computer or in your network`,
        detail: 'mods needs this to send a job to a machine.', buttons: ['Do Not Allow', 'Allow'], defaultId: 0, cancelId: 0, noLink: true,
      }
      const parent = BrowserWindow.fromWebContents(contents)
      answers.set(from, (parent ? dialog.showMessageBox(parent, options) : dialog.showMessageBox(options)).then((r) => r.response === 1))
    }
    void answers.get(from).then(done)
  })
  all.setDevicePermissionHandler(() => false)
  // Elsewhere the spelling checker would load its dictionaries from the net.
  all.setSpellCheckerEnabled(process.platform === 'darwin')
  all.on('will-download', (_, item) => {
    item.setSaveDialogOptions({ defaultPath: join(app.getPath('downloads'), item.getFilename()) })
  })
}

function open() {
  const { bounds, maximized } = settings.now
  window = new BrowserWindow({
    ...placeOf(bounds, screen.getAllDisplays().map((d) => d.workArea)),
    minWidth: 360, minHeight: 400, title: 'freppy', backgroundColor: BLACK,
    ...(process.platform === 'linux' ? { icon: files.icon } : {}),
    webPreferences: SAFE,
  })
  if (maximized) window.maximize()
  watch(window.webContents, false)
  window.webContents.on('render-process-gone', () => { if (!leaving) window.webContents.reload() })
  let timer
  const keep = () => {
    clearTimeout(timer)
    timer = setTimeout(() => {
      if (!window.isDestroyed() && !window.isFullScreen()) settings.save({ bounds: window.getNormalBounds(), maximized: window.isMaximized() })
    }, 400)
  }
  for (const change of ['resize', 'move', 'maximize', 'unmaximize']) window.on(change, keep)
  window.on('close', (event) => {
    if (leaving) return
    event.preventDefault()
    void leave()
  })
}

function show() {
  if (!window) return
  if (window.isMinimized()) window.restore()
  window.show()
  window.focus()
}

async function begin() {
  const env = serverEnv()
  await app.whenReady()
  settings = new Settings(join(app.getPath('userData'), 'settings.json'))
  limitSession(session.defaultSession)
  app.setAboutPanelOptions({ applicationName: 'freppy', applicationVersion: app.getVersion(), version: '', copyright: 'MIT licence, copyright 2026 Emre Dayangac' })
  const front = () => BrowserWindow.getFocusedWindow() ?? window
  Menu.setApplicationMenu(Menu.buildFromTemplate(menuOf({
    open: () => void another(),
    show: () => settings.now.folder && void shell.openPath(settings.now.folder),
    browse: () => origin() && outside(`${origin()}/`),
    print: () => front()?.webContents.print(),
    reload: () => front()?.webContents.reload(),
    licences: () => void shell.openPath(files.licences),
    chromium: () => void shell.openPath(files.chromium),
  }, { dev: !app.isPackaged })))
  const folder = await firstFolder()
  if (!folder) return app.exit(0)
  settings.save({ folder })
  open()
  server = new Server({ python: files.python, script: files.script, env: await env, onLost: (said) => void lost(said) })
  await run(folder)
}

app.enableSandbox()
if (app.requestSingleInstanceLock()) {
  app.on('second-instance', show)
  app.on('activate', show)
  app.on('before-quit', (event) => {
    if (leaving || !window) return
    event.preventDefault()
    void leave()
  })
  begin().catch((error) => {
    dialog.showErrorBox('freppy did not start', error.message)
    app.exit(1)
  })
} else app.exit(0)
