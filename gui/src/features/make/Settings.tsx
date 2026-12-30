import { NumberField, Select, Toolbar } from '../../ui/kit'
import { cutWidth, fresh, onMachine, toolsFor } from './lib'
import type { Options, Setup, Tool, Used } from './types'

const OWN: Tool = { name: 'Own tool', kind: 'flat', diameter: 0.3, angle: 0, source: '' }

function OwnTool({ tool, onChange, vbit, cutter }: { tool: Tool; onChange: (t: Tool) => void; vbit?: boolean; cutter?: boolean }) {
  return (
    <>
      <NumberField label={tool.kind === 'vbit' ? 'Tip' : 'Width'} unit="mm" min={0.05} max={6.35} step={0.05} value={tool.diameter} onChange={(diameter) => onChange({ ...tool, diameter })} />
      {cutter && <NumberField label="Cutting length" unit="mm" min={0.1} max={50} step={0.5} value={tool.length ?? 3 * tool.diameter} onChange={(length) => onChange({ ...tool, length })} />}
      {vbit && <NumberField label="Tip angle" unit="°" min={0} max={160} step={5} value={tool.angle} onChange={(angle) => { if (!angle || angle >= 5) onChange({ ...tool, angle, kind: angle ? 'vbit' : 'flat' }) }} />}
    </>
  )
}

export function Settings({ options, setup, used, thickness, onChange }: { options: Options; setup: Setup; used?: Used; thickness: number; onChange: (s: Setup) => void }) {
  const place = options.machines.find((m) => m.id === setup.machine)!
  const mill = place.kind === 'mill'
  const set = (patch: Partial<Setup>) => onChange({ ...setup, ...patch })
  const pick = (key: 'tool' | 'cutter', id: string) => set({ [key]: id === 'own' ? { ...OWN, diameter: key === 'tool' ? 0.3 : 0.8 } : id })
  const tool = typeof setup.tool === 'string' ? options.tools.find((t) => t.id === setup.tool)! : setup.tool
  const cutter = typeof setup.cutter === 'string' ? options.cutters.find((t) => t.id === setup.cutter)! : setup.cutter
  // No limits here: the server knows them for each tool and says them when it refuses.
  const num = (label: string, key: 'passes' | 'depth' | 'copper' | 'uneven' | 'bite' | 'tabs' | 'hole_step' | 'cut_step' | 'thickness' | 'dpi' | 'feed' | 'plunge' | 'spindle', unit: string | undefined, step: number, start = 0) => {
    const whole = key === 'passes' || key === 'tabs' || key === 'dpi' || key === 'spindle'
    return <NumberField label={label} unit={unit} step={step} value={setup[key] ?? start} onChange={(v) => set({ [key]: whole ? Math.round(v) : v })} />
  }
  return (
    <div className="make-top">
      <Toolbar label="Machine and tools">
        <Select label="Machine" value={setup.machine} options={options.machines.map((m) => [m.id, m.title] as const)} onPick={(id) => onChange(onMachine(options, setup, id))} />
        <Select label={mill ? 'Trace tool' : 'Beam'} value={typeof setup.tool === 'string' ? setup.tool : 'own'} options={[...toolsFor(options, place).map((t) => [t.id, t.name] as const), ['own', 'Own size']]} onPick={(id) => pick('tool', id)} />
        {typeof setup.tool !== 'string' && <OwnTool tool={setup.tool} vbit={mill} onChange={(t) => set({ tool: t })} />}
        {mill && <Select label="Cutter" value={typeof setup.cutter === 'string' ? setup.cutter : 'own'} options={[...options.cutters.map((t) => [t.id, t.name] as const), ['own', 'Own size']]} onPick={(id) => pick('cutter', id)} />}
        {mill && typeof setup.cutter !== 'string' && <OwnTool tool={setup.cutter} cutter onChange={(t) => set({ cutter: t })} />}
      </Toolbar>
      <details className="make-more">
        <summary>Depths and speeds</summary>
        <div className="kit-bar">
          {mill && num('Board thickness', 'thickness', 'mm', 0.1, used?.thickness ?? thickness)}
          {mill && num('Trace depth', 'depth', 'mm', 0.01)}
          {mill && tool.kind === 'vbit' && <span className="dim">cuts {cutWidth(tool, setup.depth).toFixed(3)} mm wide</span>}
          {mill && num('Copper', 'copper', 'mm', 0.005)}
          {mill && num('Height may vary by', 'uneven', 'mm', 0.01)}
          {num('Cut into tracks', 'bite', 'mm', 0.01)}
          {place.writes && num('Passes', 'passes', undefined, 1)}
          {place.writes && num('Hole step', 'hole_step', 'mm', 0.05, used?.hole_step ?? Math.min(0.254, 0.325 * cutter.diameter))}
          {place.writes && num('Outline step', 'cut_step', 'mm', 0.05, used?.cut_step ?? Math.min(0.6096, 0.77 * cutter.diameter))}
          {place.writes && num('Tabs', 'tabs', undefined, 1)}
          {place.writes && num('Feed', 'feed', 'mm/s', 0.5, used?.feed ?? place.feed)}
          {place.writes && num('Plunge', 'plunge', 'mm/s', 0.5, used?.plunge ?? place.plunge)}
          {place.writes === 'gcode' && num('Spindle', 'spindle', 'rpm', 500, place.spindle)}
          {num('Picture', 'dpi', 'dpi', 100)}
          <button type="button" onClick={() => onChange(fresh(options, setup))}>Starting values</button>
        </div>
      </details>
    </div>
  )
}
