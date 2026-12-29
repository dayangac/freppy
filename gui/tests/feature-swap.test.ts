import { describe, expect, it } from 'vitest'
import { ANSWER, askOf, NONE, pinName, pinResult, rowLabel, startRef, trackText, underTitle, whereToSay } from '../src/features/swap/lib'
import type { Reason, Result, Row } from '../src/features/swap/types'

const row = (ref: string, value = ''): Row => ({ ref, value, footprint: '', pins: 2, kind: 'R' })
const reason: Reason = { state: 'open', text: '', pin: '', net: null, refs: [], ask: '25V', ask_old: false }

describe('swap a part', () => {
  it('starts with the part chosen on another tab', () => {
    expect(startRef([row('R1'), row('C2')], 'C2')).toBe('C2')
    expect(startRef([row('R1'), row('C2')], 'X9')).toBe('R1')
    expect(startRef([], 'R1')).toBe('')
  })
  it('sends only what was filled in, and nothing without a new part', () => {
    expect(askOf(NONE)).toBeNull()
    expect(askOf({ ...NONE, ref: 'C1' })).toBeNull()
    expect(askOf({ ...NONE, ref: 'C1', value: '   ' })).toBeNull()
    expect(askOf({ ...NONE, ref: 'C1', old_facts: '16V' })).toBeNull()
    expect(askOf({ ...NONE, ref: 'C1', value: ' 10u 25V ', old_facts: '16V' })).toEqual({ ref: 'C1', value: '10u 25V', old_facts: '16V' })
  })
  it('promises no fit', () => {
    expect(ANSWER.yes).toBe('No fault found')
    expect(underTitle({ headline: 'No fault found.' } as Result)).toBe('')
    expect(underTitle({ headline: 'The value is another one.' } as Result)).toBe('The value is another one.')
  })
  it('gives a reason for each pin', () => {
    const pin = { number: '1', name: 'GND', old: '2', old_name: 'VSS', net: 'GND', why: 'does the job of pin 2 (VSS)' }
    expect(pinResult({ ...pin, state: 'yes' })).toBe('does the job of pin 2 (VSS)')
    expect(pinResult({ ...pin, state: 'no' })).toBe('wrong')
    expect(pinResult({ ...pin, state: 'unknown' })).toBe('not known')
    expect(pinName('1', '')).toBe('1')
    expect(pinName('', '')).toBe('')
  })
  it('says where a missing rating belongs', () => {
    expect(whereToSay(reason)).toBe('State it under "Ratings of the new part", such as 25V')
    expect(whereToSay({ ...reason, ask_old: true })).toContain('old part')
    expect(whereToSay({ ...reason, ask: '' })).toBe('')
  })
  it('says what happens to the tracks', () => {
    expect(trackText(null)).toBe('')
    expect(trackText(true)).toContain('stay')
    expect(trackText(false)).toContain('laid again')
    expect(rowLabel(row('R1', '10k'))).toBe('R1 10k')
  })
})
