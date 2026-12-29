import { useState } from 'react'
import { api } from '../../api'
import { useLoad } from '../../lib/use-load'
import { Empty, Failed, Loading, Select, Toolbar } from '../../ui/kit'
import { featureJson, featureUrl } from '../api'
import { watchOptions, type WatchState } from './lib'
import { Watching } from './Tab'

export default function Page() {
  const designs = useLoad('designs', () => api.designs())
  const [picked, setPicked] = useState<string | null>(null)
  const watched = useLoad('watched', () => featureJson<WatchState[]>(featureUrl('watch')))
  const options = designs.data && watchOptions(designs.data.map((d) => d.path), watched.data ?? [])
  const path = picked ?? options?.[0]?.[0]
  if (designs.error) return <Failed error={designs.error} onRetry={designs.retry} />
  if (!options || watched.loading) return <Loading>Looking for designs</Loading>
  if (!path) return <Empty>There is no design in this folder yet.</Empty>
  return (
    <div className="watch-page">
      <Toolbar label="Design"><Select label="Design" value={path} options={options} onPick={setPicked} /></Toolbar>
      <Watching key={path} path={path} />
    </div>
  )
}
