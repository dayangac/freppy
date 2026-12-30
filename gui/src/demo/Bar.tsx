import { useEffect, useState } from 'react'
import { HOME } from './answers'
import { Need } from './Need'

const TELL = 'freppy-demo-need'
export const tell = () => void window.dispatchEvent(new Event(TELL))

export function Bar() {
  const [told, setTold] = useState(0)
  const [hash, setHash] = useState(location.hash)
  useEffect(() => {
    const on = () => setTold((n) => n + 1)
    const moved = () => { setHash(location.hash); setTold(0) }
    window.addEventListener(TELL, on)
    window.addEventListener('hashchange', moved)
    return () => { window.removeEventListener(TELL, on); window.removeEventListener('hashchange', moved) }
  }, [])
  useEffect(() => {
    if (!told) return
    const away = (e: Event) => { if (!(e.target as Element).closest?.('.demo-told')) setTold(0) }
    const t = setTimeout(() => setTold(0), 8000)
    window.addEventListener('pointerdown', away)
    return () => { clearTimeout(t); window.removeEventListener('pointerdown', away) }
  }, [told])
  const scripted = hash.startsWith('#/run/')
  return (
    <>
      <p className="demo-bar">
        <span>{scripted ? 'Demo check: the model replies are scripted.' : <>Demo with finished boards.<span className="demo-more"> To build your own, install freppy.</span></>}</span>
        <a href={HOME} target="_blank" rel="noreferrer">Install freppy</a>
      </p>
      <div role="status">{told > 0 && <div className="demo-told"><Need /><button type="button" className="quiet" onClick={() => setTold(0)}>Close</button></div>}</div>
    </>
  )
}
