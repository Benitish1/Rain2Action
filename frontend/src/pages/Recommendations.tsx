import { useQuery } from '@tanstack/react-query'
import { useSearchParams } from 'react-router-dom'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'
import { Alert, Card, ErrorBox, Loading } from '../components/ui'
import { RecommendationItem } from '../components/RecommendationItem'

const CATS = ['Monitoring', 'Drainage', 'Landslide preparedness', 'Antecedent conditions', 'Infrastructure access', 'Critical facilities', 'Communication']

export default function Recommendations() {
  const { user, can } = useAuth()
  const [sp, setSp] = useSearchParams()
  const status = sp.get('status') ?? 'pending'
  const category = sp.get('category') ?? ''
  const q = useQuery({
    queryKey: ['recommendations', status, category],
    queryFn: () => api('/recommendations', { params: { status: status === 'all' ? undefined : status, category } }),
  })
  const set = (k: string, v: string) => {
    const n = new URLSearchParams(sp)
    v ? n.set(k, v) : n.delete(k)
    setSp(n, { replace: true })
  }
  return (
    <>
      <div className="page-head">
        <div className="grow">
          <h1>Recommendation review</h1>
          <p>Preparedness suggestions generated from the rule table for the latest assessment. Review, edit, approve or reject each one before it is shared.</p>
        </div>
      </div>
      <Alert level="warning" title="Rule wording is a draft">
        The recommendation rules were written for the prototype and need approval by MINEMA and Meteo Rwanda. Approving an item here records your
        review; it does not publish anything. External advisories follow institutional procedures.
      </Alert>
      {user?.role === 'district_authority' && <Alert level="info">Showing recommendations for {user.area_name} District only.</Alert>}
      {!can('review_recommendations') && <Alert level="info">Your role can view recommendations but not review them.</Alert>}
      <div className="row wrap">
        <div className="tabs" role="tablist">
          {['pending', 'approved', 'rejected', 'all'].map((s) => (
            <button key={s} role="tab" aria-selected={status === s} className={status === s ? 'on' : ''} onClick={() => set('status', s)}>
              {s[0].toUpperCase() + s.slice(1)}
              {q.data?.counts && s !== 'all' && status === 'all' ? ` (${q.data.counts[s] ?? 0})` : ''}
            </button>
          ))}
        </div>
        <select className="input" value={category} onChange={(e) => set('category', e.target.value)} aria-label="Category">
          <option value="">All categories</option>
          {CATS.map((c) => <option key={c}>{c}</option>)}
        </select>
      </div>
      {q.isLoading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : (
        <Card title={`${q.data.total} recommendation${q.data.total === 1 ? '' : 's'}`} subtitle="Sorted by assessed likelihood, then priority">
          {q.data.items.length === 0 ? <div className="empty">Nothing here.</div> :
            q.data.items.slice(0, 150).map((r: any) => <RecommendationItem key={r.recommendation_id} rec={r} showArea />)}
          {q.data.items.length > 150 && <p className="subtle" style={{ marginTop: 8 }}>Showing the first 150. Filter by category to narrow the list.</p>}
        </Card>
      )}
    </>
  )
}
