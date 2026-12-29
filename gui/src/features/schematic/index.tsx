import { lazy } from 'react'
import type { Feature } from '../registry'

export const feature: Feature = { id: 'schematic', label: 'Schematic', order: 5, Tab: lazy(() => import('./Tab')) }
