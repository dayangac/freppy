export const MAC = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform)

const MAC_KEYS: Record<string, string> = { mod: '\u2318', shift: '\u21e7', alt: '\u2325', enter: '\u21a9', esc: 'esc', up: '\u2191', down: '\u2193', left: '\u2190', right: '\u2192' }
const PC_KEYS: Record<string, string> = { ...MAC_KEYS, mod: 'Ctrl', shift: 'Shift', alt: 'Alt', enter: 'Enter', esc: 'Esc' }

// `mod+shift+o` as the keys are printed on this computer.
export function keyText(combo: string, mac = MAC): string {
  const names = (combo === '+' ? ['+'] : combo.split('+')).map((k) => (mac ? MAC_KEYS : PC_KEYS)[k] ?? k.toUpperCase())
  return names.join(mac ? '' : ' ')
}

export const isTyping = (t: EventTarget | null) => t instanceof HTMLElement && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))
