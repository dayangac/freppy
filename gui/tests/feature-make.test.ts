import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { betterTool, cutWidth, fresh, handOver, headline, minutes, modsAddress, modsLink, onMachine, placeAt, pressText, readKept, startSetup, upper, wayOf } from '../src/features/make/lib'
import type { Options, Place, Reach, Setup, Shown, Tool } from '../src/features/make/types'

const place = (id: string, more: Partial<Place> = {}): Place => ({ id, title: id, kind: 'mill', program: 'programs/a b/c', writes: null, presets: true, feed: 1, plunge: 1, spindle: 0, profile: 'p', source: '', ...more })
const tool = (id: string, diameter: number, angle = 0): Tool & { id: string } => ({ id, name: id, kind: angle ? 'vbit' : 'flat', diameter, angle, source: '' })
const defaults: Setup = { machine: 'srm-20', tool: '1/64', cutter: '1/32', passes: 4, depth: 0.1, bite: 0, copper: 0.035, uneven: null, tabs: 4, hole_step: 0.25, cut_step: 0.6, thickness: null, dpi: 1000, feed: null, plunge: null, spindle: null }
const options: Options = {
  mods: 'https://modsproject.org/', defaults, sources: {}, cutters: [tool('1/32', 0.79)],
  machines: [place('srm-20'), place('laser', { kind: 'laser' })],
  tools: [tool('1/64', 0.396), tool('10mil', 0.254), tool('v40', 0.127, 40), tool('laser', 0.254)],
}
const reach = (more: Partial<Reach>): Reach => ({ layer: 'F.Cu', side: 'top', width: 0.396, total: 5, ok: 5, joined: [], split: [], lost: [], places: [], fits: null, thin: [], limit: 0.4, level: null, ...more })

describe('make', () => {
  it('builds the address of a mods program', () => {
    expect(modsLink('programs/machines/Roland/SRM-20 mill/mill 2D PCB', 'https://modsproject.org')).toBe('https://modsproject.org/?program=programs/machines/Roland/SRM-20+mill/mill+2D+PCB')
    expect(modsAddress(' https://localhost:8081 ')).toBe('https://localhost:8081/')
    for (const bad of ['', 'localhost', 'javascript:alert(1)', 'file:///x', 'https://a/?b=c', 'https://u:p@a/']) expect(modsAddress(bad)).toBeNull()
  })
  it('offers the widest tool that fits every gap', () => {
    expect(cutWidth(options.tools[2]!, 0.1)).toBeCloseTo(0.1998, 4)
    expect(betterTool(options, options.machines[0]!, defaults, [reach({ joined: [['A', 'B']], fits: 0.3 })])?.id).toBe('10mil')
    expect(betterTool(options, options.machines[0]!, defaults, [reach({ joined: [['A', 'B']], fits: 0.21 })])?.id).toBe('v40')
    expect(betterTool(options, options.machines[0]!, defaults, [reach({ joined: [['A', 'B']], fits: 0.1 })])).toBeNull()
    expect(betterTool(options, options.machines[0]!, defaults, [reach({})])).toBeNull()
  })
  it('changes the tool with the kind of machine and drops its speeds', () => {
    const laser = onMachine(options, { ...defaults, feed: 9 }, 'laser')
    expect(laser).toMatchObject({ machine: 'laser', tool: 'laser', feed: null })
    expect(onMachine(options, laser, 'srm-20').tool).toBe('1/64')
  })
  it('names the buttons that mods has', () => {
    expect(pressText(options.machines[0]!, defaults, 'holes')).toBe('press "1/32 drill", then "calculate"')
    expect(pressText(options.machines[0]!, { ...defaults, cutter: '1/16' }, 'outline')).toContain('"1/16 cutout"')
    expect(pressText(options.machines[0]!, { ...defaults, cutter: '1/16' }, 'holes')).toContain('set your tool')
    expect(pressText(place('x', { presets: false }), defaults, 'traces')).toContain('set your tool')
  })
  it('counts what fails', () => {
    expect(headline([reach({}), reach({ ok: 3 })])).toEqual({ good: false, text: '2 of 10 nets do not come out right' })
    expect(headline([reach({})]).good).toBe(true)
    expect([20, 600, 3900].map(minutes)).toEqual(['under 1 min', 'about 10 min', 'about 1 h 5 min'])
  })
  it('keeps how uneven the board is, and takes old settings without it', () => {
    expect(startSetup(options, { ...defaults, uneven: 0.1 }).uneven).toBe(0.1)
    const { copper: _, uneven: __, ...old } = defaults
    expect(startSetup(options, old as Setup)).toMatchObject({ copper: 0.035, uneven: null })
    expect(upper('the copper')).toBe('The copper')
  })
  it('follows the tool along its way', () => {
    const job: Shown = { job: 'traces', side: 'top', width: 0.4, seconds: 1, runs: [[[0, 0, -1], [10, 0, -1]], [[0, 5, -2], [0, 15, -2]]] }
    const way = wayOf(job)
    expect(way).toEqual({ ends: [10, 20], length: 20 })
    expect(placeAt(job, way, 0.25)).toEqual({ run: 0, part: [[0, 0, -1], [5, 0, -1]], at: [5, 0, -1] })
    expect(placeAt(job, way, 0.75).at).toEqual([0, 10, -2])
    expect(placeAt(job, way, 1).at).toEqual([0, 15, -2])
    expect(placeAt({ ...job, runs: [] }, { ends: [], length: 0 }, 1).at).toBeNull()
  })
  it('never takes the thickness of one board to the next', () => {
    expect(startSetup(options, { ...defaults, thickness: 25, passes: 2 })).toMatchObject({ thickness: null, passes: 2 })
    expect(fresh(options, { ...defaults, thickness: 25, machine: 'laser' })).toMatchObject({ thickness: null, machine: 'laser' })
  })
  it('keeps settings, but not what it cannot read', () => {
    expect(readKept('x')).toEqual({})
    expect(readKept('{"mods":"javascript:1"}')).toEqual({})
    expect(startSetup(options, { ...defaults, machine: 'gone' })).toEqual(defaults)
    expect(startSetup(options, { machine: 'srm-20', tool: 'gone', passes: 2 } as Setup)).toEqual({ ...defaults, passes: 2 })
  })
})

describe('handing a picture to mods', () => {
  beforeEach(() => { vi.useFakeTimers() })
  afterEach(() => { vi.useRealTimers() })
  const origin = 'https://modsproject.org'
  const start = () => {
    const heard = new Set<(e: unknown) => void>()
    const page = { addEventListener: (_: string, f: never) => { heard.add(f) }, removeEventListener: (_: string, f: never) => { heard.delete(f) } }
    const other = { closed: false, postMessage: vi.fn() }
    const data = new ArrayBuffer(3)
    return { heard, other, data, how: handOver(other as never, data, origin, page as never, 3000, 1000), say: (e: object) => heard.forEach((f) => f({ source: other, origin, data: 'ready', ...e })) }
  }
  it('sends it again until mods says ready, and only to that site', async () => {
    const t = start()
    vi.advanceTimersByTime(2000)
    expect(t.other.postMessage.mock.calls).toEqual([[{ type: 'png', data: t.data }, origin], [{ type: 'png', data: t.data }, origin]])
    t.say({ origin: 'https://evil.example' })
    t.say({ source: {} })
    t.say({ data: 'other' })
    expect(t.heard.size).toBe(1)
    t.say({})
    expect(await t.how).toBe('ready')
    vi.advanceTimersByTime(5000)
    expect(t.other.postMessage).toHaveBeenCalledTimes(2)
    expect(t.heard.size).toBe(0)
  })
  it('gives up when there is no answer or no window', async () => {
    const a = start()
    vi.advanceTimersByTime(10_000)
    expect(await a.how).toBe('silent')
    const b = start()
    b.other.closed = true
    vi.advanceTimersByTime(1000)
    expect(await b.how).toBe('closed')
  })
})
