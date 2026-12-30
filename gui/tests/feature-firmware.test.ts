import { describe, expect, it } from 'vitest'
import { ANSWER, askOf, chipPin, codeName, inOrder, inside, place, startPath, toShow, wayText } from '../src/features/firmware/lib'
import type { Reason, Result, Row } from '../src/features/firmware/types'

const row: Row = { name: 'LED_PIN', raw: '13', code: 'PB5', number: '17', net: 'LED', on: [], direction: 'output', role: '', file: 'a.ino', line: 3, state: 'yes', why: '' }
const reason = (state: Reason['state'], text: string): Reason => ({ state, text, pin: '', net: null, refs: [], file: '', line: 0 })

describe('firmware against the board', () => {
  it('starts by itself only if there is one project', () => {
    expect(startPath([])).toBe('')
    expect(startPath([{ path: 'fw', kind: 'Arduino' }])).toBe('fw')
    expect(startPath([{ path: 'a', kind: 'Arduino' }, { path: 'b', kind: 'Arduino' }])).toBe('')
  })
  it('sends only what was filled in', () => {
    expect(askOf({ path: ' ', ref: '', board: 'uno' })).toBeNull()
    expect(askOf({ path: ' fw ', ref: '', board: ' ' })).toEqual({ path: 'fw' })
    expect(askOf({ path: 'fw', ref: 'U1', board: 'uno' })).toEqual({ path: 'fw', ref: 'U1', board: 'uno' })
  })
  it('keeps the number of the code apart from the pin of the chip', () => {
    expect(codeName(row)).toBe('LED_PIN = 13')
    expect(codeName({ ...row, name: '' })).toBe('13')
    expect(chipPin(row)).toBe('PB5, pin 17')
    expect(chipPin({ ...row, number: '', code: '' })).toBe('not known')
  })
  it('names the line and the use', () => {
    expect(place(row)).toBe('a.ino:3')
    expect(place({ file: 'a.ino', line: 0 })).toBe('a.ino')
    expect(place({ file: '', line: 0 })).toBe('')
    expect(wayText({ ...row, role: 'SDA' })).toBe('SDA')
    expect(wayText({ ...row, direction: 'both' })).toBe('both ways')
  })
  it('shows faults first and says nothing twice', () => {
    expect(inOrder([row, { ...row, state: 'unknown' }, { ...row, state: 'no' }]).map((r) => r.state)).toEqual(['no', 'unknown', 'yes'])
    const r = { headline: 'first', reasons: [reason('bad', 'first'), reason('open', 'second'), reason('good', 'fine')] } as unknown as Result
    expect(toShow(r).map((x) => x.text)).toEqual(['second'])
  })
  it('promises nothing', () => expect(ANSWER.yes).toBe('No fault found'))
  it('opens a program inside its folder', () => {
    expect(inside('fw', 'sender')).toBe('fw/sender')
    expect(inside('fw', 'fw/sender')).toBe('fw/sender')
    expect(inside('.', 'sender')).toBe('sender')
  })
})
