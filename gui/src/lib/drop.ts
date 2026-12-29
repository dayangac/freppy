import { useEffect, useRef, useState } from 'react'
import { droppedFiles, type Picked } from './files'

const hasFiles = (e: DragEvent) => !!e.dataTransfer?.types.includes('Files')
const elsewhere = (e: DragEvent) => !!(e.target as Element | null)?.closest?.('.kit-drop')

// Files may be dropped anywhere in the window. Without this the browser would leave the page and open them.
export function useDrop(send: ((files: Picked[]) => void) | null): boolean {
  const [over, setOver] = useState(false)
  const now = useRef(send)
  now.current = send
  const on = send !== null
  useEffect(() => {
    if (!on) return
    let gone = 0
    const move = (e: DragEvent) => {
      if (!hasFiles(e)) return
      e.preventDefault()
      setOver(!elsewhere(e))
      // Leaving the window sends no reliable event, but a drag over it repeats this one.
      clearTimeout(gone)
      gone = window.setTimeout(() => setOver(false), 400)
    }
    const drop = (e: DragEvent) => {
      if (!hasFiles(e)) return
      e.preventDefault()
      clearTimeout(gone)
      setOver(false)
      if (!elsewhere(e)) void droppedFiles(e.dataTransfer!).then((f) => now.current?.(f))
    }
    window.addEventListener('dragover', move)
    window.addEventListener('drop', drop)
    return () => {
      clearTimeout(gone)
      window.removeEventListener('dragover', move)
      window.removeEventListener('drop', drop)
    }
  }, [on])
  return over && on
}

let kept: Picked[] | null = null
// Files dropped on a page that has no message box wait here for the start page.
export const keepFiles = (files: Picked[]) => { kept = files }
export const takeFiles = () => { const f = kept; kept = null; return f }
