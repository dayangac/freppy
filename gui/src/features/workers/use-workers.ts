import { useCallback, useState } from 'react'
import { useLoad } from '../../lib/use-load'
import { featureJson, featureUrl } from '../api'
import type { Settings, View, Worker } from './data'

export const url = (path = '', query: Record<string, string> = {}) => featureUrl('workers', path, query)
const text = (e: unknown) => (e instanceof Error ? e.message : String(e))

// The connections and settings, with everything that changes them.
export function useWorkers() {
  const { data, error, retry } = useLoad('workers', () => featureJson<View>(url()))
  const [saved, setSaved] = useState<View | null>(null)
  const [asked, setAsked] = useState<Record<string, Worker>>({})
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const view = saved ?? data

  const attempt = async (act: () => Promise<void>): Promise<string | null> => {
    setBusy(true)
    setProblem(null)
    try {
      await act()
      return null
    } catch (e) {
      setProblem(text(e))
      return text(e)
    } finally {
      setBusy(false)
    }
  }
  const save = (settings: Settings) => attempt(async () => {
    try {
      setSaved(await featureJson<View>(url('/settings'), settings))
    } catch (e) {
      // What another page or the terminal has saved since must be seen before the next try.
      await featureJson<View>(url()).then(setSaved, () => undefined)
      throw e
    }
  })
  const contact = (w: Worker) => attempt(async () => {
    const found = await featureJson<Worker>(url('/check'), { worker: w.worker, address: w.address })
    setAsked((a) => ({ ...a, [w.worker]: found }))
  })
  const checkAgain = () => attempt(async () => setSaved(await featureJson<View>(url('', { fresh: 'true' }))))
  // Quietly, for a page that waits until something is installed or signed in.
  const lookAgain = useCallback(async (all = false) => {
    const found = await featureJson<View>(url('', { [all ? 'fresh' : 'waiting']: 'true' })).catch(() => null)
    if (found) setSaved((old) => (old && old.settings.revision !== found.settings.revision ? old : found))
  }, [])
  const workers = (view?.workers ?? []).map((w) => { const a = asked[w.worker]; return a && a.address === w.address ? a : w })
  return { view, workers, error, retry, busy, problem, save, contact, checkAgain, lookAgain }
}
