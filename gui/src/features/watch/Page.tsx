import { useState } from 'react'
import { api } from '../../api'
import { useLoad } from '../../lib/use-load'
import { Empty, Failed, Loading, Select, Toolbar } from '../../ui/kit'
import { Watching } from './Tab'

export default function Page() {
  const designs = useLoad('designs', () => api.designs())
  const [picked, setPicked] = useState<string | null>(null)
  const path = picked ?? designs.data?.[0]?.path
  if (designs.error) return <Failed error={designs.error} onRetry={designs.retry} />
  if (!designs.data) return <Loading>Looking for designs</Loading>
  if (!path) return <Empty>There is no design in this folder yet.</Empty>
  return (
    <div className="watch-page">
      <Toolbar label="Design"><Select label="Design" value={path} options={designs.data.map((d) => [d.path, d.path])} onPick={setPicked} /></Toolbar>
      <Watching key={path} path={path} />
    </div>
  )
}
