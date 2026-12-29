import { useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react'
import type { Tab } from '../api/chat-types'
import { setPrefs, usePrefs } from '../lib/prefs'
import { fitTabs, sortTabs } from '../lib/tabs'
import { Icon } from './icons'

interface Props { tabs: readonly Tab[]; open: Tab; labelOf: (t: Tab) => string; onOpen: (t: Tab) => void }

export function TabRow({ tabs: asked, open, labelOf, onOpen }: Props) {
  const { tab: recent } = usePrefs()
  const key = asked.join()
  const tabs = useMemo(() => sortTabs(asked), [key])
  const box = useRef<HTMLDivElement>(null)
  const ruler = useRef<HTMLDivElement>(null)
  const more = useRef<HTMLDivElement>(null)
  const [room, setRoom] = useState(0)
  const [sizes, setSizes] = useState<{ tabs: Record<string, number>; more: number }>({ tabs: {}, more: 70 })
  const [menu, setMenu] = useState(false)
  const typed = useRef({ text: '', at: 0 })
  const names = tabs.map(labelOf).join()

  useLayoutEffect(() => {
    const measure = () => {
      const all = [...ruler.current!.children] as HTMLElement[]
      setSizes({ tabs: Object.fromEntries(tabs.map((t, i) => [t, all[i]!.offsetWidth])), more: all.at(-1)!.offsetWidth })
    }
    measure()
    void document.fonts?.ready.then(() => { if (ruler.current) measure() })
  }, [tabs, names])
  useLayoutEffect(() => {
    const ro = new ResizeObserver(() => setRoom(box.current!.clientWidth))
    ro.observe(box.current!)
    setRoom(box.current!.clientWidth)
    return () => ro.disconnect()
  }, [])
  const { row, more: rest } = useMemo(() => fitTabs(tabs, sizes.tabs, room, sizes.more, open, recent as Tab | null), [tabs, sizes, room, open, recent])

  useEffect(() => {
    if (!menu) return
    const away = (e: Event) => { if (!more.current?.contains(e.target as Node)) setMenu(false) }
    document.addEventListener('pointerdown', away)
    more.current?.querySelector<HTMLElement>('[role=menuitem]')?.focus()
    return () => document.removeEventListener('pointerdown', away)
  }, [menu])

  const focusTab = (t: Tab) => requestAnimationFrame(() => document.getElementById(`tab-${t}`)?.focus())
  const onKey = (e: KeyboardEvent) => {
    const at = row.indexOf(open)
    const to = e.key === 'ArrowRight' ? (at + 1) % row.length : e.key === 'ArrowLeft' ? (at - 1 + row.length) % row.length : e.key === 'Home' ? 0 : e.key === 'End' ? row.length - 1 : -1
    if (to < 0) return
    e.preventDefault()
    onOpen(row[to]!)
    focusTab(row[to]!)
  }
  const take = (t: Tab) => {
    setMenu(false)
    setPrefs({ tab: t })
    onOpen(t)
    focusTab(t)
  }
  const onMenuKey = (e: KeyboardEvent) => {
    const items = [...more.current!.querySelectorAll<HTMLElement>('[role=menuitem]')]
    const at = items.indexOf(document.activeElement as HTMLElement)
    const go = (i: number) => { e.preventDefault(); e.stopPropagation(); items[(i + items.length) % items.length]?.focus() }
    if (e.key === 'Escape') {
      e.stopPropagation()
      setMenu(false)
      more.current!.querySelector('button')!.focus()
    } else if (e.key === 'Tab') setMenu(false)
    else if (e.key === 'ArrowDown') go(at + 1)
    else if (e.key === 'ArrowUp') go(at < 0 ? -1 : at - 1)
    else if (e.key === 'Home') go(0)
    else if (e.key === 'End') go(-1)
    else if (e.key.length === 1 && e.key !== ' ' && !e.metaKey && !e.ctrlKey) {
      const now = Date.now()
      typed.current = { text: (now - typed.current.at > 700 ? '' : typed.current.text) + e.key.toLowerCase(), at: now }
      const i = rest.findIndex((t) => labelOf(t).toLowerCase().startsWith(typed.current.text))
      if (i >= 0) go(i)
    }
  }
  const look = (t: Tab) => (t === 'frep' ? 'as-is' : undefined)
  return (
    <div className="tab-row" ref={box}>
      <div className="tabs" role="tablist" aria-label="Panel" onKeyDown={onKey}>
        {row.map((t) => <button key={t} id={`tab-${t}`} type="button" role="tab" className={look(t)} aria-selected={open === t} aria-controls="panel-body" tabIndex={open === t ? 0 : -1} onClick={() => onOpen(t)}>{labelOf(t)}</button>)}
      </div>
      {rest.length > 0 && (
        <div className="tab-more" ref={more}>
          <button type="button" aria-haspopup="menu" aria-expanded={menu} aria-controls={menu ? 'tab-menu' : undefined} onClick={() => setMenu(!menu)} onKeyDown={(e) => { if (e.key === 'ArrowDown' && !menu) { e.preventDefault(); setMenu(true) } }}>More<Icon name="down" size={11} /></button>
          {menu && <div id="tab-menu" className="menu" role="menu" aria-label="More tabs" onKeyDown={onMenuKey}>{rest.map((t) => <button key={t} type="button" role="menuitem" tabIndex={-1} className={look(t)} onClick={() => take(t)}>{labelOf(t)}</button>)}</div>}
        </div>
      )}
      <div className="tabs ruler" ref={ruler} aria-hidden="true">{tabs.map((t) => <span key={t} className={look(t)}>{labelOf(t)}</span>)}<span className="ruler-more">More<Icon name="down" size={11} /></span></div>
    </div>
  )
}
