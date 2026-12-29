import { lazy, Suspense } from 'react'
import type { Feature } from '../registry'
import { planOf } from './lib'

const Card = lazy(() => import('./PlanCard'))
const Setting = lazy(() => import('./Setting'))

export const feature: Feature = {
  id: 'plan',
  label: 'Plan',
  owns: (item) => planOf(item) !== null,
  Card: (p) => <Suspense fallback={null}><Card {...p} /></Suspense>,
  Setting: () => <Suspense fallback={null}><Setting /></Suspense>,
}
