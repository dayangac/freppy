import type { FindingStatus, Severity } from '../api/types'
import type { StageState } from '../lib/run-state'
import { SEVERITY_LABEL, STATUS_LABEL } from '../lib/text'

export function SeverityMark({ severity, label = false }: { severity: Severity; label?: boolean }) {
  return (
    <span className={`mark sev-${severity}`}>
      <svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">
        {severity === 'error' && <rect x="3" y="3" width="10" height="10" transform="rotate(45 8 8)" />}
        {severity === 'warning' && <path d="M8 2.5l6 11H2z" />}
        {severity === 'info' && <circle cx="8" cy="8" r="4.5" />}
      </svg>
      <span className={label ? undefined : 'sr'}>{SEVERITY_LABEL[severity]}</span>
    </span>
  )
}

export const GapMark = () => (
  <span className="mark gap">
    <svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true"><path d="M3 8h10" /></svg>
    <span className="sr">Not checked</span>
  </span>
)

export function StatusTag({ status, pending, gap }: { status: FindingStatus; pending?: boolean; gap?: boolean }) {
  if (gap && status === 'open') return <span className="tag">Not checked</span>
  if (pending) return <span className="tag needs">Needs you</span>
  return <span className={`tag tag-${status}`}>{STATUS_LABEL[status]}</span>
}

export function StepMark({ state }: { state: StageState }) {
  return (
    <svg className={`step-mark sm-${state}`} viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">
      {(state === 'running' || state === 'waiting') && <circle className="dot" cx="8" cy="8" r="4.5" />}
      {state === 'passed' && <path d="M3 8.6l3.3 3.4L13 4.6" />}
      {(state === 'error' || state === 'failed') && <path d="M4 4l8 8M12 4l-8 8" />}
      {(state === 'cancelled' || state === 'skipped') && <path d="M4 8h8" />}
      {state === 'stale' && <circle cx="8" cy="8" r="4.2" />}
      {state === 'idle' && <circle cx="8" cy="8" r="1.2" />}
    </svg>
  )
}
