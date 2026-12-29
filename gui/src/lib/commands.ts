import { useEffect, useRef, useSyncExternalStore } from 'react'

export interface Command {
  id: string
  label: string
  // Shown at the right and searched too.
  hint?: string
  keys?: string
  run: () => void
}
export interface Group { title: string; commands: Command[]; order: number }

const groups = new Map<string, Group>()
let shown: Group[] = []
const listeners = new Set<() => void>()
const changed = () => {
  shown = [...groups.values()].sort((a, b) => a.order - b.order)
  for (const l of listeners) l()
}

// A view adds its commands while it is on the page. `mark` changes when the list does.
export function useCommands(title: string, commands: () => Command[], mark: string, order = 50) {
  const now = useRef(commands)
  now.current = commands
  useEffect(() => {
    const own = { title, order, commands: now.current().map((c, i) => ({ ...c, run: () => (now.current().find((x) => x.id === c.id) ?? now.current()[i])?.run() })) }
    groups.set(title, own)
    changed()
    return () => {
      if (groups.get(title) !== own) return
      groups.delete(title)
      changed()
    }
  }, [title, mark, order])
}
export const useGroups = () => useSyncExternalStore((l) => { listeners.add(l); return () => listeners.delete(l) }, () => shown)

// Higher is better, null is no match. Every typed word must be found.
export function score(c: Pick<Command, 'label' | 'hint'>, query: string): number | null {
  const label = c.label.toLowerCase()
  const hint = (c.hint ?? '').toLowerCase()
  let sum = 0
  for (const word of query.toLowerCase().split(/\s+/).filter(Boolean)) {
    const at = label.indexOf(word)
    if (label === word) sum += 20
    else if (at === 0) sum += 10
    else if (at > 0) sum += /[\s/_.-]/.test(label[at - 1]!) ? 7 : 3
    else if (hint.includes(word)) sum += 2
    else return null
  }
  return sum - label.length / 1000
}

export interface Hit { title: string; command: Command }
const EACH = 6

// Without a query every group shows a few; with one the best hits come first, whatever their group.
export function find(all: readonly Group[], query: string, max = 40): Hit[] {
  if (!query.trim()) return all.filter((g) => g.order < 90).flatMap((g) => g.commands.slice(0, EACH).map((command) => ({ title: g.title, command })))
  return all
    .flatMap((g) => g.commands.map((command) => ({ title: g.title, command, s: score(command, query) })))
    .filter((h): h is typeof h & { s: number } => h.s !== null)
    .sort((a, b) => b.s - a.s).slice(0, max)
}
