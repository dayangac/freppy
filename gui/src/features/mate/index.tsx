import { lazy } from 'react'
import type { Feature } from '../registry'

export const feature: Feature = { id: 'mate', label: 'Does it fit?', Tab: lazy(() => import('./Tab')) }
