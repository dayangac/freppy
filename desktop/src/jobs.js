const LISTS = [
  ['builds', ['queued', 'running'], 'A build is still running.'],
  ['runs', ['queued', 'running'], 'A check is still running.'],
  ['chats', ['working'], 'An answer is still being written.'],
]

/** One line for each kind of work that closing would stop. `extra` counts work without a list. */
export async function working(origin, extra = 0, { ask = fetch, limit = 3000 } = {}) {
  const lines = await Promise.all(LISTS.map(async ([name, busy, line]) => {
    const answer = await ask(`${origin}/api/${name}`, { signal: AbortSignal.timeout(limit) })
    if (!answer.ok) throw new Error(`${name}: ${answer.status}`)
    return (await answer.json()).some((job) => busy.includes(job.status)) ? line : null
  })).catch(() => ['freppy does not answer, so something may still be running.'])
  return [...lines.filter(Boolean), ...(extra ? ['freppy is still working on a board.'] : [])]
}
