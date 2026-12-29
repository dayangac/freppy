import type { Design, Fix } from '../api/types'

export interface PinChange { ref: string; pin: string; name: string; before: string | null; after: string | null }
export interface PartChange { ref: string; field: 'part' | 'value' | 'footprint'; before: string | null; after: string | null }
export interface NetChange { net: string; added: string[]; removed: string[]; before: number; after: number; state: 'new' | 'gone' | 'changed' }
export interface FixDiff { pins: PinChange[]; parts: PartChange[]; nets: NetChange[]; problems: string[] }

interface Shadow { value: string; footprint: string | null; pins: Map<string, { name: string; net: string | null }> }

const describe = (p: Shadow) => [p.value, p.footprint?.split(':').pop()].filter(Boolean).join(', ') || 'part'

function shadowOf(d: Design): Map<string, Shadow> {
  return new Map(
    d.parts.map((p) => [
      p.ref,
      { value: p.value, footprint: p.footprint, pins: new Map(p.pins.map((n) => [n.number, { name: n.name, net: n.net }])) },
    ]),
  )
}

function members(parts: Map<string, Shadow>): Map<string, Set<string>> {
  const nets = new Map<string, Set<string>>()
  for (const [ref, part] of parts)
    for (const [num, pin] of part.pins)
      if (pin.net) nets.set(pin.net, (nets.get(pin.net) ?? new Set()).add(`${ref}.${num}`))
  return nets
}

export function diffFix(design: Design, fix: Fix): FixDiff {
  const before = shadowOf(design)
  const after = shadowOf(design)
  const problems: string[] = []

  for (const e of fix.edits) {
    if (e.op === 'add_part') {
      if (after.has(e.ref)) problems.push(`${e.ref} already exists`)
      const p = e.part
      after.set(e.ref, {
        value: p?.value ?? e.value ?? '',
        footprint: p?.footprint ?? e.footprint ?? null,
        pins: new Map((p?.pins ?? []).map((n) => [n.number, { name: n.name, net: n.net }])),
      })
      continue
    }
    const part = after.get(e.ref)
    if (!part) {
      problems.push(`${e.ref} is not in this design`)
      continue
    }
    if (e.op === 'remove_part') after.delete(e.ref)
    else if (e.op === 'set_value') part.value = e.value ?? ''
    else if (e.op === 'set_footprint') part.footprint = e.footprint
    else {
      const pin = e.pin === null ? undefined : part.pins.get(e.pin)
      if (!pin) problems.push(`${e.ref} has no pin ${e.pin ?? '(missing)'}`)
      else pin.net = e.op === 'connect' ? e.net : null
    }
  }

  const pins: PinChange[] = []
  const parts: PartChange[] = []
  for (const ref of new Set([...before.keys(), ...after.keys()])) {
    const a = before.get(ref)
    const b = after.get(ref)
    if (!a || !b) parts.push({ ref, field: 'part', before: a ? describe(a) : null, after: b ? describe(b) : null })
    else {
      if (a.value !== b.value) parts.push({ ref, field: 'value', before: a.value || null, after: b.value || null })
      if (a.footprint !== b.footprint) parts.push({ ref, field: 'footprint', before: a.footprint, after: b.footprint })
    }
    for (const num of new Set([...(a?.pins.keys() ?? []), ...(b?.pins.keys() ?? [])])) {
      const x = a?.pins.get(num)
      const y = b?.pins.get(num)
      if ((x?.net ?? null) !== (y?.net ?? null))
        pins.push({ ref, pin: num, name: y?.name || x?.name || '', before: x?.net ?? null, after: y?.net ?? null })
    }
  }

  const na = members(before)
  const nb = members(after)
  const nets: NetChange[] = []
  for (const net of new Set([...na.keys(), ...nb.keys()])) {
    const a = na.get(net) ?? new Set<string>()
    const b = nb.get(net) ?? new Set<string>()
    const added = [...b].filter((n) => !a.has(n))
    const removed = [...a].filter((n) => !b.has(n))
    if (added.length || removed.length)
      nets.push({ net, added, removed, before: a.size, after: b.size, state: a.size === 0 ? 'new' : b.size === 0 ? 'gone' : 'changed' })
  }
  return { pins, parts, nets, problems }
}
