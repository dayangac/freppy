import { describe, expect, it } from 'vitest'
import { choices, findingBox, groups, pick, strength } from '../src/features/diff/lib'
import type { Change, Commit } from '../src/features/diff/types'
import type { Build } from '../src/api/build-types'
import { finding, run } from './helpers'

const change = (id: string, over: Partial<Change> = {}): Change => ({ id, kind: 'part', what: ['moved'], name: id, was: null, lines: ['moved 1 mm'], layer: null, nets: [], box: null, old: [], new: [], ...over })
const commits: Commit[] = [{ id: 'aaaaaaaaaa', when: 1, subject: 'newest' }, { id: 'bbbbbbbbbb', when: 0, subject: '' }]
const spot = (x: number, y: number) => ({ ref: 'R1', pin: '2', net: 'VCC', x, y })

describe('what to compare with', () => {
  it('starts with the last commit and offers other files after it', () => {
    const found = choices({ kind: 'design', path: 'a.kicad_pro' }, null, null, commits, ['a.kicad_pro', 'b.kicad_pro'])
    expect(found.map((c) => c.key)).toEqual(['aaaaaaaaaa', 'bbbbbbbbbb', 'file b.kicad_pro'])
    expect(found[0]).toMatchObject({ a: { design_path: 'a.kicad_pro', revision: 'aaaaaaaaaa' }, b: { design_path: 'a.kicad_pro' } })
    expect(found[1]!.label).toContain('bbbbbbbb')
  })
  it('puts the repaired copy first, and only if something was repaired', () => {
    const fixed = run({ repairs: [{ finding_id: 'f', round: 1, fix: null, outcome: 'accepted', layout: 'none', reason: '' }] })
    const at = { kind: 'run', id: 'r', version: 'original' } as const
    expect(choices(at, fixed, null, commits, [])[0]).toMatchObject({ key: 'repair', b: { version: 'repaired' } })
    expect(choices(at, run(), null, commits, [])[0]!.key).toBe('aaaaaaaaaa')
  })
  it('does not ask for the history of a file outside the workspace', () => {
    expect(choices({ kind: 'run', id: 'r', version: 'original' }, run({ design_path: '/tmp/a.kicad_pro' }), null, commits, [])).toEqual([])
  })
  it('offers the best layout first', () => {
    const build = { best: 'c3', candidates: [{ id: 'c1' }, { id: 'c2' }, { id: 'c3' }] } as unknown as Build
    expect(choices({ kind: 'build', id: 'b', candidate: 'c1' }, null, build, [], []).map((c) => c.a.candidate_id)).toEqual(['c3', 'c2'])
  })
})

describe('list of changes', () => {
  it('groups by kind, leaves out empty groups and moves old places with the sheet', () => {
    const found = groups([change('a', { kind: 'rule' }), change('b')], { new: [finding('n')], gone: [finding('g', { locations: [spot(1, 2)] })], same: [], not_run: [] }, [10, 0])
    expect(found.map((g) => g.title)).toEqual(['Parts', 'Rules', 'New findings', 'Gone findings'])
    expect(found[3]!.rows[0]).toMatchObject({ note: 'R1.2', box: [10, 1, 12, 3] })
  })
  it('has no box for a finding without a place', () => expect(findingBox(finding('x'))).toBeNull())
  it('picks the smallest change under the pointer', () => {
    const rows = groups([change('big', { box: [0, 0, 10, 10] }), change('small', { box: [4, 4, 5, 5] })], null, [0, 0])[0]!.rows
    expect(pick(rows, 4.5, 4.5, 0)?.id).toBe('small')
    expect(pick(rows, 1, 1, 0)?.id).toBe('big')
    expect(pick(rows, 11, 11, 0.5)).toBeNull()
  })
  it('fades one version at each end only', () => {
    expect(strength(0)).toEqual({ before: 1, after: 0 })
    expect(strength(0.5)).toEqual({ before: 1, after: 1 })
    expect(strength(1)).toEqual({ before: 0, after: 1 })
  })
})
