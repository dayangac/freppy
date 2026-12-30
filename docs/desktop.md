# Desktop app

The same page as in the browser, in a window of its own. The app brings Python and freppy with it, so it needs no Python, uv, git or Node.js. KiCad and the programs of the models stay separate, as described in the [README](../README.md#install).

Proven on a Mac with Apple silicon only. The scripts can also build for Windows and Linux, but nobody has tried that yet.

## Install and first start

Open the `.dmg` file from the [releases page](https://github.com/dayangac/freppy/releases/latest) and drag freppy to Applications.

**The app is not signed by Apple.** After a download, macOS therefore refuses to open it and shows a warning. For an app like this, [Apple describes](https://support.apple.com/en-us/102445) an "alert that the app developer cannot be verified": macOS cannot verify that the app is free of malware. The wording differs between versions of macOS.

Apple advises against overriding this unless you are certain that the app comes from a trustworthy source and was not tampered with. If you are, [Apple's steps](https://support.apple.com/guide/mac-help/open-a-mac-app-from-an-unknown-developer-mh40616/mac) are:

1. Try to open freppy once, and close the warning.
2. Choose Apple menu > System Settings, then Privacy & Security, and scroll down to Security.
3. Click Open Anyway. The button is there for about an hour after you tried to open the app.
4. Confirm, and enter your login password.

macOS remembers this, and later a double-click is enough. If you do not want to do it, use `freppy gui` in the browser, or build the app yourself.

freppy then asks where to keep your designs. It suggests the folder `freppy` in your home folder.

## Use

- **File > Open Another Folder** changes the folder. **Open in Browser** shows the same page there, as long as the app is open.
- Closing the window ends freppy. If a build, check or answer is still running, the app asks first. A build or check can be resumed later.
- Links open in your browser. Only "Open in mods" opens a window of the app, because the picture has to be handed over.
- **Help > Licences** shows the licences of all that is in the app.
- `claude`, `codex` and other programs are found where your terminal finds them. The app asks your shell for its settings at each start.

## Build it yourself

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) and [Node.js](https://nodejs.org) 22.12 or newer.

```
cd desktop
npm ci
npm run dist
```

The result is in `desktop/dist/app`. The scripts build for the system they run on.

| Command | Use |
|---|---|
| `npm run start` | the app from the checkout, without packing it |
| `npm run prepare:app` | Python, freppy and the page anew, needed for `start` after a change to freppy |
| `npm test` | tests of the logic |
| `npm run test:app` | drives the finished app; needs `npm run dist`, `npm --prefix ../gui ci` and Google Chrome, and opens windows |

Python comes from uv, in the newest 3.13 that uv has on your computer. Run `uv python upgrade 3.13` before you build an app for others, because the app never updates itself.

## Limits

- There are no automatic updates. To update, replace the app.
- Not yet tried: the first start of a downloaded copy, and the real mods site inside the app. The hand-over was tested with a stand-in.
- mods cannot use USB or serial ports in the app. Use the browser for a machine that is connected that way.
- Theme and similar settings of the page belong to its address. If another program takes the port of the app, they start anew.
- On Windows, a program of a model may go on running if the freppy server itself crashes.
