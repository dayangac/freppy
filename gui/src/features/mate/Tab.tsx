import { useEffect, useState } from 'react'
import { useLoad } from '../../lib/use-load'
import { Check, Empty, Failed, Loading, Notice, Select, Toolbar } from '../../ui/kit'
import { featureJson, featureUrl, sourceQuery } from '../api'
import type { TabProps } from '../registry'
import { type Choice, plugLabel, question, startPlug, startThing, thingOptions, TYPED } from './lib'
import { Result } from './Result'
import type { Fit, Overview } from './types'
import './mate.css'

const NONE: Choice = { ref: '', thing: '', variant: '', side: '', pins: '', gives: false }

function Answer({ body }: { body: Record<string, unknown> }) {
  const { data, error, retry } = useLoad(JSON.stringify(body), () => featureJson<Fit>(featureUrl('mate', '/fit'), body))
  if (error) return <Failed error={error} onRetry={retry} />
  return data ? <Result fit={data} /> : <Loading>Comparing</Loading>
}

export default function MateTab({ source }: TabProps) {
  const about = sourceQuery(source)
  const url = featureUrl('mate', '/plugs', about)
  const { data, error, retry } = useLoad(url, () => featureJson<Overview>(url))
  const [choice, setChoice] = useState<Choice>(NONE)
  const [draft, setDraft] = useState('')
  useEffect(() => {
    if (!data) return
    const plug = startPlug(data)
    setDraft('')
    setChoice({ ...NONE, ref: plug?.ref ?? '', thing: startThing(plug) })
  }, [data])
  if (error) return <Failed error={error} onRetry={retry} />
  if (!data) return <Loading>Reading the connectors</Loading>
  if (!data.plugs.length) return <Empty>This circuit has no connector with numbered pins</Empty>
  const set = (more: Partial<Choice>) => setChoice((c) => ({ ...c, ...more }))
  const thing = data.things.find((t) => t.id === choice.thing)
  const body = question(about, choice, data.things)

  return (
    <div className="mate-main">
      <Toolbar label="What plugs in where">
        <Select label="Connector" value={choice.ref} options={data.plugs.map((p) => [p.ref, plugLabel(p)] as const)} onPick={(ref) => set({ ref })} />
        <Select label="Plugs in" value={choice.thing} options={thingOptions(data.things)} onPick={(t) => set({ thing: t, variant: '', side: '' })} />
        {thing && thing.variants.length > 1 && <Select label="Which one" value={choice.variant} options={[['', 'Not sure'], ...thing.variants.map((v) => [v.id, v.title] as const)]} onPick={(variant) => set({ variant })} />}
        {thing?.sides && <Select label="Side" value={choice.side} options={[['', 'Not sure'], ['top', 'Top'], ['bottom', 'Bottom']]} onPick={(side) => set({ side })} />}
      </Toolbar>
      <div className="scroll mate">
        {!data.has_board && <Notice kind="warning" title="No board yet.">Only pin numbers can be compared.</Notice>}
        {choice.thing === TYPED && (
          <form className="mate-typed" onSubmit={(e) => { e.preventDefault(); set({ pins: draft }) }}>
            <label htmlFor="mate-pins">Pins of the thing, in order</label>
            <textarea id="mate-pins" rows={3} maxLength={2000} spellCheck={false} placeholder="1 GND, 2 VCC 3.3V, 3 SCL, 4 SDA" value={draft} onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) set({ pins: draft }) }} />
            <div className="mate-row">
              <Check label="It brings the supply" checked={choice.gives} onChange={(gives) => set({ gives })} />
              <button type="submit" className="primary" disabled={!draft.trim()}>Compare</button>
            </div>
          </form>
        )}
        {body && <Answer key={JSON.stringify(body)} body={body} />}
      </div>
    </div>
  )
}
