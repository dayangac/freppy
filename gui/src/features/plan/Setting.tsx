import { useState } from 'react'
import { Segmented } from '../../ui/kit'
import { useLoad } from '../../lib/use-load'
import { featureJson, featureUrl } from '../api'

const URL = featureUrl('plan', '/settings')

export default function Setting() {
  const got = useLoad('plan-settings', () => featureJson<{ ask: boolean }>(URL))
  const [mine, setMine] = useState<boolean | null>(null)
  const [error, setError] = useState<string | null>(null)
  const ask = mine ?? got.data?.ask
  const pick = async (v: 'no' | 'yes') => {
    setError(null)
    try {
      setMine((await featureJson<{ ask: boolean }>(URL, { ask: v === 'no' })).ask)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }
  const wrong = error ?? got.error
  return (
    <>
      <div className="setting"><span>Build without asking</span><Segmented label="Build without asking" value={ask === false ? 'yes' : 'no'} disabled={ask === undefined} options={[['no', 'Off'], ['yes', 'On']]} onPick={(v) => void pick(v)} /></div>
      {wrong && <p className="problem" role="alert">{wrong}</p>}
    </>
  )
}
