import { httpApi, type Api } from './client'

export const MOCK = import.meta.env.VITE_MOCK === '1'
export let api: Api = httpApi

export async function initApi(): Promise<void> {
  if (import.meta.env.VITE_MOCK === '1') api = (await import('../mock/server')).createMockApi()
  if (import.meta.env.MODE === 'demo') api = await (await import('../demo')).startDemo(httpApi)
}
