import { lazy } from 'react'
import type { Feature } from '../registry'
// The message box uses these styles too.
import './workers.css'

export const feature: Feature = { id: 'workers', label: 'Models', order: 80, Page: lazy(async () => ({ default: (await import('./ModelsPage')).ModelsPage })) }
