import { useSyncExternalStore } from 'react'

export interface Prefs { theme: 'dark' | 'light'; copper: 'mono' | 'kicad'; sidebar: boolean; panel: number; tab: string | null }
export const DEFAULT_PREFS: Prefs = { theme: 'dark', copper: 'mono', sidebar: true, panel: 0.5, tab: null }
const KEY = 'freppy-view'

export function readPrefs(raw: string | null): Prefs {
  let p: Partial<Prefs> = {}
  try {
    p = (JSON.parse(raw ?? '{}') ?? {}) as Partial<Prefs>
  } catch { /* unreadable, so the defaults apply */ }
  return {
    theme: p.theme === 'light' ? 'light' : 'dark',
    copper: p.copper === 'kicad' ? 'kicad' : 'mono',
    sidebar: p.sidebar !== false,
    panel: typeof p.panel === 'number' && p.panel >= 0.25 && p.panel <= 0.8 ? p.panel : DEFAULT_PREFS.panel,
    tab: typeof p.tab === 'string' ? p.tab : null,
  }
}

const load = () => {
  try {
    return localStorage.getItem(KEY)
  } catch {
    return null
  }
}
let now: Prefs = typeof localStorage === 'undefined' ? DEFAULT_PREFS : readPrefs(load())
const listeners = new Set<() => void>()

export function setPrefs(patch: Partial<Prefs>) {
  now = { ...now, ...patch }
  try {
    localStorage.setItem(KEY, JSON.stringify(now))
  } catch { /* private browsing */ }
  applyLook()
  for (const l of listeners) l()
}
export function applyLook() {
  document.documentElement.dataset.theme = now.theme
  document.documentElement.dataset.copper = now.copper
}
export const usePrefs = () => useSyncExternalStore((l) => { listeners.add(l); return () => listeners.delete(l) }, () => now)
