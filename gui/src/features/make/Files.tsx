import { useState } from 'react'
import { saveBlob } from '../../lib/download'
import { Download } from '../../ui/kit'
import { featureFetch, featureUrl } from '../api'
import { handOver, minutes, modsAddress, modsLink, pressText } from './lib'
import type { Made, MadeFile, Place, Setup } from './types'

const titleOf = (f: MadeFile) => (f.job === 'traces' ? `Traces, ${f.side}` : f.job === 'holes' ? 'Holes' : 'Outline')
const fileUrl = (made: Made, name: string) => featureUrl('make', `/${made.id}/files/${encodeURIComponent(name)}`)

function OpenInMods({ made, file, place, setup, mods }: { made: Made; file: MadeFile; place: Place; setup: Setup; mods: string }) {
  const [busy, setBusy] = useState(false)
  const [said, setSaid] = useState<{ text: string; bad?: boolean } | null>(null)
  const open = async () => {
    const link = modsLink(place.program, mods)
    // Opened at once, because a browser blocks a window that comes later than the click.
    const other = window.open('about:blank')
    setBusy(true)
    setSaid({ text: 'Opening mods' })
    try {
      if (other) {
        other.opener = null
        other.location.href = link
      }
      const picture = await (await featureFetch(fileUrl(made, file.name))).blob()
      const how = other ? await handOver(other, await picture.arrayBuffer(), new URL(link).origin, window) : 'blocked'
      const press = pressText(place, setup, file.job)
      if (how === 'ready') setSaid({ text: `The picture is in mods. There, ${press.replace(', then "calculate"', '')}, compare the values below, then "calculate".` })
      else if (how === 'closed') setSaid({ text: 'The mods window was closed.' })
      else {
        saveBlob(picture, file.name)
        setSaid({ bad: true, text: `${how === 'blocked' ? 'The browser blocked the mods window' : 'mods did not take the picture'}, so it was downloaded. In mods press "select png file", then ${press}.` })
      }
    } catch (e) {
      setSaid({ bad: true, text: e instanceof Error ? e.message : String(e) })
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <button type="button" disabled={busy} onClick={() => void open()}>Open in mods<span className="sr"> for {titleOf(file)}</span></button>
      {said && <p className={said.bad ? 'problem' : 'dim'} role="status">{said.text}</p>}
    </>
  )
}

export function Files({ made, place, setup, mods, onMods, stale }: { made: Made; place: Place; setup: Setup; mods: string; onMods: (address: string) => void; stale: boolean }) {
  const [typed, setTyped] = useState<string | null>(null)
  const pictures = made.files.filter((f) => f.kind === 'picture')
  const wrong = typed !== null && !modsAddress(typed)
  return (
    <section aria-labelledby="make-files">
      <h3 id="make-files">Files</h3>
      <p className="dim">Open in mods shows the picture in {new URL(mods).host}, in a new window.</p>
      <ul className="make-files" inert={stale}>
        {pictures.map((p) => {
          const path = made.files.find((f) => f.kind === 'path' && f.job === p.job && f.side === p.side)
          return (
            <li key={p.name}>
              <div><b>{titleOf(p)}</b>{path && <span className="dim">{path.tool}, {minutes(path.seconds!)}</span>}</div>
              <div className="make-row">
                {path && <Download url={fileUrl(made, path.name)} name={path.name} primary>{place.writes === 'rml' ? 'RML' : 'G-code'}<span className="sr"> for {titleOf(p)}</span></Download>}
                <Download url={fileUrl(made, p.name)} name={p.name}>Picture<span className="sr"> for {titleOf(p)}</span></Download>
                <OpenInMods key={made.id} made={made} file={p} place={place} setup={setup} mods={mods} />
              </div>
              <p className="dim">In mods: {p.compare}</p>
            </li>
          )
        })}
      </ul>
      <div className="make-row" inert={stale}><Download url={featureUrl('make', `/${made.id}/files.zip`)} name="make.zip">All files</Download></div>
      {!place.writes && <p className="dim">mods makes the tool path for this machine.</p>}
      <label className="field make-address">mods address
        <input type="url" value={typed ?? mods} spellCheck={false} aria-invalid={wrong || undefined} onChange={(e) => { setTyped(e.target.value); const good = modsAddress(e.target.value); if (good) onMods(good) }} onBlur={() => setTyped(null)} />
      </label>
    </section>
  )
}
