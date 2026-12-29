import type { Layers, Outline } from './build-types'
import type { RunStatus, Usage } from './types'

export type OwnTab = 'board' | 'frep' | 'circuit' | 'findings' | 'layouts' | 'report' | 'steps'
export type Tab = OwnTab | `x-${string}`
export interface Target {
  tab: Tab
  run_id: string | null
  build_id: string | null
  candidate_id: string | null
  finding_id: string | null
  // Set without a run or build: a design that was never checked.
  design_path: string | null
  refs: string[]
  nets: string[]
}
export interface ChatAction {
  name: string
  args: Record<string, unknown>
  status: RunStatus
  summary: string
  run_id: string | null
  build_id: string | null
  seconds: number
  usage: Usage
}
export type ItemKind = 'user' | 'say' | 'action' | 'ask' | 'error'
export interface ChatItem {
  id: string
  ts: number
  kind: ItemKind
  text: string
  action: ChatAction | null
  options: string[]
  targets: Target[]
}
export interface ChatConfig { model: string; worker?: string; jobs?: Partial<Record<string, { worker: string; model: string }>>; machine: string; outline?: Outline | null; layers?: Layers | null; max_cost_usd: number }
export interface Chat {
  id: string
  title: string
  created: number
  updated: number
  status: 'idle' | 'working' | 'waiting'
  config: ChatConfig
  design_path: string | null
  run_ids: string[]
  build_ids: string[]
  usage: Usage
  items: ChatItem[]
}
export interface ChatEvent { seq: number; ts: number; item: ChatItem | null; chat: Chat | null }
export interface ChatPatch { title?: string; config?: ChatConfig; design_path?: string | null }

export const DEFAULT_CHAT: ChatConfig = { model: 'claude-sonnet-5-5', machine: 'jlcpcb-2layer', outline: null, layers: null, max_cost_usd: 5 }
