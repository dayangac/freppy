const all = {
  generated: 1767000000,
  model: 'claude-sonnet-5-5',
  reruns: 3,
  arms: [
    { name: 'native', recall: { injected: { caught: 2, total: 12 }, real: { caught: 1, total: 5 } }, missed_by_native: { injected: { caught: 0, total: 10 }, real: { caught: 0, total: 4 } }, by_class: { real: { footprint: { caught: 0, total: 2 }, 'support circuit': { caught: 1, total: 3 } }, injected: { 'supply or level': { caught: 0, total: 5 }, polarity: { caught: 0, total: 7 } } }, unconfirmed_per_design: 3.5, confirmed_false_per_design: 0.3, false_positives_per_design: null, cost_usd_per_design: 0, rerun_noise: 0, error: null },
    { name: 'plain', recall: { injected: { caught: 7, total: 12 }, real: { caught: 3, total: 5 } }, missed_by_native: { injected: { caught: 5.3, total: 10 }, real: { caught: 2, total: 4 } }, by_class: { real: { footprint: { caught: 1, total: 2 }, 'support circuit': { caught: 2, total: 3 } }, injected: { 'supply or level': { caught: 3, total: 5 }, polarity: { caught: 4, total: 7 } } }, unconfirmed_per_design: 2.3, confirmed_false_per_design: 0.3, false_positives_per_design: null, cost_usd_per_design: 0.62, rerun_noise: 0.12, error: null },
    { name: 'freppy', recall: { injected: { caught: 10, total: 12 }, real: { caught: 3, total: 5 } }, missed_by_native: { injected: { caught: 8.3, total: 10 }, real: { caught: 2, total: 4 } }, by_class: { real: { footprint: { caught: 2, total: 2 }, 'support circuit': { caught: 1, total: 3 } }, injected: { 'supply or level': { caught: 4, total: 5 }, polarity: { caught: 6, total: 7 } } }, unconfirmed_per_design: 0.7, confirmed_false_per_design: 0.3, false_positives_per_design: null, cost_usd_per_design: 0.88, rerun_noise: 0.06, error: null },
  ],
  freppy_minus_plain: {
    injected_missed_by_native: { difference: 0.3, low: 0.12, high: 0.49, better: 5, worse: 1, items: 10, clusters: 6 },
    real_missed_by_native: { difference: 0, low: -0.33, high: 0.3, better: 1, worse: 1, items: 4, clusters: 4 },
  },
  awaiting_review: 14,
  failed_runs: 0,
  cases: { real: { dev: 4, heldout: 0, faults: 5 }, injected: { dev: 6, heldout: 0, faults: 12 }, clean: { dev: 3, heldout: 0, faults: 0 } },
  faults: [
    { id: 'i1', design: 'vibration-node', kind: 'injected', split: 'dev', title: 'Regulator enable left floating', caught: { native: 1, plain: 1, freppy: 1 } },
    { id: 'i2', design: 'vibration-node', kind: 'injected', split: 'dev', title: 'Pull-ups moved to the battery rail', caught: { native: 0, plain: 0.67, freppy: 1 } },
    { id: 'i3', design: 'usb-c-breakout', kind: 'injected', split: 'dev', title: 'CC pins share one resistor', caught: { native: 0, plain: 1, freppy: 1 } },
    { id: 'r1', design: 'backplane', kind: 'real', split: 'dev', title: 'Footprint pin order does not match the datasheet', caught: { native: 0, plain: 0.33, freppy: 0 } },
    { id: 'r2', design: 'backplane', kind: 'real', split: 'dev', title: 'Reset line has no pull-up', caught: { native: 0, plain: 1, freppy: 1 } },
  ],
}

const { arms, freppy_minus_plain, awaiting_review, cases } = all
export const summary = { ...all, splits: { dev: { arms: [...arms, { ...arms[2]!, name: 'freppy-low', cost_usd_per_design: 0.24 }], freppy_minus_plain, awaiting_review, cases } } }
