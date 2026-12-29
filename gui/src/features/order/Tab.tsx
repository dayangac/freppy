import { lazy, Suspense, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import type { TabProps } from '../registry'
import { Empty, Loading, Segmented, Toolbar } from '../../ui/kit'
import { Files } from './Files'
import { Makers } from './Makers'
import { Place, type Shown } from './Place'
import './order.css'

const View3d = lazy(() => import('./View3d'))
type Part = 'files' | '3d' | 'makers'

export default function OrderTab({ source, design, machine, build }: TabProps) {
  const [part, setPart] = useState<Part>('files')
  const [maker, setMaker] = useState(machine.startsWith('pcbway') ? 'pcbway' : 'jlcpcb')
  const [shown, setShown] = useState<Shown | null>(null)
  const from = useRef<HTMLElement | null>(null)
  if (!design.board) return <Empty>This design has no layout yet</Empty>
  const show = (s: Shown) => { from.current = document.activeElement as HTMLElement | null; setShown(s) }
  const back = () => { flushSync(() => setShown(null)); from.current?.focus() }
  return (
    <>
      {shown && <Place design={design} shown={shown} onBack={back} />}
      <div className="order-main" hidden={!!shown}>
      <Toolbar label="Order"><Segmented label="Order view" value={part} options={[['files', 'Files'], ['3d', '3D'], ['makers', 'Makers']]} onPick={setPart} /></Toolbar>
      {part === 'files' ? <Files source={source} maker={maker} onMaker={setMaker} onShow={show} />
        : part === '3d' ? <Suspense fallback={<Loading>Opening the 3D view</Loading>}><View3d source={source} /></Suspense>
        : <Makers source={source} build={build} used={design.board.layers.filter((l) => l.endsWith('.Cu')).length} onShow={show} />}
      </div>
    </>
  )
}
