import { lazy } from 'react'
import type { Feature } from '../registry'

export const feature: Feature = { id: 'diff', label: 'Changes', order: 20, Tab: lazy(() => import('./Tab')), Page: lazy(() => import('./Page')) }
