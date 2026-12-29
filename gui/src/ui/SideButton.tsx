import { Icon } from './icons'

// The mark says what the hidden list would show.
export function SideButton({ shown, mark = null, onClick }: { shown: boolean; mark?: 'waits' | 'runs' | null; onClick: () => void }) {
  if (shown) return null
  const more = mark === 'waits' ? ', a chat waits for you' : mark === 'runs' ? ', something is running' : ''
  return <button type="button" className="icon-btn side-btn" aria-label="Show sidebar" title={`Show sidebar${more}`} onClick={onClick}><Icon name="side" />{mark && <i className={mark}><span className="sr">{more.slice(2)}</span></i>}</button>
}
