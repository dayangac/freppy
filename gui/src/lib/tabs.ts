import type { Tab } from '../api/chat-types'

// The first five stay in the row as long as there is room.
const RANK: readonly string[] = ['board', 'frep', 'circuit', 'findings', 'layouts', 'x-edit', 'x-schematic', 'x-make', 'x-order', 'x-bringup', 'x-mate', 'x-swap', 'x-finish', 'x-diff', 'x-watch', 'x-convert', 'report', 'steps']
const MAIN = 5
const ALL_IN_ROW = 7

const rank = (t: Tab) => {
  const i = RANK.indexOf(t)
  // An unknown feature goes before the report.
  return i < 0 ? RANK.indexOf('report') - 0.5 : i
}
export const sortTabs = (tabs: readonly Tab[]): Tab[] => [...tabs].sort((a, b) => rank(a) - rank(b))

export interface Row { row: Tab[]; more: Tab[] }

// `recent` is the tab last taken from the menu; the open tab always has a place in the row.
export function fitTabs(tabs: readonly Tab[], widths: Readonly<Record<string, number>>, room: number, more: number, open: Tab, recent: Tab | null): Row {
  const width = (l: readonly Tab[]) => l.reduce((s, t) => s + (widths[t] ?? 80), 0)
  if (tabs.length <= ALL_IN_ROW && width(tabs) <= room) return { row: [...tabs], more: [] }
  const main = tabs.filter((t) => rank(t) < MAIN)
  for (let n = main.length; n >= 0; n--) {
    const kept = main.slice(0, n)
    const extra = !kept.includes(open) ? open : recent && tabs.includes(recent) && !kept.includes(recent) ? recent : null
    const row = extra ? [...kept, extra] : kept
    if (width(row) + more <= room || n === 0) return { row, more: tabs.filter((t) => !row.includes(t)) }
  }
  return { row: [], more: [...tabs] }
}
