import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'
import { dt } from '../lib/format'
import { useConfirm } from './Confirm'
import { ErrorBox, RiskBadge } from './ui'

const STATUS_CLS: Record<string, string> = { pending: 'warn', approved: 'ok', rejected: 'err' }

export function RecommendationItem({ rec, showArea = false }: { rec: any; showArea?: boolean }) {
  const { can } = useAuth()
  const confirm = useConfirm()
  const [noteError, setNoteError] = useState('')
  const qc = useQueryClient()
  const [editing, setEditing] = useState(false)
  const [text, setText] = useState(rec.recommendation_text)
  const [note, setNote] = useState(rec.review_note ?? '')
  const m = useMutation({
    mutationFn: (body: any) => api(`/recommendations/${rec.recommendation_id}`, { method: 'PATCH', body }),
    onSuccess: () => {
      setEditing(false)
      qc.invalidateQueries({ queryKey: ['recommendations'] })
      qc.invalidateQueries({ queryKey: ['assessment'] })
      qc.invalidateQueries({ queryKey: ['dashboard'] })
    },
  })
  const canReview = can('review_recommendations')

  return (
    <div style={{ padding: '12px 0', borderBottom: '1px solid var(--line)' }}>
      <div className="row wrap" style={{ gap: 6, marginBottom: 6 }}>
        <span className={`badge ${STATUS_CLS[rec.review_status]}`}>{rec.review_status}</span>
        <span className="badge">{rec.category}</span>
        <span className="badge" title="Priority 1 is highest">P{rec.priority}</span>
        {rec.edited && <span className="badge info">edited by reviewer</span>}
        {showArea && (
          <>
            <Link to={`/assessments/${rec.assessment_id}`}><b>{rec.area_name}</b></Link>
            <span className="subtle">{rec.district}</span>
            <RiskBadge category={rec.risk_category} pill={false} />
          </>
        )}
        <span className="subtle" style={{ marginLeft: 'auto' }} title="Rule that produced this recommendation">
          Rule {rec.rule_id} ({rec.rule_approval_status})
        </span>
      </div>
      {editing ? (
        <textarea className="input" rows={3} value={text} onChange={(e) => setText(e.target.value)} aria-label="Recommendation text" />
      ) : (
        <p style={{ fontWeight: 550 }}>{rec.recommendation_text}</p>
      )}
      <p className="small muted" style={{ marginTop: 4 }}><b>Why:</b> {rec.rationale}</p>
      {rec.edited && !editing && <p className="subtle" style={{ marginTop: 2 }}>Originally generated: “{rec.generated_text}”</p>}
      {rec.reviewed_by && (
        <p className="subtle" style={{ marginTop: 4 }}>
          Reviewed by {rec.reviewed_by} · {dt(rec.reviewed_at)}{rec.review_note ? ` · “${rec.review_note}”` : ''}
        </p>
      )}
      {canReview && (
        <div className="row wrap" style={{ marginTop: 8, gap: 6 }}>
          {(editing || rec.review_status !== 'approved') && (
            <input className="input" style={{ flex: 1, minWidth: 200 }} placeholder="Review note (required to reject)"
              value={note} onChange={(e) => { setNote(e.target.value); setNoteError('') }} aria-label="Review note" aria-invalid={!!noteError} />
          )}
          {editing ? (
            <>
              <button className="btn sm success" disabled={m.isPending}
                onClick={() => m.mutate({ recommendation_text: text, review_note: note || undefined, review_status: 'approved' })}>Save & approve</button>
              <button className="btn sm" disabled={m.isPending} onClick={() => m.mutate({ recommendation_text: text, review_note: note || undefined })}>Save</button>
              <button className="btn sm ghost" onClick={async () => {
                if (text !== rec.recommendation_text && !(await confirm({
                  title: 'Discard your changes?', message: 'The edited wording will be lost.', confirmLabel: 'Discard', cancelLabel: 'Keep editing', danger: true,
                }))) return
                setEditing(false)
                setText(rec.recommendation_text)
              }}>Cancel</button>
            </>
          ) : (
            <>
              {rec.review_status !== 'approved' && (
                <button className="btn sm success" disabled={m.isPending} onClick={() => m.mutate({ review_status: 'approved', review_note: note || undefined })}>Approve</button>
              )}
              <button className="btn sm" onClick={() => setEditing(true)}>Edit</button>
              {rec.review_status !== 'rejected' && (
                <button className="btn sm danger" disabled={m.isPending} onClick={async () => {
                  if (!note.trim()) return setNoteError('Add a review note explaining why before rejecting.')
                  setNoteError('')
                  if (await confirm({
                    title: 'Reject this recommendation?',
                    message: <>It will be marked rejected with your note: “{note.trim()}”. You can reopen it later.</>,
                    confirmLabel: 'Reject',
                    danger: true,
                  })) m.mutate({ review_status: 'rejected', review_note: note.trim() })
                }}>Reject</button>
              )}
              {rec.review_status !== 'pending' && (
                <button className="btn sm ghost" disabled={m.isPending} onClick={() => m.mutate({ review_status: 'pending' })}>Reopen</button>
              )}
            </>
          )}
        </div>
      )}
      {noteError && <div className="small" role="alert" style={{ marginTop: 6, color: 'var(--err-ink)' }}>{noteError}</div>}
      {m.error && <div style={{ marginTop: 6 }}><ErrorBox error={m.error} /></div>}
    </div>
  )
}
