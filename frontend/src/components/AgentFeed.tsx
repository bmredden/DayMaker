import { useEffect, useMemo, useRef, useState } from 'react'
import {
  Brain, CloudSun, Search, Globe, Route, ShieldAlert, ShieldCheck, ShieldEllipsis, Wrench, Info, AlertTriangle, CheckCircle2, ChevronDown, ExternalLink,
} from 'lucide-react'
import type { AgentEvent } from '../types'

const TOOL_ICON: Record<string, typeof Wrench> = {
  get_weather: CloudSun,
  semantic_search: Search,
  web_search: Globe,
  travel_time: Route,
}

interface Row {
  key: string
  kind: 'status' | 'thought' | 'tool' | 'guardrail' | 'error' | 'done'
  ev: AgentEvent
  result?: Extract<AgentEvent, { type: 'tool_result' }>
  blocked?: boolean
}

/** Pairs each tool_call with its tool_result so the feed shows one row per tool use. */
function toRows(events: AgentEvent[]): Row[] {
  const rows: Row[] = []
  const byId = new Map<string, Row>()
  events.forEach((ev, i) => {
    switch (ev.type) {
      case 'tool_call': {
        const r: Row = { key: ev.id || String(i), kind: 'tool', ev }
        byId.set(ev.id, r)
        rows.push(r)
        break
      }
      case 'tool_result': {
        const r = byId.get(ev.id)
        if (r) r.result = ev
        break
      }
      case 'guardrail': {
        const r = ev.id ? byId.get(ev.id) : undefined
        if (r) r.blocked = true
        rows.push({ key: String(i), kind: 'guardrail', ev })
        break
      }
      case 'itinerary':
        break
      default:
        rows.push({ key: String(i), kind: ev.type as Row['kind'], ev })
    }
  })
  return rows
}

export default function AgentFeed({ events, running }: { events: AgentEvent[]; running: boolean }) {
  const rows = useMemo(() => toRows(events), [events])
  const listRef = useRef<HTMLUListElement>(null)
  const [open, setOpen] = useState<string | null>(null)

  useEffect(() => {
    const el = listRef.current
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' })
  }, [rows.length])

  const toolCount = rows.filter((r) => r.kind === 'tool').length
  const blocked = rows.filter((r) => r.kind === 'guardrail' && (r.ev as { action: string }).action === 'blocked').length

  return (
    <div className="card feed">
      <div className="feed-head">
        <h2 className="card-title">Agent activity</h2>
        <div className="feed-stats">
          {running && <span className="live"><span className="dot" /> live</span>}
          <span>{toolCount} tool calls</span>
          {blocked > 0 && <span className="bad">{blocked} blocked</span>}
        </div>
      </div>
      {rows.length === 0 && <p className="muted small">The agent's reasoning steps, tool calls, and guardrail checks will appear here as it works.</p>}
      <ul className="feed-list" ref={listRef}>
        {rows.map((r) => {
          if (r.kind === 'tool') {
            const ev = r.ev as Extract<AgentEvent, { type: 'tool_call' }>
            const Icon = TOOL_ICON[ev.tool] ?? Wrench
            const isOpen = open === r.key
            return (
              <li key={r.key} className={`frow tool ${r.result || r.blocked ? '' : 'pending'} ${r.blocked ? 'was-blocked' : ''}`}>
                <button className="frow-main" onClick={() => setOpen(isOpen ? null : r.key)}>
                  <Icon size={15} className="ficon" />
                  <span className="ftext">
                    <code>{ev.tool}</code> {r.result ? r.result.summary : r.blocked ? <span className="blocked-tag">not executed (blocked)</span> : <span className="muted">running…</span>}
                  </span>
                  {r.result?.latency_ms != null && <span className="lat">{r.result.latency_ms} ms</span>}
                  <ChevronDown size={14} className={`chev ${isOpen ? 'up' : ''}`} />
                </button>
                {isOpen && (
                  <pre className="fdetail">{JSON.stringify({ input: ev.input, output: r.result?.output }, null, 2)}</pre>
                )}
              </li>
            )
          }
          if (r.kind === 'guardrail') {
            const ev = r.ev as Extract<AgentEvent, { type: 'guardrail' }>
            const Icon = ev.action === 'blocked' ? ShieldAlert : ev.action === 'paused' ? ShieldEllipsis : ShieldCheck
            return (
              <li key={r.key} className={`frow guard ${ev.action}`}>
                <div className="frow-main">
                  <Icon size={15} className="ficon" />
                  <span className="ftext">
                    <b>Guardrail · {ev.name}</b> ({ev.action}): {ev.message}
                    {ev.safe_alternative && <span className="muted"> → {ev.safe_alternative}</span>}
                  </span>
                </div>
              </li>
            )
          }
          if (r.kind === 'done') {
            const ev = r.ev as Extract<AgentEvent, { type: 'done' }>
            return (
              <li key={r.key} className="frow done">
                <div className="frow-main">
                  <CheckCircle2 size={15} className="ficon" />
                  <span className="ftext">
                    Done in {((ev.stats?.total_ms ?? 0) / 1000).toFixed(1)} s · {ev.stats?.tool_calls ?? toolCount} tool calls
                    {ev.trace_url && (
                      <> · <a href={ev.trace_url} target="_blank" rel="noreferrer">LangSmith trace <ExternalLink size={12} /></a></>
                    )}
                  </span>
                </div>
              </li>
            )
          }
          const ev = r.ev as { message: string }
          const Icon = r.kind === 'thought' ? Brain : r.kind === 'error' ? AlertTriangle : Info
          return (
            <li key={r.key} className={`frow ${r.kind}`}>
              <div className="frow-main">
                <Icon size={15} className="ficon" />
                <span className="ftext">{ev.message}</span>
              </div>
            </li>
          )
        })}
      </ul>
    </div>
  )
}
