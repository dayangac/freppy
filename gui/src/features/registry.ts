import type { ComponentType, ReactNode } from 'react'
import type { Chat, ChatItem, Tab } from '../api/chat-types'
import type { Build } from '../api/build-types'
import type { FieldSource } from '../api/field-types'
import type { Design, Machine, Run } from '../api/types'

export interface TabProps {
  source: FieldSource
  design: Design
  machine: string
  run: Run | null
  build: Build | null
}
export interface PageProps { machines: Machine[] }
export interface CardProps { item: ChatItem; chat: Chat; onAnswer: (text: string) => Promise<boolean> }

// A folder in src/features with an index.tsx that exports `feature` is all it takes.
export interface Feature {
  // The same name as in Python; its endpoints are under /api/x/<id>.
  id: string
  label: string
  order?: number
  Tab?: ComponentType<TabProps>
  Page?: ComponentType<PageProps>
  icon?: ReactNode
  // Draws an action of the chat itself, if `owns` says that it is its own.
  owns?: (item: ChatItem) => boolean
  Card?: ComponentType<CardProps>
  // A row on the settings page.
  Setting?: ComponentType
}

const found = import.meta.glob<{ feature: Feature }>('./*/index.tsx', { eager: true })
export const features = Object.values(found).map((m) => m.feature).sort((a, b) => (a.order ?? 50) - (b.order ?? 50) || a.id.localeCompare(b.id))
export const featureTabs = features.filter((f) => f.Tab).map((f) => `x-${f.id}` as const)
export const featurePages = features.filter((f) => f.Page)
export const featureOf = (t: Tab) => (t.startsWith('x-') ? features.find((f) => f.Tab && `x-${f.id}` === t) : undefined)
export const featurePage = (id: string) => featurePages.find((f) => f.id === id)
export const cardFor = (item: ChatItem) => features.find((f) => f.Card && f.owns?.(item))?.Card
export const featureSettings = features.filter((f) => f.Setting)
