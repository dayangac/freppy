// The types the server accepts. TypeScript designs are code, so they are never uploaded.
export const isDesignFile = (f: { name: string }): boolean => /(\.(kicad_(pro|sch|pcb|dru|sym|mod)|circuit\.json)|^(fp|sym)-lib-table)$/.test(f.name)

export interface Picked { file: File; path: string }
export const picked = (files: Iterable<File>): Picked[] => [...files].map((file) => ({ file, path: file.webkitRelativePath || file.name }))

const SKIP = /^\.|backups$|^node_modules$/i

// The server refuses a whole upload above this count.
const MAX_FILES = 64

export function toSend(all: Picked[]): { files: Picked[]; footprintsLeftOut: number } {
  const files = all.filter((p) => isDesignFile(p.file) && !p.path.split('/').some((part) => SKIP.test(part)))
  if (files.length <= MAX_FILES) return { files, footprintsLeftOut: 0 }
  const kept = files.filter((p) => !p.path.endsWith('.kicad_mod'))
  return { files: kept, footprintsLeftOut: files.length - kept.length }
}

async function walk(entry: FileSystemEntry, out: Picked[]): Promise<void> {
  if (SKIP.test(entry.name)) return
  if (entry.isFile) {
    const file = await new Promise<File>((ok, no) => (entry as FileSystemFileEntry).file(ok, no))
    out.push({ file, path: entry.fullPath.replace(/^\//, '') })
    return
  }
  const reader = (entry as FileSystemDirectoryEntry).createReader()
  // readEntries returns at most 100 entries per call.
  for (;;) {
    const batch = await new Promise<FileSystemEntry[]>((ok, no) => reader.readEntries(ok, no))
    if (!batch.length) return
    for (const e of batch) await walk(e, out)
  }
}

export async function droppedFiles(data: DataTransfer): Promise<Picked[]> {
  const entries = [...data.items].map((i) => i.webkitGetAsEntry?.() ?? null)
  if (!entries.some(Boolean)) return picked(data.files)
  const out: Picked[] = []
  for (const e of entries) if (e) await walk(e, out)
  return out
}
