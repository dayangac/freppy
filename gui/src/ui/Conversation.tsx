import { useEffect, useLayoutEffect, useRef } from 'react'
import type { Chat, ChatItem } from '../api/chat-types'
import { SentAbout } from '../features/point/Chip'
import { cardFor } from '../features/registry'
import { besideJob } from '../lib/beside-job'
import { findingIds, isAnswering } from '../lib/chat-state'
import { useLive } from '../lib/live'
import { pendingIds } from '../lib/run-state'
import { ActionLine, AskCard, BuildCard, FindingRow, RepairCard, RunCard, type Show } from './cards'
import { Markdown } from './Markdown'

interface Props { chat: Chat; theme: string; show: Show; onAnswer: (text: string) => Promise<boolean> }

export function Conversation({ chat, theme, show, onAnswer }: Props) {
  const live = useLive()
  const box = useRef<HTMLDivElement>(null)
  const inner = useRef<HTMLDivElement>(null)
  const stick = useRef(true)
  const top = useRef(0)
  const { items } = chat

  useLayoutEffect(() => {
    const el = box.current!
    const down = () => { if (stick.current) el.scrollTop = el.scrollHeight }
    const ro = new ResizeObserver(down)
    ro.observe(inner.current!)
    ro.observe(el)
    return () => ro.disconnect()
  }, [])
  const mine = items.findLast((i) => i.kind === 'user')?.id
  useEffect(() => {
    stick.current = true
    box.current!.scrollTop = box.current!.scrollHeight
  }, [mine])

  const spoken = new Set(items.filter((i) => i.kind === 'say').flatMap(findingIds))
  const waiting = chat.run_ids.filter((id) => live.runs[id] && pendingIds(live.runs[id].state).length > 0)
  const seen = new Set<string>()

  const draw = (item: ChatItem, i: number) => {
    switch (item.kind) {
      case 'user': return <div className="user"><SentAbout item={item} show={show} /><p>{item.text}</p></div>
      case 'error': return <p className="problem" role="alert">{item.text}</p>
      case 'ask': {
        const next = items.slice(i + 1).find((x) => x.kind === 'user')
        return <AskCard item={item} open={!next && (chat.status !== 'working' || besideJob(chat) === 'idle')} answer={next?.text ?? null} onAnswer={onAnswer} />
      }
      case 'say': {
        const found = item.targets.flatMap((t) => {
          const state = t.run_id ? live.runs[t.run_id]?.state : undefined
          const f = t.finding_id ? state?.findings.find((x) => x.id === t.finding_id) : undefined
          const fault = f && state?.run?.faults.find((ids) => ids.includes(f.id))
          return f ? [{ f, t, reports: fault ? state!.findings.filter((x) => fault.includes(x.id)) : [f] }] : []
        })
        return <><Markdown text={item.text} />{found.length > 0 && <div className="f-rows">{found.map(({ f, t, reports }) => <FindingRow key={f.id} finding={f} reports={reports} onOpen={() => show(t)} />)}</div>}</>
      }
      case 'action': {
        const Own = cardFor(item)
        if (Own) return <Own item={item} chat={chat} onAnswer={onAnswer} />
        const { run_id, build_id } = item.action!
        const id = run_id ?? build_id
        if (!id || seen.has(id)) return <ActionLine item={item} />
        seen.add(id)
        if (run_id) return <RunCard id={run_id} live={live.runs[run_id]} rows={!live.runs[run_id]?.state.findings.some((f) => spoken.has(f.id))} busyChat={chat.status === 'working'} show={show} fallback={item} />
        return <BuildCard id={id} live={live.builds[id]} theme={theme} busyChat={chat.status === 'working'} show={show} fallback={item} />
      }
    }
  }
  return (
    <div className="talk" ref={box} tabIndex={-1} onScroll={(e) => {
      const el = e.currentTarget
      // Growing content also leaves a gap below, so only a move upwards lets go of the end.
      if (el.scrollTop < top.current - 2) stick.current = false
      if (el.scrollHeight - el.scrollTop - el.clientHeight < 40) stick.current = true
      top.current = el.scrollTop
    }}>
      <div className="talk-in" ref={inner} role="log" aria-label="Conversation">
        {items.map((item, i) => <div key={item.id} className={`item item-${item.kind}`}>{draw(item, i)}</div>)}
        {waiting.map((id) => <div key={id} className="item"><RepairCard id={id} live={live.runs[id]!} show={show} /></div>)}
        {(chat.status === 'working' || isAnswering(chat)) && !items.some((i) => i.kind === 'action' && i.action?.status === 'running') && <p className="thinking" role="status">{isAnswering(chat) ? 'Answering' : 'Thinking'}</p>}
      </div>
    </div>
  )
}
