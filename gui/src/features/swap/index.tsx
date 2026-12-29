import { lazy } from 'react'
import type { Feature } from '../registry'

export const feature: Feature = { id: 'swap', label: 'Swap a part', Tab: lazy(() => import('./Tab')) }
