import { lazy } from 'react'
import type { Feature } from '../registry'

export const feature: Feature = { id: 'blocks', label: 'Blocks', order: 40, Page: lazy(() => import('./Page')) }
