import { lazy } from 'react'
import type { Feature } from '../registry'

export const feature: Feature = { id: 'watch', label: 'Watch', order: 21, Tab: lazy(() => import('./Tab')), Page: lazy(() => import('./Page')) }
