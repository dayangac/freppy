import { execFileSync } from 'node:child_process'
import { copyFileSync, cpSync, existsSync, mkdirSync, readdirSync, readFileSync, realpathSync, rmSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { pythonIn } from '../src/places.js'
import { licences } from './licences.mjs'

const VERSION = '3.13'
const WINDOWS = process.platform === 'win32'
const here = fileURLToPath(new URL('..', import.meta.url))
const root = dirname(here.replace(/[\\/]$/, ''))
const dist = join(here, 'dist')
const target = join(dist, 'python')

const run = (exe, args, more = {}) => execFileSync(exe, args, { cwd: root, encoding: 'utf8', stdio: ['ignore', 'pipe', 'inherit'], ...more })
const remove = (...path) => rmSync(join(target, ...path), { recursive: true, force: true })

rmSync(target, { recursive: true, force: true })
rmSync(join(dist, 'wheel'), { recursive: true, force: true })
mkdirSync(dist, { recursive: true })

console.log('Building the freppy wheel with its page')
run('uv', ['build', '--wheel', '--quiet', '--out-dir', join(dist, 'wheel')])
const wheel = readdirSync(join(dist, 'wheel')).find((n) => n.endsWith('.whl'))

console.log(`Copying Python ${VERSION}`)
const find = () => run('uv', ['python', 'find', '--managed-python', '--no-project', VERSION], { stdio: ['ignore', 'pipe', 'ignore'] }).trim()
let found
try {
  found = find()
} catch {
  run('uv', ['python', 'install', VERSION])
  found = find()
}
found = realpathSync(found)
const prefix = WINDOWS ? dirname(found) : dirname(dirname(found))
cpSync(prefix, target, { recursive: true, verbatimSymlinks: true })
const python = pythonIn(target)
const lib = WINDOWS ? 'Lib' : `lib/python${VERSION}`
const site = join(target, lib, 'site-packages')

// Tools for developers and the window toolkit, which freppy never uses.
for (const name of ['include', 'share', 'Scripts', 'tcl', 'libs', 'lib/pkgconfig']) remove(name)
for (const name of ['test', 'idlelib', 'ensurepip', 'tkinter', 'turtledemo', 'turtle.py', 'pydoc_data', 'EXTERNALLY-MANAGED']) remove(lib, name)
if (!WINDOWS) {
  for (const name of readdirSync(join(target, 'lib'))) if (/^(tcl|tk|itcl|thread)\d/.test(name)) remove('lib', name)
  for (const name of readdirSync(join(target, lib))) if (name.startsWith('config-')) remove(lib, name)
}
for (const name of readdirSync(site)) rmSync(join(site, name), { recursive: true, force: true })

console.log('Installing freppy and what it needs')
const needs = join(dist, 'requirements.txt')
run('uv', ['export', '--quiet', '--frozen', '--no-dev', '--no-emit-project', '--output-file', needs])
const install = ['pip', 'install', '--quiet', '--python', python, '--break-system-packages', '--link-mode', 'copy', '--no-deps']
run('uv', [...install, '--require-hashes', '--only-binary', ':all:', '--requirement', needs])
run('uv', [...install, join(dist, 'wheel', wheel)])
// These hold paths of the computer that built the app.
for (const name of readdirSync(site).filter((n) => n.endsWith('.dist-info'))) {
  for (const file of ['direct_url.json', 'uv_cache.json', 'uv_build.json']) rmSync(join(site, name, file), { force: true })
}
for (const { name, parentPath } of readdirSync(site, { recursive: true, withFileTypes: true })) {
  if (name === 'tests') rmSync(join(parentPath, name), { recursive: true, force: true })
}
if (WINDOWS) remove('Scripts')
else for (const name of readdirSync(join(target, 'bin'))) if (!/^python(3(\.\d+)?)?$/.test(name)) remove('bin', name)

for (const name of WINDOWS ? [] : readdirSync(join(target, lib)).filter((n) => n.startsWith('_sysconfigdata'))) {
  const file = join(target, lib, name)
  writeFileSync(file, readFileSync(file, 'utf8').replaceAll(prefix, '/install'))
}
if (process.platform === 'darwin') {
  const dylib = join(target, 'lib', `libpython${VERSION}.dylib`)
  run('install_name_tool', ['-id', `@rpath/libpython${VERSION}.dylib`, dylib], { stdio: 'ignore' })
  run('codesign', ['--force', '--sign', '-', dylib], { stdio: 'ignore' })
}

// The app folder must never change, so the compiled files come with it and are not checked by date.
for (const folder of [join(target, lib), site]) {
  run(python, ['-I', '-m', 'compileall', '-q', '-f', '-j', '0', '--invalidation-mode', 'unchecked-hash', '-s', folder, '-p', 'python', folder])
}

const electron = join(here, 'node_modules/electron/dist')
writeFileSync(join(dist, 'licences.txt'), licences({ root, python: target, site, electron, own: join(here, 'licences') }))
copyFileSync(join(electron, 'LICENSES.chromium.html'), join(dist, 'licences-chromium.html'))

console.log(run(python, ['-I', '-B', '-c', 'import sys, freppy, freppy.cli; print("Python", sys.version.split()[0], "with freppy", freppy.__version__)']).trim())
if (!existsSync(join(site, 'freppy/page/index.html'))) throw new Error('the wheel has no page')
