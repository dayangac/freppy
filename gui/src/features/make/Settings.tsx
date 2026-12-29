import { NumberField, Select, Toolbar } from '../../ui/kit'
import { cutWidth, onMachine, toolsFor } from './lib'
import type { Options, Setup, Tool } from './types'

const OWN: Tool = { name: 'Own tool', kind: 'flat', diameter: 0.3, angle: 0, source: '' }

function OwnTool({ tool, onChange, vbit }: { tool: Tool; onChange: (t: Tool) => void; vbit?: boolean }) {
  return (
    <>
      <NumberField label={tool.kind === 'vbit' ? 'Tip' : 'Width'} unit="mm" min={0.05} max={6} step={0.05} value={tool.diameter} onChange={(diameter) => onChange({ ...tool, diameter })} />
      {vbit && <NumberField label="Tip angle" unit="°" min={0} max={160} step={5} value={tool.angle} onChange={(angle) => { if (!angle || angle >= 5) onChange({ ...tool, angle, kind: angle ? 'vbit' : 'flat' }) }} />}
    </>
  )
}

export function Settings({ options, setup, onChange }: { options: Options; setup: Setup; onChange: (s: Setup) => void }) {
  const place = options.machines.find((m) => m.id === setup.machine)!
  const mill = place.kind === 'mill'
  const set = (patch: Partial<Setup>) => onChange({ ...setup, ...patch })
  const pick = (key: 'tool' | 'cutter', id: string) => set({ [key]: id === 'own' ? { ...OWN, diameter: key === 'tool' ? 0.3 : 0.8 } : id })
  const tool = typeof setup.tool === 'string' ? options.tools.find((t) => t.id === setup.tool)! : setup.tool
  const num = (label: string, key: 'passes' | 'depth' | 'bite' | 'tabs' | 'hole_step' | 'cut_step' | 'dpi', unit: string | undefined, min: number, max: number, step: number) => {
    const whole = key === 'passes' || key === 'tabs' || key === 'dpi'
    return <NumberField label={label} unit={unit} min={min} max={max} step={step} value={setup[key]} onChange={(v) => set({ [key]: whole ? Math.round(v) : v })} />
  }
  return (
    <div className="make-top">
      <Toolbar label="Machine and tools">
        <Select label="Machine" value={setup.machine} options={options.machines.map((m) => [m.id, m.title] as const)} onPick={(id) => onChange(onMachine(options, setup, id))} />
        <Select label={mill ? 'Trace tool' : 'Beam'} value={typeof setup.tool === 'string' ? setup.tool : 'own'} options={[...toolsFor(options, place).map((t) => [t.id, t.name] as const), ['own', 'Own size']]} onPick={(id) => pick('tool', id)} />
        {typeof setup.tool !== 'string' && <OwnTool tool={setup.tool} vbit={mill} onChange={(t) => set({ tool: t })} />}
        {mill && <Select label="Cutter" value={typeof setup.cutter === 'string' ? setup.cutter : 'own'} options={[...options.cutters.map((t) => [t.id, t.name] as const), ['own', 'Own size']]} onPick={(id) => pick('cutter', id)} />}
        {mill && typeof setup.cutter !== 'string' && <OwnTool tool={setup.cutter} onChange={(t) => set({ cutter: t })} />}
      </Toolbar>
      <details className="make-more">
        <summary>Depths and speeds</summary>
        <div className="kit-bar">
          {mill && num('Trace depth', 'depth', 'mm', 0.01, 1, 0.01)}
          {mill && tool.kind === 'vbit' && <span className="dim">cuts {cutWidth(tool, setup.depth).toFixed(3)} mm wide</span>}
          {num('Cut into tracks', 'bite', 'mm', 0, 0.2, 0.01)}
          {place.writes && num('Passes', 'passes', undefined, 1, 20, 1)}
          {place.writes && num('Hole step', 'hole_step', 'mm', 0.05, 3, 0.05)}
          {place.writes && num('Outline step', 'cut_step', 'mm', 0.05, 3, 0.05)}
          {place.writes && num('Tabs', 'tabs', undefined, 0, 20, 1)}
          {place.writes && <NumberField label="Feed" unit="mm/s" min={0.1} max={100} step={0.5} value={setup.feed ?? place.feed} onChange={(feed) => set({ feed })} />}
          {place.writes && <NumberField label="Plunge" unit="mm/s" min={0.1} max={100} step={0.5} value={setup.plunge ?? place.plunge} onChange={(plunge) => set({ plunge })} />}
          {place.writes === 'gcode' && <NumberField label="Spindle" unit="rpm" min={0} max={60000} step={500} value={setup.spindle ?? place.spindle} onChange={(v) => set({ spindle: Math.round(v) })} />}
          {num('Picture', 'dpi', 'dpi', 100, 4000, 100)}
          <button type="button" onClick={() => onChange(onMachine(options, options.defaults, setup.machine))}>Starting values</button>
        </div>
      </details>
    </div>
  )
}
