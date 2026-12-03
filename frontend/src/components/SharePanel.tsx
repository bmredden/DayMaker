import { useState } from 'react'
import { Check, Copy, ExternalLink, Link2, Share2, Users } from 'lucide-react'
import { shareTrip } from '../api'
import type { ShareView } from '../types'

const NAME_KEY = 'daymaker.name'

function savedName() {
  try {
    return localStorage.getItem(NAME_KEY) ?? ''
  } catch {
    return ''
  }
}

/** Shown once the day is booked: create an invite link for the group. */
export default function SharePanel({ tripId, version }: { tripId: string; version: number }) {
  const [name, setName] = useState(savedName)
  const [share, setShare] = useState<ShareView | null>(null)
  const [sharedVersion, setSharedVersion] = useState<number | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [copied, setCopied] = useState(false)

  const link = share ? `${window.location.origin}/share/${share.token}` : ''
  const stale = share && sharedVersion !== version

  async function create() {
    setBusy(true)
    setError('')
    try {
      try { localStorage.setItem(NAME_KEY, name.trim()) } catch { /* private mode */ }
      setShare(await shareTrip(tripId, name.trim()))
      setSharedVersion(version)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(link)
      setCopied(true)
      setTimeout(() => setCopied(false), 1800)
    } catch {
      setError('Could not copy. Select the link and copy it yourself.')
    }
  }

  async function nativeShare() {
    try {
      await navigator.share({ title: 'DayMaker plan', text: `${name.trim() || 'A friend'} planned a day for us. Are you in?`, url: link })
    } catch { /* user closed the share sheet */ }
  }

  return (
    <div className="share-box">
      <h3 className="sub-title"><Users size={15} /> Share with your group</h3>
      {!share || stale ? (
        <>
          <p className="muted small">
            {stale
              ? 'The plan changed since you shared it. Create a new link so everyone sees the latest version.'
              : 'Anyone with the link can see the plan, add it to their calendar, and reply whether they’re coming.'}
          </p>
          <form className="ask" onSubmit={(e) => { e.preventDefault(); create() }}>
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Your name (shown on the invite)" maxLength={60} />
            <button className="btn primary" type="submit" disabled={busy}>
              <Link2 size={15} /> {busy ? 'Creating…' : 'Create invite link'}
            </button>
          </form>
        </>
      ) : (
        <>
          <div className="share-link">
            <input readOnly value={link} onFocus={(e) => e.currentTarget.select()} aria-label="Invite link" />
            <button className="btn ghost sm" type="button" onClick={copy}>
              {copied ? <><Check size={14} /> Copied</> : <><Copy size={14} /> Copy</>}
            </button>
          </div>
          <div className="approval-actions">
            {typeof navigator.share === 'function' && (
              <button className="btn ghost sm" type="button" onClick={nativeShare}><Share2 size={14} /> Share…</button>
            )}
            <a className="btn ghost sm" href={link} target="_blank" rel="noreferrer"><ExternalLink size={14} /> Open invite page</a>
          </div>
          <p className="muted small">Replies show up on the invite page.</p>
        </>
      )}
      {error && <p className="error-text small">{error}</p>}
    </div>
  )
}
