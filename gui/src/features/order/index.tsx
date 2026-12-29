import { lazy } from 'react'
import type { Feature } from '../registry'

export const feature: Feature = { id: 'order', label: 'Order', Tab: lazy(() => import('./Tab')) }
