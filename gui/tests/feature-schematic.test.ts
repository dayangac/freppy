import { describe, expect, it } from 'vitest'
import type { Design } from '../src/api/types'
import { boundsOfChoice, COLOR, findName, hitSheet, netsOf, proofText, sheetFor } from '../src/features/schematic/lib'
import type { Sheet } from '../src/features/schematic/types'

const sheet: Sheet = {
  width: 100, height: 100, bounds: [0, 0, 100, 100], shapes: [],
  symbols: [{ ref: 'U1', box: [10, 10, 30, 30] }, { ref: 'R1', box: [40, 18, 44, 22] }],
  pins: [{ ref: 'U1', number: '1', at: [32, 20] }, { ref: 'R1', number: '1', at: [38, 20] }, { ref: 'U1', number: '2', at: [8, 20] }],
  marks: [{ net: 'OUT', points: [[32, 20], [38, 20]], box: null }, { net: 'GND', points: [], box: [60, 60, 64, 62] }],
}
const design = {
  parts: [{ ref: 'U1', value: 'X' }, { ref: 'R1', value: '1k' }, { ref: 'out', value: '' }],
  nets: [{ name: 'OUT', nodes: [{ ref: 'U1', pin: '1' }, { ref: 'R1', pin: '1' }] }, { name: '/SDA', nodes: [] }, { name: 'GND', nodes: [] }],
} as unknown as Design
const nets = netsOf(design)
const none = { ref: null, net: null }

describe('schematic', () => {
  it('finds what lies under the pointer', () => {
    expect(hitSheet(sheet, nets, 20, 20, 1)).toEqual({ kind: 'part', ref: 'U1' })
    expect(hitSheet(sheet, nets, 35, 20.4, 1)).toEqual({ kind: 'net', net: 'OUT' })
    expect(hitSheet(sheet, nets, 32.1, 20, 1)).toEqual({ kind: 'pin', ref: 'U1', number: '1', net: 'OUT' })
    expect(hitSheet(sheet, nets, 8, 20, 1)).toMatchObject({ kind: 'pin', net: null })
    expect(hitSheet(sheet, nets, 61, 61, 1)).toEqual({ kind: 'net', net: 'GND' })
    expect(hitSheet(sheet, nets, 90, 90, 1)).toBeNull()
  })
  it('opens the sheet that holds the choice and else stays', () => {
    const sheets = [{ title: 'a', refs: ['U1'], nets: ['GND'] }, { title: 'b', refs: ['R1'], nets: ['GND', 'OUT'] }]
    expect(sheetFor(sheets, 0, { ref: 'R1', net: null })).toBe(1)
    expect(sheetFor(sheets, 1, { ref: null, net: 'GND' })).toBe(1)
    expect(sheetFor(sheets, 1, { ref: 'X9', net: null })).toBe(1)
    expect(sheetFor(sheets, 7, none)).toBe(0)
  })
  it('frames the choice', () => {
    expect(boundsOfChoice(sheet, { ref: 'R1', net: null })).toMatchObject({ x0: 40, x1: 44 })
    expect(boundsOfChoice(sheet, { ref: null, net: 'OUT' })).toMatchObject({ x0: 32, x1: 38 })
    expect(boundsOfChoice(sheet, none)).toBeNull()
  })
  it('understands typed names, exact case first', () => {
    expect(findName(design, 'u1')).toEqual({ ref: 'U1', net: null })
    expect(findName(design, 'OUT')).toEqual({ ref: null, net: 'OUT' })
    expect(findName(design, ' sda ')).toEqual({ ref: null, net: '/SDA' })
    expect(findName(design, 'nope')).toBeNull()
  })
  it('claims a matching board only when there is one', () => {
    const p = { ok: true, pins: 34, problems: [], circuit: [], board: true }
    expect(proofText(p)).toContain('the board matches')
    expect(proofText({ ...p, board: false })).not.toContain('board')
    expect(proofText({ ...p, ok: false })).toContain('fault')
  })
  it('takes every colour from the shared style', () => {
    for (const name of Object.values(COLOR)) expect(name).toMatch(/^--(ink|soft|dim|accent|raised)$/)
  })
})
