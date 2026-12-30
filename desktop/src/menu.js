const MAC = process.platform === 'darwin'
const FILES = MAC ? 'Finder' : process.platform === 'win32' ? 'Explorer' : 'the File Manager'

/** `on` holds what the entries do: open, show, browse, print, reload, licences, chromium. */
export function menuOf(on, { dev = false } = {}) {
  const quit = { role: 'quit', label: MAC ? 'Quit freppy' : 'Quit' }
  return [
    ...(MAC ? [{
      label: 'freppy',
      submenu: [
        { role: 'about', label: 'About freppy' }, { type: 'separator' },
        { role: 'services' }, { type: 'separator' },
        { role: 'hide', label: 'Hide freppy' }, { role: 'hideOthers' }, { role: 'unhide' }, { type: 'separator' },
        quit,
      ],
    }] : []),
    {
      label: 'File',
      submenu: [
        { label: 'Open Another Folder…', accelerator: 'CmdOrCtrl+O', click: on.open },
        { label: `Show Folder in ${FILES}`, click: on.show },
        { label: 'Open in Browser', click: on.browse },
        { type: 'separator' },
        { label: 'Print…', accelerator: 'CmdOrCtrl+P', click: on.print },
        { type: 'separator' },
        { role: 'close' },
        ...(MAC ? [] : [quit]),
      ],
    },
    { role: 'editMenu' },
    {
      label: 'View',
      submenu: [
        { label: 'Reload', accelerator: 'CmdOrCtrl+R', click: on.reload },
        { type: 'separator' },
        { role: 'resetZoom' }, { role: 'zoomIn' }, { role: 'zoomOut' },
        // The plus of most keyboards needs no Shift in a browser either.
        { role: 'zoomIn', accelerator: 'CmdOrCtrl+=', visible: false, acceleratorWorksWhenHidden: true },
        { type: 'separator' },
        { role: 'togglefullscreen' },
        ...(dev ? [{ role: 'toggleDevTools' }] : []),
      ],
    },
    { role: 'windowMenu' },
    {
      role: 'help',
      submenu: [
        { label: 'Licences', click: on.licences },
        { label: 'Licences of Chromium', click: on.chromium },
      ],
    },
  ]
}

/** What a right click offers, as in a browser. */
export function contextMenu(at, contents, copy) {
  const entries = []
  if (at.isEditable) {
    for (const word of at.dictionarySuggestions) entries.push({ label: word, click: () => contents.replaceMisspelling(word) })
    if (entries.length) entries.push({ type: 'separator' })
    entries.push({ role: 'cut' }, { role: 'copy' }, { role: 'paste' }, { type: 'separator' }, { role: 'selectAll' })
  } else {
    if (/^https?:/.test(at.linkURL)) entries.push({ label: 'Copy Link', click: () => copy(at.linkURL) })
    if (at.selectionText.trim()) entries.push({ role: 'copy' })
  }
  return entries
}
