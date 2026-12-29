import { lazy } from 'react'
import type { Feature } from '../registry'

export const feature: Feature = { id: 'bringup', label: 'Bring-up', Tab: lazy(() => import('./Tab')) }
