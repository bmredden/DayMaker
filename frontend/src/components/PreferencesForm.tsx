import { useEffect, useState } from 'react'
import { Car, Bus, Footprints, Search, Sparkles, Baby, Home } from 'lucide-react'
import { fetchAreas } from '../api'
import type { AreaGroup, TripPreferences, Transport } from '../types'

const VIBES = ['relaxed', 'adventurous', 'romantic', 'family', 'cultural', 'artsy', 'nature', 'nightlife', 'quirky', 'local', 'educational', 'historic']
const FOODS = ['vegetarian', 'vegan', 'gluten-free', 'mexican', 'italian', 'japanese', 'mediterranean', 'burgers', 'breakfast', 'dessert']
const TRANSPORT: { value: Transport; label: string; icon: typeof Car }[] = [
  { value: 'driving', label: 'Drive', icon: Car },
  { value: 'transit', label: 'Transit', icon: Bus },
  { value: 'walking', label: 'Walk', icon: Footprints },
]

interface Props {
  prefs: TripPreferences
  onChange: (p: TripPreferences) => void
  mode: 'discover' | 'plan'
  busy: boolean
  onSubmit: () => void
}

/** YYYY-MM-DD in the traveler's own time zone. */
function localISO(d: Date) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

const minutes = (hhmm: string) => {
  const [h, m] = hhmm.split(':').map(Number)
  return h * 60 + m
}

/** Same rules the backend enforces, shown before the traveler submits. */
function formProblem(p: TripPreferences, today: string, maxDate: string): string {
  if (!p.date) return 'Pick a date.'
  if (p.date < today) return 'That date has already passed. Pick today or a later day.'
  if (p.date > maxDate) return 'Pick a date within the next year.'
  if (!p.start_time || !p.end_time) return 'Pick a start and end time.'
  if (minutes(p.end_time) - minutes(p.start_time) < 120) return 'Give the day at least 2 hours: the end time must be 2+ hours after the start.'
  return ''
}

export default function PreferencesForm({ prefs, onChange, mode, busy, onSubmit }: Props) {
  const [areas, setAreas] = useState<AreaGroup[]>([])
  useEffect(() => {
    fetchAreas().then(setAreas).catch(() => setAreas([]))
  }, [])

  const today = localISO(new Date())
  const maxDate = localISO(new Date(Date.now() + 365 * 86400000))
  const problem = formProblem(prefs, today, maxDate)

  const set = <K extends keyof TripPreferences>(k: K, v: TripPreferences[K]) => onChange({ ...prefs, [k]: v })
  const toggle = (k: 'vibes' | 'food_prefs', v: string) =>
    set(k, prefs[k].includes(v) ? prefs[k].filter((x) => x !== v) : [...prefs[k], v])

  return (
    <form
      className="card form"
      onSubmit={(e) => {
        e.preventDefault()
        if (!problem) onSubmit()
      }}
    >
      <h2 className="card-title">Your day</h2>

      <label className="field">
        <span>Area</span>
        <select value={prefs.area} onChange={(e) => set('area', e.target.value)}>
          <option value="Anywhere">Anywhere (all regions)</option>
          {areas.map((g) => (
            <optgroup key={g.region} label={g.region}>
              <option value={g.region}>All of {g.region}</option>
              {g.areas.map((a) => <option key={a} value={a}>{a}</option>)}
            </optgroup>
          ))}
        </select>
      </label>

      <div className="row">
        <label className="field">
          <span>Date</span>
          <input type="date" value={prefs.date} min={today} max={maxDate} onChange={(e) => set('date', e.target.value)} required />
        </label>
        <label className="field narrow">
          <span>People</span>
          <input type="number" min={1} max={12} value={prefs.party_size} onChange={(e) => set('party_size', Math.min(12, Math.max(1, Math.round(Number(e.target.value)) || 1)))} />
        </label>
      </div>

      <div className="row">
        <label className="field">
          <span>Start</span>
          <input type="time" value={prefs.start_time} onChange={(e) => set('start_time', e.target.value)} required />
        </label>
        <label className="field">
          <span>End</span>
          <input type="time" value={prefs.end_time} onChange={(e) => set('end_time', e.target.value)} required />
        </label>
      </div>

      <label className="field">
        <span>
          Budget <b className="muted-strong">${prefs.budget}</b> <span className="muted">per person</span>
        </span>
        <input type="range" min={0} max={300} step={5} value={prefs.budget} onChange={(e) => set('budget', Number(e.target.value))} />
      </label>

      <div className="field">
        <span>Getting around</span>
        <div className="seg">
          {TRANSPORT.map(({ value, label, icon: Icon }) => (
            <button type="button" key={value} className={prefs.transport === value ? 'on' : ''} onClick={() => set('transport', value)}>
              <Icon size={15} /> {label}
            </button>
          ))}
        </div>
      </div>

      <div className="toggles">
        <button type="button" className={`chip ${prefs.kids ? 'on' : ''}`} aria-pressed={prefs.kids} onClick={() => set('kids', !prefs.kids)}>
          <Baby size={14} /> With kids
        </button>
        <button type="button" className={`chip ${prefs.indoor_only ? 'on' : ''}`} aria-pressed={prefs.indoor_only} onClick={() => set('indoor_only', !prefs.indoor_only)}>
          <Home size={14} /> Indoor only
        </button>
      </div>

      <div className="field">
        <span>Vibe</span>
        <div className="chips">
          {VIBES.map((v) => (
            <button type="button" key={v} className={`chip ${prefs.vibes.includes(v) ? 'on' : ''}`} onClick={() => toggle('vibes', v)}>
              {v}
            </button>
          ))}
        </div>
      </div>

      <div className="field">
        <span>Food</span>
        <div className="chips">
          {FOODS.map((v) => (
            <button type="button" key={v} className={`chip ${prefs.food_prefs.includes(v) ? 'on' : ''}`} onClick={() => toggle('food_prefs', v)}>
              {v}
            </button>
          ))}
        </div>
      </div>

      <label className="field">
        <span>Anything else?</span>
        <textarea rows={2} value={prefs.notes} onChange={(e) => set('notes', e.target.value)} placeholder="e.g. we love views and want to avoid crowds" />
      </label>

      {problem && <p className="error-text small" role="alert">{problem}</p>}
      <button className="btn primary block" type="submit" disabled={busy || !!problem}>
        {mode === 'discover' ? <Search size={17} /> : <Sparkles size={17} />}
        {busy ? (mode === 'discover' ? 'Searching…' : 'Planning…') : mode === 'discover' ? 'Find places' : 'Plan my day'}
      </button>
    </form>
  )
}
