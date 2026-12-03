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

export default function PreferencesForm({ prefs, onChange, mode, busy, onSubmit }: Props) {
  const [areas, setAreas] = useState<AreaGroup[]>([])
  useEffect(() => {
    fetchAreas().then(setAreas).catch(() => setAreas([]))
  }, [])

  const set = <K extends keyof TripPreferences>(k: K, v: TripPreferences[K]) => onChange({ ...prefs, [k]: v })
  const toggle = (k: 'vibes' | 'food_prefs', v: string) =>
    set(k, prefs[k].includes(v) ? prefs[k].filter((x) => x !== v) : [...prefs[k], v])

  return (
    <form
      className="card form"
      onSubmit={(e) => {
        e.preventDefault()
        onSubmit()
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
          <input type="date" value={prefs.date} onChange={(e) => set('date', e.target.value)} required />
        </label>
        <label className="field narrow">
          <span>People</span>
          <input type="number" min={1} max={12} value={prefs.party_size} onChange={(e) => set('party_size', Number(e.target.value) || 1)} />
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

      <button className="btn primary block" type="submit" disabled={busy}>
        {mode === 'discover' ? <Search size={17} /> : <Sparkles size={17} />}
        {busy ? (mode === 'discover' ? 'Searching…' : 'Planning…') : mode === 'discover' ? 'Find places' : 'Plan my day'}
      </button>
    </form>
  )
}
