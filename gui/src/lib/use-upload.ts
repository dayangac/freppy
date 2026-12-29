import { useState } from 'react'
import { api } from '../api'
import { toSend, type Picked } from './files'

export function useUpload(onDone: (path: string) => void) {
  const [note, setNote] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const send = async (all: Picked[]) => {
    const { files, footprintsLeftOut } = toSend(all)
    if (!files.length) return setNote('Nothing there can be used. Drop a KiCad project folder or a .circuit.json file.')
    setBusy(true)
    setNote(`Adding ${files.length === 1 ? files[0]!.file.name : `${files.length} files`}`)
    try {
      const d = await api.upload(files)
      const left = [...(d.dropped ?? []).map((x) => `Left out: ${x}`), ...(footprintsLeftOut ? [`${footprintsLeftOut} library footprints were left out because the limit is 64 files`] : [])]
      setNote(left.length ? left.join('. ') : null)
      onDone(d.path)
    } catch (e) {
      setNote(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }
  return { note, setNote, busy, send }
}
