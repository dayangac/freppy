import type { Cite, EditOp, Finding, Location, PartFacts } from '../api/types'

const cite = (part: string, page: number, quote: string): Cite => ({ source: `https://example.com/datasheets/${part}.pdf`, page, quote })
const at = (ref: string | null, pin: string | null = null, net: string | null = null, x: number | null = null, y: number | null = null): Location => ({ ref, pin, net, x, y })
const edit = (op: EditOp['op'], ref: string, rest: Partial<EditOp> = {}): EditOp => ({ op, ref, pin: null, net: null, value: null, footprint: null, part: null, ...rest })
const finding = (f: Pick<Finding, 'id' | 'rule' | 'severity' | 'title' | 'detail' | 'locations'> & Partial<Finding>): Finding => ({
  evidence: [], confidence: 1, origin: 'check', status: 'open', verdict: '', proof: 'code', is_gap: false, fix: null, ...f,
})

export const native: Finding[] = [
  finding({
    id: 'N1', rule: 'drc_silk_over_copper', severity: 'warning', origin: 'native',
    title: 'Silkscreen overlaps the solder mask opening of D1',
    detail: 'The fab clips silkscreen at the mask opening, so the polarity mark on D1 may not print. The LED can then be fitted backwards by hand.',
    locations: [at('D1', '2', null, 105.2, 95.6)],
  }),
]

export const checks: Finding[] = [
  finding({
    id: 'C1', rule: 'floating-enable', severity: 'error',
    title: 'Regulator U2 may never switch on because EN is not connected',
    detail: 'EN (pin 3) has no net. With no pull-up inside the part, the pin drifts near its threshold. The 3V3 rail can stay off, or drop out when someone touches the board.',
    locations: [at('U2', '3')],
    evidence: [cite('LR3301-3.3', 4, 'EN has no internal pull-up and must not be left floating. Connect EN to VIN for always-on operation.')],
    fix: { summary: 'Tie EN to VBAT, the regulator input, so it is always on.', edits: [edit('connect', 'U2', { pin: '3', net: 'VBAT' })] },
  }),
  finding({
    id: 'C2', rule: 'output-capacitor-range', severity: 'warning',
    title: 'Output capacitor C2 is below the minimum for U2',
    detail: 'C2 is 1 uF on the 3V3 rail. The regulator needs at least 2.2 uF after DC bias loss, or its output can oscillate under load steps.',
    locations: [at('C2', '1', '3V3'), at('U2', '5', '3V3')],
    evidence: [cite('LR3301-3.3', 11, 'A ceramic output capacitor with an effective capacitance of 2.2 uF or more is required for stability.')],
    fix: { summary: 'Raise C2 to 2.2 uF.', edits: [edit('set_value', 'C2', { value: '2.2uF' })] },
  }),
  finding({
    id: 'C3', rule: 'missing-decoupling', severity: 'warning',
    title: 'Accelerometer U3 has no decoupling capacitor',
    detail: 'No capacitor sits between VDD and GND near U3. Supply noise from the RS-485 driver couples into the acceleration readings.',
    locations: [at('U3', '1', '3V3'), at('U3', '4', 'GND')],
    evidence: [cite('AX3120', 14, 'Place a 100 nF ceramic capacitor as close as possible to VDD.')],
    fix: {
      summary: 'Add C9, 100 nF, from 3V3 to GND at U3.',
      edits: [edit('add_part', 'C9', {
        part: {
          ref: 'C9', value: '100nF', mpn: null, lib_id: null, footprint: 'Capacitor_SMD:C_0603_1608Metric', datasheet: null, dnp: false, placement: null, fields: {},
          pins: [{ number: '1', name: '', etype: 'passive', net: '3V3' }, { number: '2', name: '', etype: 'passive', net: 'GND' }],
        },
      })],
    },
  }),
  finding({
    id: 'C4', rule: 'gpio-led-current', severity: 'info',
    title: 'LED D1 draws about 4 mA from a processor pin',
    detail: 'PA1 can drive this directly. It is listed because the board runs from a battery and the LED adds to the sleep budget if firmware leaves it on.',
    locations: [at('D1', '1', 'LED_R'), at('R4', '1', 'LED_A'), at('U1', '2', 'LED_A')],
  }),
]

export const review: Finding[] = [
  finding({
    id: 'R1', rule: 'review:abs-max', severity: 'error', origin: 'review', proof: 'datasheet', confidence: 0.94,
    title: 'I2C pull-ups put battery voltage on a 3.3 V sensor',
    detail: 'R2 and R3 pull SDA and SCL up to VBAT, which reaches 4.2 V on a full cell. U3 runs from 3V3 and tolerates only 0.3 V above it. The sensor can be damaged the first time the battery is charged.',
    locations: [at('R2', '2', 'VBAT'), at('R3', '2', 'VBAT'), at('U3', '2', 'SDA'), at('U3', '3', 'SCL')],
    evidence: [
      cite('AX3120', 7, 'Voltage on SDA, SCL with respect to GND: -0.3 V to VDDIO + 0.3 V'),
      cite('MC32L0K6', 38, 'PB3 and PB4 are not 5 V tolerant. Input voltage must not exceed VDDIO + 0.3 V.'),
    ],
    fix: { summary: 'Move both pull-ups from VBAT to 3V3.', edits: [edit('connect', 'R2', { pin: '2', net: '3V3' }), edit('connect', 'R3', { pin: '2', net: '3V3' })] },
  }),
  finding({
    id: 'R2', rule: 'review:reverse-polarity', severity: 'error', origin: 'review', proof: 'model', confidence: 0.86,
    title: 'Q1 does not protect against a reversed battery',
    detail: 'The source of Q1 faces the battery and its drain faces the load. With the battery reversed, the body diode conducts and passes the negative voltage straight to U2.',
    locations: [at('Q1', '2', 'VBAT_IN'), at('Q1', '3', 'VBAT')],
    evidence: [cite('PM2301', 2, 'The intrinsic body diode conducts from drain to source.')],
    fix: { summary: 'Swap drain and source so the body diode blocks a reversed battery.', edits: [edit('connect', 'Q1', { pin: '2', net: 'VBAT' }), edit('connect', 'Q1', { pin: '3', net: 'VBAT_IN' })] },
  }),
  finding({
    id: 'R3', rule: 'review:bus-bias', severity: 'warning', origin: 'review', proof: 'model', confidence: 0.58,
    title: 'RS-485 bus has no idle bias',
    detail: 'When no node drives the bus, A and B sit at the same voltage and U4 may report false start bits. This matters only if no other node on the cable supplies the bias.',
    locations: [at('U4', '6', 'RS485_A'), at('U4', '7', 'RS485_B'), at('R5', '1', 'RS485_A')],
    evidence: [cite('RT3485', 9, 'The receiver output is undefined for differential inputs between -200 mV and +200 mV.')],
  }),
]

export const refuted: Finding = finding({
  id: 'R4', rule: 'review:reset-pull-up', severity: 'warning', origin: 'review', proof: 'model', confidence: 0.4,
  title: 'Processor reset pin has no pull-up',
  detail: 'NRST has no external resistor, so noise could reset the board.',
  verdict: 'The datasheet states that NRST has a permanent internal pull-up.',
  locations: [at('U1', '7', 'NRST')],
  evidence: [cite('MC32L0K6', 52, 'NRST: permanent weak internal pull-up, 25 to 55 kOhm')],
})

export const secondTry: Record<string, Finding['fix']> = {
  C2: { summary: 'Raise C2 to 4.7 uF, which keeps 3.1 uF at 3.3 V bias.', edits: [edit('set_value', 'C2', { value: '4.7uF' })] },
}

export const usbFinding = finding({
  id: 'C1', rule: 'usb-c-cc-resistors', severity: 'error',
  title: 'Both USB-C CC pins share one resistor',
  detail: 'CC1 and CC2 are tied together into R1. An e-marked cable presents its own resistor on the other CC pin, so the charger sees the wrong value and supplies no power.',
  locations: [at('J1', 'A5', 'CC'), at('J1', 'B5', 'CC'), at('R1', '1', 'CC')],
  fix: {
    summary: 'Give CC2 its own 5.1k resistor to ground.',
    edits: [
      edit('connect', 'J1', { pin: 'B5', net: 'CC2' }),
      edit('add_part', 'R2', {
        part: { ref: 'R2', value: '5.1k', mpn: null, lib_id: null, footprint: 'res0603', datasheet: null, dnp: false, placement: null, fields: {}, pins: [{ number: '1', name: '', etype: 'passive', net: 'CC2' }, { number: '2', name: '', etype: 'passive', net: 'GND' }] },
      }),
    ],
  },
})

const lim = (parameter: string, pin: string | null, min: number | null, max: number | null, unit: string, kind: 'absolute' | 'recommended', c: Cite) => ({ parameter, pin, min, typ: null, max, unit, kind, cite: c })
export const facts: Record<string, PartFacts> = {
  U2: {
    mpn: 'LR3301-3.3', package: 'SOT-23-5', source: 'https://example.com/datasheets/LR3301-3.3.pdf', pins: [],
    limits: [
      lim('Input voltage', '1', 2.5, 6, 'V', 'recommended', cite('LR3301-3.3', 5, 'VIN 2.5 V to 6 V')),
      lim('Effective output capacitance', '5', 2.2, 22, 'uF', 'recommended', cite('LR3301-3.3', 11, 'COUT 2.2 uF to 22 uF')),
    ],
    requirements: [{ number: '3', name: 'EN', function: 'Enable', direction: 'input', alternates: [], requirement: 'Must not float', cite: cite('LR3301-3.3', 4, 'must not be left floating') }],
  },
  U3: {
    mpn: 'AX3120', package: 'SOIC-8', source: 'https://example.com/datasheets/AX3120.pdf', pins: [],
    limits: [
      lim('Supply voltage VDD', '1', 1.8, 3.6, 'V', 'recommended', cite('AX3120', 7, 'VDD 1.8 V to 3.6 V')),
      lim('Voltage on SDA', '2', -0.3, 3.6, 'V', 'absolute', cite('AX3120', 7, 'VDDIO + 0.3 V')),
      lim('Voltage on SCL', '3', -0.3, 3.6, 'V', 'absolute', cite('AX3120', 7, 'VDDIO + 0.3 V')),
    ],
    requirements: [],
  },
}

export const unchecked = { unchecked_parts: ['U4'], not_checked: ['U4 (RT3485): not read, because this was not a deep check'] }
export const allUnchecked = {
  unchecked_parts: ['U1', 'U2', 'U3', 'U4', 'Q1'],
  not_checked: ['U1 (MC32L0K6), U2 (LR3301-3.3), U3 (AX3120), U4 (RT3485), Q1 (PM2301): not read, because this was not a deep check', 'Names from a design are shown as text: <b>U9</b>'],
}
