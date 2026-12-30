import { useCallback, useMemo, useRef, useState } from 'react'
import type { Design } from '../../api/types'
import { chosenIn } from '../../lib/chosen'
import { setPrefs, usePrefs } from '../../lib/prefs'
import { useSelection } from '../../lib/selection'
import { useLoad } from '../../lib/use-load'
import type { KeptView } from '../../lib/use-viewport'
import { BoardView } from '../../ui/BoardView'
import { Empty } from '../../ui/kit'
import { featureJson, featureUrl } from '../api'
import type { TabProps } from '../registry'
import { Answer, type Shown } from './Answer'
import { focusOf } from './lib'
import type { Job } from './types'

export default function WhyTab(props: TabProps) {
  const { source, design } = props
  if (!design.board) return <Empty>This design has no layout yet</Empty>
  if (source.kind !== 'build' && design.format !== 'kicad') return <Empty>This works on KiCad boards</Empty>
  return <Why key={JSON.stringify(source)} {...props} />
}

function Why({ source, design }: TabProps) {
  const about = useMemo((): Record<string, string> => (source.kind === 'design' ? { design_path: source.path } : source.kind === 'run' ? { run_id: source.id, version: source.version } : { build_id: source.id, candidate_id: source.candidate }), [source])
  const [job, setJob] = useState<Job | null>(null)
  const [shown, setShown] = useState<Shown | null>(null)
  const prefs = usePrefs()
  const before = useRef<KeptView | null>(null)
  const after = useRef<KeptView | null>(null)
  const selection = useSelection()
  const offer = shown?.kind === 'offer' ? job?.report.offers[shown.at] : undefined
  const cause = shown?.kind === 'cause' ? job?.report.causes[shown.at] : undefined
  const url = job && offer ? featureUrl('why', `/${job.id}/offer/${offer.id}`) : null
  const drawn = useLoad(url, () => featureJson<Design>(url!))
  const look = drawn.data ?? design
  const focus = useMemo(() => (cause ? focusOf(cause) : offer?.refs.length ? { refs: new Set(offer.refs), nets: new Set<string>(), pins: new Set<string>(), points: [] } : null), [cause, offer])
  const chosen = useMemo(() => chosenIn(look, selection), [look, selection])
  const onJob = useCallback((j: Job | null) => setJob(j), [])
  const name = offer ? `After: ${offer.title}` : null
  return (
    <div className="why-body">
      <div className="why-board">
        {name && <p className="why-name" role="status">{drawn.error ?? (drawn.loading ? 'Loading the drawing' : name)}</p>}
        <BoardView key={url ?? 'now'} id={`why ${JSON.stringify(source)} ${url ?? ''}`} memory={url ? after : before} design={look} focus={focus} focusId={shown && `${shown.kind} ${shown.at}`}
          chosen={chosen} theme={`${prefs.theme} ${prefs.copper}`} mono={prefs.copper === 'mono'} onMono={(m) => setPrefs({ copper: m ? 'mono' : 'kicad' })} />
      </div>
      <Answer body={{ source: about }} latest={about} shown={shown} onShow={setShown} onJob={onJob} />
    </div>
  )
}
