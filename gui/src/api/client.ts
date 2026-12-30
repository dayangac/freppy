import type { About } from '../features/point/lib'
import { openStream, type StreamHandlers } from './stream'
import type { Picked } from '../lib/files'
import type { Build, BuildEvent, BuildRequest, RelayoutRequest } from './build-types'
import type { Chat, ChatConfig, ChatEvent, ChatPatch } from './chat-types'
import type { FieldMap, FieldPicture, FieldProgram, FieldSource, PartField, PictureRequest } from './field-types'
import type { Design, DesignEntry, Uploaded, Finding, Health, Machine, PartFacts, Run, RunConfig, RunEvent } from './types'

export interface Api {
  health(): Promise<Health>
  designs(): Promise<DesignEntry[]>
  // A design that was never checked.
  looseDesign(path: string, fills?: boolean): Promise<Design>
  fieldMap(of: FieldSource, o: { layer: string; px: number; machine: string | null }): Promise<FieldMap>
  fieldPicture(of: FieldSource, o: PictureRequest): Promise<FieldPicture>
  fieldProgram(of: FieldSource): Promise<FieldProgram>
  fieldPart(of: FieldSource, ref: string): Promise<PartField>
  runs(): Promise<Run[]>
  createRun(designPath: string, config: RunConfig): Promise<Run>
  run(id: string): Promise<Run>
  cancel(id: string): Promise<Run>
  resume(id: string, deep?: boolean): Promise<Run>
  approve(id: string, findingId: string, approve: boolean): Promise<Run>
  dismiss(id: string, findingId: string, reason: string): Promise<Finding>
  design(id: string, version: 'original' | 'repaired', fills?: boolean): Promise<Design>
  facts(id: string): Promise<Record<string, PartFacts>>
  upload(files: Picked[]): Promise<Uploaded>
  sheetUrl(id: string, ref: string): string | null
  report(id: string): Promise<string>
  bench(): Promise<unknown>
  stream(id: string, h: StreamHandlers<RunEvent>): () => void
  machines(): Promise<Machine[]>
  builds(): Promise<Build[]>
  createBuild(req: BuildRequest): Promise<Build>
  build(id: string): Promise<Build>
  cancelBuild(id: string): Promise<Build>
  stopBuild(id: string): Promise<Build>
  candidateDesign(id: string, candidate: string, fills?: boolean): Promise<Design>
  boardFile(id: string): string | null
  relayout(id: string, req: RelayoutRequest): Promise<Build>
  resumeBuild(id: string): Promise<Build>
  streamBuild(id: string, h: StreamHandlers<BuildEvent>): () => void
  chats(): Promise<Chat[]>
  createChat(config: ChatConfig, designPath: string | null, about?: { run_id: string } | { build_id: string }): Promise<Chat>
  chat(id: string): Promise<Chat>
  updateChat(id: string, patch: ChatPatch): Promise<Chat>
  deleteChat(id: string): Promise<void>
  sendMessage(id: string, text: string, about?: About | null): Promise<Chat>
  stopChat(id: string): Promise<Chat>
  streamChat(id: string, h: StreamHandlers<ChatEvent>): () => void
}

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message)
  }
}

function detailOf(body: unknown): string | null {
  const d = (body as { detail?: unknown } | null)?.detail
  if (typeof d === 'string') return d
  if (Array.isArray(d)) return d.map((x) => (x as { msg?: string }).msg?.replace(/^Value error, /, '') ?? '').filter(Boolean).join('; ') || null
  return null
}

async function send(path: string, init?: RequestInit): Promise<Response> {
  let res: Response
  try {
    res = await fetch(`/api${path}`, init)
  } catch {
    throw new ApiError('The freppy server is not answering. Check that it is still running.', 0)
  }
  // A proxy in front of a stopped server answers for it.
  if (res.status === 502 || res.status === 504) throw new ApiError('The freppy server is not answering. Check that it is still running.', 0)
  if (!res.ok) {
    const body: unknown = await res.json().catch(() => null)
    throw new ApiError(detailOf(body) ?? `The server returned ${res.status}.`, res.status)
  }
  return res
}
const get = async <T>(path: string) => (await send(path)).json() as Promise<T>
const post = async <T>(path: string, body?: unknown, method = 'POST') =>
  (
    await send(path, {
      method,
      headers: { 'content-type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  ).json() as Promise<T>
const enc = encodeURIComponent
export const sourceQuery = (s: FieldSource): Record<string, string> =>
  s.kind === 'design' ? { design_path: s.path } : s.kind === 'run' ? { run_id: s.id, version: s.version } : { build_id: s.id, candidate_id: s.candidate }
const fieldPath = (what: string, s: FieldSource, more: Record<string, string> = {}) => `/fields${what}?${new URLSearchParams({ ...sourceQuery(s), ...more })}`

export const httpApi: Api = {
  health: () => get('/health'),
  designs: () => get('/designs'),
  looseDesign: (path, fills = false) => get(`/designs/design?path=${enc(path)}${fills ? '&fills=true' : ''}`),
  fieldMap: (of, o) => get(fieldPath('', of, { layer: o.layer, px: String(o.px), ...(o.machine && { machine: o.machine }) })),
  fieldPicture: async (of, o) => {
    const res = await send(fieldPath('/picture', of, { px: String(o.px), fills: String(o.fills), ...(o.layers && { layers: o.layers.join() }), ...(o.box && { box: o.box.join() }) }))
    const box = (res.headers.get('x-box') ?? '').split(',').map(Number)
    if (box.length !== 4 || !box.every(Number.isFinite)) throw new ApiError('The server did not say which part of the board the picture shows.', res.status)
    return { image: await res.blob(), box: box as unknown as FieldPicture['box'] }
  },
  fieldProgram: (of) => get(fieldPath('/program', of)),
  fieldPart: (of, ref) => get(fieldPath('/part', of, { ref })),
  runs: () => get('/runs'),
  upload: async (files) => {
    const body = new FormData()
    for (const f of files) body.append('files', f.file, f.path)
    return (await send('/designs', { method: 'POST', body })).json() as Promise<DesignEntry>
  },
  sheetUrl: (id, ref) => `/api/runs/${enc(id)}/datasheets/${enc(ref)}`,
  createRun: (design_path, config) => post('/runs', { design_path, config }),
  run: (id) => get(`/runs/${enc(id)}`),
  cancel: (id) => post(`/runs/${enc(id)}/cancel`),
  resume: (id, deep = false) => post(`/runs/${enc(id)}/resume`, deep ? { deep } : undefined),
  approve: (id, f, approve) => post(`/runs/${enc(id)}/approvals/${enc(f)}`, { approve }),
  dismiss: (id, f, reason) => post(`/runs/${enc(id)}/findings/${enc(f)}/dismiss`, { reason }),
  design: (id, version, fills = false) => get(`/runs/${enc(id)}/design?version=${version}${fills ? '&fills=true' : ''}`),
  facts: (id) => get(`/runs/${enc(id)}/facts`),
  report: async (id) => (await send(`/runs/${enc(id)}/report.md`)).text(),
  bench: () => get('/bench'),
  stream: (id, h) =>
    openStream((after) => new EventSource(`/api/runs/${enc(id)}/events${after === null ? '' : `?after=${after}`}`) as never, h),
  machines: () => get('/machines'),
  builds: () => get('/builds'),
  createBuild: (req) => post('/builds', req),
  build: (id) => get(`/builds/${enc(id)}`),
  cancelBuild: (id) => post(`/builds/${enc(id)}/cancel`),
  stopBuild: (id) => post(`/builds/${enc(id)}/stop`),
  candidateDesign: (id, c, fills = false) => get(`/builds/${enc(id)}/candidates/${enc(c)}/design${fills ? '?fills=true' : ''}`),
  boardFile: (id) => `/api/builds/${enc(id)}/board.kicad_pcb`,
  relayout: (id, req) => post(`/builds/${enc(id)}/relayout`, req),
  resumeBuild: (id) => post(`/builds/${enc(id)}/resume`),
  streamBuild: (id, h) =>
    openStream((after) => new EventSource(`/api/builds/${enc(id)}/events${after === null ? '' : `?after=${after}`}`) as never, h),
  chats: () => get('/chats'),
  createChat: (config, design_path, about) => post('/chats', { config, ...(design_path && { design_path }), ...about }),
  chat: (id) => get(`/chats/${enc(id)}`),
  updateChat: (id, patch) => post(`/chats/${enc(id)}`, patch, 'PATCH'),
  deleteChat: async (id) => void (await send(`/chats/${enc(id)}`, { method: 'DELETE' })),
  sendMessage: (id, text, about) => post(`/chats/${enc(id)}/messages`, about ? { text, about } : { text }),
  stopChat: (id) => post(`/chats/${enc(id)}/stop`),
  streamChat: (id, h) =>
    openStream((after) => new EventSource(`/api/chats/${enc(id)}/events${after === null ? '' : `?after=${after}`}`) as never, h),
}
