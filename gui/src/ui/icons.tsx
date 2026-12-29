const PATHS = {
  side: 'M2.5 3.5h11v9h-11zM6 3.5v9',
  panel: 'M2.5 3.5h11v9h-11zM9 3.5v9',
  plus: 'M8 3v10M3 8h10',
  search: 'M7 11.5a4.5 4.5 0 1 0 0-9 4.5 4.5 0 0 0 0 9zM10.4 10.4l3.1 3.1',
  clip: 'M12.8 7.4l-5 5a3 3 0 0 1-4.3-4.3l5.3-5.2a2 2 0 0 1 2.9 2.8l-5.2 5.2a1 1 0 0 1-1.5-1.4l4.7-4.7',
  send: 'M8 13V3.5M4 7.3l4-4 4 4',
  close: 'M4 4l8 8M12 4l-8 8',
  gear: 'M2.5 5h6M12 5h1.5M2.5 11H4M7.5 11h6M10.2 6.7a1.7 1.7 0 1 0 0-3.4 1.7 1.7 0 0 0 0 3.4zM5.8 12.7a1.7 1.7 0 1 0 0-3.4 1.7 1.7 0 0 0 0 3.4z',
  pin: 'M5.5 2.5h5M6.3 2.5v4.2L4 9.3h8L9.7 6.7V2.5M8 9.3v4.2',
  down: 'M4.5 6.2L8 9.8l3.5-3.6',
  right: 'M6.2 4.5L9.8 8l-3.6 3.5',
  back: 'M9.5 3.5L5 8l4.5 4.5',
  save: 'M8 2.5v7.5M4.8 7L8 10.2 11.2 7M3 13h10',
  undo: 'M5.5 3.5L2.5 6.5l3 3M2.5 6.5h7a3.5 3.5 0 0 1 0 7H6',
  redo: 'M10.5 3.5l3 3-3 3M13.5 6.5h-7a3.5 3.5 0 0 0 0 7H10',
  trash: 'M3 4.5h10M6.5 4.5V3h3v1.5M4.3 4.5l.6 8.5h6.2l.6-8.5',
} as const
export type IconName = keyof typeof PATHS | 'stop'

export const Icon = ({ name, size = 16 }: { name: IconName; size?: number }) => (
  <svg className="icon" viewBox="0 0 16 16" width={size} height={size} aria-hidden="true">
    {name === 'stop' ? <rect x="4" y="4" width="8" height="8" rx="1" className="solid" /> : <path d={PATHS[name]} />}
  </svg>
)
