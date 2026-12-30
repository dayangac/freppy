import { lazy } from 'react'
import type { Feature } from '../registry'

export const feature: Feature = { id: 'integrations', label: 'Integrations', order: 79, Page: lazy(async () => ({ default: (await import('./IntegrationsPage')).IntegrationsPage })) }
