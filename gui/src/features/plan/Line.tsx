import { useRef, useState, type ReactNode } from 'react'

interface Props {
  name: string
  value: string
  // What stands there while nobody types.
  children?: ReactNode
  empty?: string
  locked: boolean
  number?: boolean
  // Returns why the text cannot be taken, or null.
  onSave: (text: string) => string | null
}

// Text that turns into a field in its own place. Enter or leaving saves, Escape does not.
export function Line({ name, value, children, empty = 'Add', locked, number, onSave }: Props) {
  const [text, setText] = useState<string | null>(null)
  const [wrong, setWrong] = useState<string | null>(null)
  const back = useRef<HTMLButtonElement>(null)
  const shown = children ?? value
  if (locked) return <span>{shown}</span>
  if (text === null) return <button ref={back} type="button" className="plan-line" aria-label={`${name}: ${value || empty}. Change`} onClick={() => setText(value)}>{shown || <span className="dim">{empty}</span>}</button>
  const close = (focus: boolean) => {
    setText(null)
    setWrong(null)
    if (focus) requestAnimationFrame(() => back.current?.focus())
  }
  const save = (focus: boolean) => {
    if (text.trim() === value.trim()) return close(focus)
    const why = onSave(text.trim())
    if (why) setWrong(why)
    else close(focus)
  }
  const common = {
    'aria-label': name, 'aria-invalid': wrong ? true : undefined, value: text, autoFocus: true, autoComplete: 'off',
    onBlur: () => save(false),
  }
  const keys = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); save(true) }
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(true) }
  }
  return (
    <span className="plan-edit">
      {number
        ? <input {...common} inputMode="decimal" className="short" onChange={(e) => setText(e.target.value)} onKeyDown={keys} onFocus={(e) => e.target.select()} />
        : <textarea {...common} rows={Math.min(4, Math.ceil((text.length + 1) / 60))} maxLength={600} onChange={(e) => setText(e.target.value)} onKeyDown={keys} />}
      {wrong && <span className="problem" role="alert">{wrong}</span>}
    </span>
  )
}
