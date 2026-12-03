import { useMemo, useState } from 'react'
import { Clock, MapPin, Utensils, Mountain, Home, Sun, ShieldCheck } from 'lucide-react'
import type { SearchResponse } from '../types'
import TripMap, { type MapPoint } from './TripMap'
import { fmtTime, money, priceLevel } from '../format'

interface Props {
  data: SearchResponse | null
  busy: boolean
  error: string | null
}

type Filter = 'all' | 'activity' | 'food'

export default function DiscoverResults({ data, busy, error }: Props) {
  const [filter, setFilter] = useState<Filter>('all')
  const [active, setActive] = useState<string | null>(null)

  const results = useMemo(
    () => (data?.results ?? []).filter((r) => filter === 'all' || r.category === filter).slice(0, 15),
    [data, filter],
  )
  // Bars are relative to the best match in this list; the label shows Phase 1's raw score.
  const top = Math.max(0.01, ...results.map((r) => r.score))
  const points: MapPoint[] = useMemo(
    () => results.map((r, i) => ({ id: r.id, lat: r.lat, lng: r.lng, label: String(i + 1), title: r.name, subtitle: r.subcategory, kind: r.category })),
    [results],
  )

  if (error) return <div className="card empty error-text">{error}</div>
  if (!data && !busy)
    return (
      <div className="card empty">
        <h3>Phase 1: Discover</h3>
        <p className="muted">
          Set your preferences and press <b>Find places</b>. DayMaker first removes places that are closed that day or season,
          over budget, or outside your area, then ranks the rest by meaning and keyword match to your vibe and food.
        </p>
      </div>
    )
  if (busy && !data) return <div className="card empty"><div className="spinner" /> Searching places…</div>

  return (
    <div className="discover">
      <div className="card">
        <div className="results-head">
          <div>
            <h2 className="card-title">Best matches</h2>
            <p className="muted small">
              Query: “{data!.query_text}” · {data!.results.length} results · {data!.took_ms} ms · engine: <code>{data!.engine}</code>
            </p>
            {data!.filtered_out && Object.keys(data!.filtered_out).length > 0 && (
              <div className="dropped" title="Places removed by Phase 1's hard filters before ranking">
                <ShieldCheck size={14} /> Filtered out first:
                {Object.entries(data!.filtered_out).sort((a, b) => b[1] - a[1]).map(([why, n]) => (
                  <span key={why} className="drop-chip">{n} {why}</span>
                ))}
              </div>
            )}
          </div>
          <div className="seg small">
            {(['all', 'activity', 'food'] as Filter[]).map((f) => (
              <button key={f} className={filter === f ? 'on' : ''} onClick={() => setFilter(f)}>
                {f === 'all' ? 'All' : f === 'activity' ? 'Things to do' : 'Food'}
              </button>
            ))}
          </div>
        </div>
        <TripMap points={points} activeId={active} onSelect={setActive} height={280} />
      </div>

      <ol className="result-list">
        {results.map((r, i) => (
          <li
            key={r.id}
            className={`card result ${active === r.id ? 'active' : ''}`}
            onMouseEnter={() => setActive(r.id)}
          >
            <div className={`num ${r.category}`}>{i + 1}</div>
            <div className="result-body">
              <div className="result-top">
                <h3>{r.name}</h3>
                <div className="score" title="Phase 1 score: 0.7 × meaning match + 0.3 × keyword match">
                  <div className="score-bar"><span style={{ width: `${Math.round((r.score / top) * 100)}%` }} /></div>
                  {r.score.toFixed(2)}
                </div>
              </div>
              <div className="meta">
                <span>{r.category === 'food' ? <Utensils size={13} /> : r.indoor ? <Home size={13} /> : <Mountain size={13} />} {r.subcategory}</span>
                <span>{priceLevel(r.price_level)} · {r.est_cost ? `~${money(r.est_cost)}/person` : 'Free'}</span>
                {r.hours && <span><Clock size={13} /> {fmtTime(r.hours.open)}–{fmtTime(r.hours.close)}</span>}
                <span>{r.indoor ? <Home size={13} /> : <Sun size={13} />} {r.indoor ? 'Indoor' : 'Outdoor'}</span>
              </div>
              <p>{r.description}</p>
              <p className="muted small"><MapPin size={12} /> {r.area ? `${r.area}${r.region ? ` · ${r.region}` : ''}` : r.address}</p>
              {r.match_reasons.length > 0 && (
                <div className="reasons">
                  {r.match_reasons.map((m) => <span key={m} className="reason">{m}</span>)}
                </div>
              )}
            </div>
          </li>
        ))}
      </ol>
    </div>
  )
}
