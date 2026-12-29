import { lazy } from 'react'
import type { Feature } from '../registry'

export const feature: Feature = { id: 'convert', label: 'Parts', order: 10, Page: lazy(() => import('./Page')) }
