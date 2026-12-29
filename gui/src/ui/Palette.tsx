import { useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { find, useGroups } from '../lib/commands'
import { Icon } from './icons'
import { Keys } from './kit'

function Modal({ label, className, onClose, children }: { label: string; className: string; onClose: () => void; children: ReactNode }) {
  const box = useRef<HTMLDialogElement>(null)
  useLayoutEffect(() => {
    const el = box.current!
    el.showModal()
    return () => el.close()
  }, [])
  return <dialog ref={box} className={`modal ${className}`} aria-label={label} onCancel={(e) => { e.preventDefault(); onClose() }} onClick={(e) => { if (e.target === box.current) onClose() }}>{children}</dialog>
}

export function Palette({ onClose }: { onClose: () => void }) {
  const groups = useGroups()
  const [text, setText] = useState('')
  const [at, setAt] = useState(0)
  const list = useRef<HTMLUListElement>(null)
  const hits = useMemo(() => find(groups, text), [groups, text])
  const now = Math.min(at, Math.max(0, hits.length - 1))
  useEffect(() => { list.current?.querySelector('[aria-selected=true]')?.scrollIntoView({ block: 'nearest' }) }, [now, hits])
  const run = (i: number) => {
    const hit = hits[i]
    if (!hit) return
    onClose()
    // The dialog gives the focus back when it closes, so what a command focuses must come after.
    setTimeout(hit.command.run)
  }
  const onKey = (e: KeyboardEvent) => {
    if (e.nativeEvent.isComposing) return
    const to: Record<string, () => void> = { ArrowDown: () => setAt((now + 1) % hits.length), ArrowUp: () => setAt((now - 1 + hits.length) % hits.length), Enter: () => run(now) }
    if (!to[e.key]) return
    e.preventDefault()
    if (hits.length) to[e.key]!()
  }
  return (
    <Modal label="Go to or do" className="palette" onClose={onClose}>
      <label className="palette-in"><Icon name="search" size={15} />
        <input type="text" autoFocus role="combobox" aria-expanded="true" aria-controls="palette-list" aria-activedescendant={hits.length ? `cmd-${now}` : undefined} aria-label="Go to or do" placeholder="Chat, board, tab or action" autoComplete="off" spellCheck={false} value={text} onChange={(e) => { setText(e.target.value); setAt(0) }} onKeyDown={onKey} />
      </label>
      <ul id="palette-list" role="listbox" aria-label="Results" ref={list}>
        {hits.map((h, i) => (
          <li key={`${h.title} ${h.command.id}`} id={`cmd-${i}`} role="option" aria-selected={i === now} onPointerMove={() => setAt(i)} onClick={() => run(i)}>
            {!text.trim() && h.title !== hits[i - 1]?.title && <span className="label" aria-hidden="true">{h.title}</span>}
            <span className="cmd"><b>{h.command.label}</b>{h.command.hint && <span className="cmd-hint">{h.command.hint}</span>}{h.command.keys ? <Keys keys={h.command.keys} /> : text.trim() ? <span className="cmd-kind">{h.title}</span> : null}</span>
          </li>
        ))}
        {!hits.length && <li className="dim none">Nothing matches</li>}
      </ul>
    </Modal>
  )
}

export const SHORTCUTS: [string, [string, string[]][]][] = [
  ['Everywhere', [['Go to or do', ['mod+k']], ['New chat', ['shift+mod+o']], ['Sidebar', ['mod+b']], ['Panel', ['mod+j']], ['This list', ['?']]]],
  ['Message', [['Send', ['enter']], ['New line', ['shift+enter']]]],
  ['Board and FRep', [['Move', ['left', 'up', 'down', 'right']], ['Zoom', ['+', '-']], ['Whole board', ['0']], ['Choose nothing', ['esc']]]],
  ['Board edge', [['Undo', ['mod+z']], ['Redo', ['shift+mod+z']]]],
  ['Findings', [['Filter', ['/']], ['Next and previous', ['down', 'up']]]],
]
export const ShortcutList = () => <>{SHORTCUTS.map(([title, rows]) => <section key={title}><h3 className="label">{title}</h3>{rows.map(([name, keys]) => <div key={name} className="setting"><span>{name}</span><span className="key-row">{keys.map((k) => <Keys key={k} keys={k} />)}</span></div>)}</section>)}</>

export const Shortcuts = ({ onClose }: { onClose: () => void }) => (
  <Modal label="Keys" className="keys" onClose={onClose}>
    <header><h2>Keys</h2><button type="button" className="icon-btn" aria-label="Close" onClick={onClose}><Icon name="close" /></button></header>
    <div className="keys-in"><ShortcutList /></div>
  </Modal>
)
