import { lazy } from 'react'
import type { Feature } from '../registry'

export const feature: Feature = { id: 'why', label: 'Why it failed', Tab: lazy(() => import('./Tab')) }
