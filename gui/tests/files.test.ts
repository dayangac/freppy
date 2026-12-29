import { expect, it } from 'vitest'
import { isDesignFile, toSend } from '../src/lib/files'

it('sends only the file types the server accepts', () => {
  const yes = ['a.kicad_pro', 'a.kicad_sch', 'a.kicad_pcb', 'a.kicad_dru', 'a.kicad_sym', 'R_0603.kicad_mod', 'fp-lib-table', 'sym-lib-table', 'b.circuit.json']
  const no = ['index.tsx', 'a.kicad_prl', 'a.step', 'package.json', 'fp-info-cache', 'my-fp-lib-table']
  expect([...yes, ...no].filter((name) => isDesignFile({ name }))).toEqual(yes)
})

const file = (path: string) => ({ path, file: { name: path.split('/').pop()! } as File })
it('leaves out hidden and backup folders from a picked folder', () => {
  const all = ['p/a.kicad_sch', 'p/.history/a.kicad_sch', 'p/p-backups/a.kicad_sch', 'p/notes.txt'].map(file)
  expect(toSend(all).files.map((f) => f.path)).toEqual(['p/a.kicad_sch'])
})
it('leaves out library footprints only when there are too many files', () => {
  const lib = Array.from({ length: 80 }, (_, i) => file(`p/l.pretty/f${i}.kicad_mod`))
  expect(toSend([file('p/a.kicad_pcb'), ...lib.slice(0, 5)])).toMatchObject({ footprintsLeftOut: 0, files: { length: 6 } })
  expect(toSend([file('p/a.kicad_pcb'), ...lib])).toMatchObject({ footprintsLeftOut: 80, files: [{ path: 'p/a.kicad_pcb' }] })
})
