import { lazy } from 'react'
import type { Feature } from '../registry'

export const feature: Feature = { id: 'firmware', label: 'Firmware', Tab: lazy(() => import('./Tab')) }
