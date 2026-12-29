import { useMemo, useRef } from 'react'
import type { Design } from '../../api/types'
import { chosenIn } from '../../lib/chosen'
import { setPrefs, usePrefs } from '../../lib/prefs'
import { useSelection } from '../../lib/selection'
import type { ViewMemory } from '../../lib/use-viewport'
import { BoardView } from '../../ui/BoardView'
import { Icon } from '../../ui/icons'
import { focusFor } from './logic'
import type { Spot } from './types'

export interface Shown { title: string; spot: Spot }

export function Place({ design, shown, onBack }: { design: Design; shown: Shown; onBack: () => void }) {
  const prefs = usePrefs()
  const memory: ViewMemory = useRef(null)
  const selection = useSelection()
  const chosen = useMemo(() => chosenIn(design, selection), [design, selection])
  const focus = useMemo(() => focusFor(shown.spot), [shown])
  return (
    <>
      <div className="caption"><button type="button" className="quiet" autoFocus onClick={onBack}><Icon name="back" size={13} />Back</button><span className="cap-text">{shown.title}</span></div>
      <BoardView id="order place" memory={memory} design={design} focus={focus} focusId={shown.title} chosen={chosen} theme={`${prefs.theme} ${prefs.copper}`} mono={prefs.copper === 'mono'} onMono={(m) => setPrefs({ copper: m ? 'mono' : 'kicad' })} />
    </>
  )
}
