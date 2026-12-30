const parse = (text) => {
  try {
    return new URL(text)
  } catch {
    return null
  }
}

/** The origin of a http or https address, else null. */
export function originOf(text) {
  const url = parse(text)
  return url && /^https?:$/.test(url.protocol) ? url.origin : null
}

export const isApp = (url, app) => app !== null && originOf(url) === app

/** What happens when a page asks for a new window: 'page', 'guest', 'browser' or 'deny'. */
export function openRule(url, { app, guest, home }) {
  if (url === '' || url === 'about:blank') return 'guest'
  const origin = originOf(url)
  if (origin === null) return 'deny'
  if (guest) return origin === app ? 'deny' : origin === home ? 'guest' : 'browser'
  return origin === app ? 'page' : 'browser'
}

/** Where a window with the page of freppy may go: 'stay', 'browser' or 'deny'. */
export function pageRule(url, app) {
  const origin = originOf(url)
  if (origin === null) return 'deny'
  return origin === app ? 'stay' : 'browser'
}

/** The same for a window with another site. `home` is null until its first site has loaded. */
export function guestRule(url, { app, home }) {
  const origin = originOf(url)
  if (origin === null || origin === app) return 'deny'
  return home === null || origin === home ? 'stay' : 'browser'
}

const NETWORK = ['local-network', 'local-network-access', 'loopback-network']

/** Whether a site may use something of the computer: 'yes', 'ask' or 'no'. */
export function permissionRule(permission, origin, app) {
  if (origin === app) return permission === 'clipboard-sanitized-write' ? 'yes' : 'no'
  return NETWORK.includes(permission) ? 'ask' : 'no'
}
