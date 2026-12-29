import type { Build } from '../api/build-types'
import type { DesignEntry, Run } from '../api/types'
import { familyOf } from './family'
import { designName, shortName } from './text'

const folder = (p: string) => p.split(/[\\/]/).slice(0, -1).join('/')
// A check may name the schematic where the list names the project.
const same = (a: string, b: string) => folder(a) === folder(b) && designName(a) === designName(b)

export interface Board { design: DesignEntry; run: Run | null }
export function boardsOf(designs: DesignEntry[], runs: Run[]): Board[] {
  const newest = [...runs].sort((a, b) => b.created - a.created)
  return designs
    .map((design) => ({ design, run: newest.find((r) => same(r.design_path, design.path)) ?? null }))
    .sort((a, b) => (b.run?.created ?? 0) - (a.run?.created ?? 0) || a.design.name.localeCompare(b.design.name))
}
export const lastCheck = (path: string, runs: Run[]) => boardsOf([{ path, name: '', format: '' }], runs)[0]!.run

export interface Made { build: Build; name: string }
// Of the versions of one board, the newest that worked stands for all.
export function madeOf(builds: Build[]): Made[] {
  const seen = new Set<string>()
  return builds.filter((b) => b.best).sort((a, b) => b.created - a.created).flatMap((build) => {
    if (seen.has(build.id)) return []
    for (const b of familyOf(build.id, builds)) seen.add(b.id)
    return [{ build, name: shortName(build.spec) }]
  })
}

export interface Idea { text: string; design: string | null }
export function ideasFor(boards: Board[]): Idea[] {
  const next = boards.find((b) => !b.run) ?? boards[0]
  const build: Idea = { text: 'Build a 5 V status light with an ATtiny412, under 40 x 30 mm', design: null }
  if (!next) return [build, { text: 'Build a USB-C breakout with a 3.3 V regulator', design: null }, { text: 'What can you check on a board?', design: null }]
  const { name, path } = next.design
  return [{ text: `Check ${name} before I order it`, design: path }, build, { text: `Explain what ${name} does, part by part`, design: path }]
}
