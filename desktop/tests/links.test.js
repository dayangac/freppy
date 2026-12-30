import assert from 'node:assert/strict'
import { test } from 'node:test'
import { guestRule, openRule, originOf, pageRule, permissionRule } from '../src/links.js'

const app = 'http://127.0.0.1:21000'
const mods = 'https://modsproject.org'

test('only http and https have an origin', () => {
  assert.equal(originOf('https://a.test/x?y'), 'https://a.test')
  for (const bad of ['file:///etc/passwd', 'javascript:alert(1)', 'data:text/html,x', `blob:${app}/1`, 'x-apple:y', 'smb://a/b', '', 'no address']) {
    assert.equal(originOf(bad), null, bad)
  }
})

test('the page stays at its own address and nothing looks like it', () => {
  assert.equal(pageRule(`${app}/licences.txt`, app), 'stay')
  for (const other of ['http://127.0.0.1:21001/', 'http://localhost:21000/', 'https://127.0.0.1:21000/', 'http://127.0.0.1.evil.test:21000/', 'http://127.0.0.1:21000@evil.test/']) {
    assert.equal(pageRule(other, app), 'browser', other)
  }
  for (const bad of ['file:///x', 'data:text/html,x', 'vscode://x']) assert.equal(pageRule(bad, app), 'deny', bad)
  assert.equal(pageRule('about:blank', null), 'deny')
})

test('new windows: own pages and empty ones open, sites go to the browser', () => {
  const own = { app, guest: false, home: null }
  assert.equal(openRule(`${app}/api/x`, own), 'page')
  assert.equal(openRule('about:blank', own), 'guest')
  assert.equal(openRule('https://kicad.org/', own), 'browser')
  assert.equal(openRule('file:///Applications/Calculator.app', own), 'deny')
  assert.equal(openRule('https://kicad.org/', { ...own, app: null }), 'browser')
})

test('another site cannot open or reach the page of freppy', () => {
  const guest = { app, guest: true, home: mods }
  assert.equal(openRule(`${app}/`, guest), 'deny')
  assert.equal(guestRule(`${app}/`, { app, home: null }), 'deny')
  assert.equal(openRule('', guest), 'guest')
  assert.equal(openRule(`${mods}/view`, guest), 'guest')
  assert.equal(openRule('https://other.test/', guest), 'browser')
  assert.equal(guestRule(`${mods}/?program=a`, { app, home: null }), 'stay')
  assert.equal(guestRule('https://other.test/', { app, home: mods }), 'browser')
  assert.equal(guestRule('file:///etc/passwd', { app, home: null }), 'deny')
})

test('the page may write to the clipboard and nothing else', () => {
  assert.equal(permissionRule('clipboard-sanitized-write', app, app), 'yes')
  for (const no of ['clipboard-read', 'media', 'geolocation', 'notifications', 'openExternal', 'fileSystem', 'loopback-network']) {
    assert.equal(permissionRule(no, app, app), 'no', no)
  }
  assert.equal(permissionRule('clipboard-sanitized-write', mods, app), 'no')
  assert.equal(permissionRule('serial', mods, app), 'no')
  assert.equal(permissionRule('loopback-network', mods, app), 'ask')
})
