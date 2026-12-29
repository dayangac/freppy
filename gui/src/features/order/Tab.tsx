import { lazy, Suspense, useState } from 'react'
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
  if (!design.board) return <Empty>This design has no layout yet</Empty>
  if (shown) return <Place design={design} shown={shown} onBack={() => setShown(null)} />
  return (
    <>
      <Toolbar label="Order"><Segmented label="Order view" value={part} options={[['files', 'Files'], ['3d', '3D'], ['makers', 'Makers']]} onPick={setPart} /></Toolbar>
      {part === 'files' ? <Files source={source} maker={maker} onMaker={setMaker} onShow={setShown} />
        : part === '3d' ? <Suspense fallback={<Loading>Opening the 3D view</Loading>}><View3d source={source} /></Suspense>
        : <Makers source={source} build={build} onShow={setShown} />}
    </>
  )
}
