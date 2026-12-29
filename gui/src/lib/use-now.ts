import { useEffect, useState } from 'react'

export function useNow(on: boolean, every = 1000): number {
  const [now, setNow] = useState(() => Date.now() / 1000)
  useEffect(() => {
    if (!on) return
    setNow(Date.now() / 1000)
    const t = setInterval(() => setNow(Date.now() / 1000), every)
    return () => clearInterval(t)
  }, [on, every])
  return now
}
