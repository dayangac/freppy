import { lazy } from 'react'
import type { Feature } from '../registry'

export const feature: Feature = { id: 'edit', label: 'Edit', order: 5, Tab: lazy(() => import('./Tab')) }
