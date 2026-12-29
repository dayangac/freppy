import { lazy } from 'react'
import type { Feature } from '../registry'

export const feature: Feature = { id: 'finish', label: 'Finish', Tab: lazy(() => import('./Tab')) }
