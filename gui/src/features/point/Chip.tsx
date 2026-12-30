import type { ChatItem, Target } from '../../api/chat-types'
import { clearSelection, usePointed } from '../../lib/selection'
import { Icon } from '../../ui/icons'
import { goAsk, isPointed, labelOf } from './lib'
import './point.css'

const Dot = () => <svg className="icon" viewBox="0 0 16 16" width={12} height={12} aria-hidden="true"><path d="M8 1.5v3M8 11.5v3M1.5 8h3M11.5 8h3M8 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6z" /></svg>

// What goes with the next message.
export function PointChip() {
  const p = usePointed()
  if (!isPointed(p)) return null
  const label = labelOf(p)
  return (
    <span className="chip point-chip" title={[...p.refs, ...p.nets].slice(0, 40).join(', ')}>
      <Dot /><span className="sr">About </span><b>{label}</b>
      <button type="button" aria-label={`Remove ${label}`} onClick={clearSelection}><Icon name="close" size={12} /></button>
    </span>
  )
}

// Over the board: what is chosen, and the way to the text box.
export function AskBar() {
  const p = usePointed()
  if (!isPointed(p)) return null
  const label = labelOf(p)
  return (
    <div className="point-bar">
      <button type="button" onClick={goAsk}>Ask about <b>{label}</b></button>
      <button type="button" aria-label={`Clear ${label}`} onClick={clearSelection}><Icon name="close" size={12} /></button>
    </div>
  )
}

// What a sent message was about.
export function SentAbout({ item, show }: { item: ChatItem; show: (t: Target) => void }) {
  const t = item.targets[0]
  if (!t || !isPointed(t)) return null
  return <button type="button" className="point-sent" title={[...t.refs, ...t.nets].slice(0, 40).join(', ')} onClick={() => show(t)}><Dot />{labelOf(t)}</button>
}
