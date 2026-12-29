import { lazy } from 'react'
import type { Feature } from '../registry'

export const feature: Feature = { id: 'make', label: 'Make', Tab: lazy(() => import('./Tab')) }
