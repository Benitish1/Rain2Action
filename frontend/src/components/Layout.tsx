import { Suspense } from 'react'
import { NavLink, Outlet, useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'
import { useTheme } from '../lib/theme'
import { useConfirm } from './Confirm'
import { QuickSearch } from './QuickSearch'
import { Icon, Loading } from './ui'

type Item = { to: string; label: string; icon: string; perm?: string; badge?: number }

export function Layout() {
  const { user, logout, can } = useAuth()
  const { theme, toggle } = useTheme()
  const nav = useNavigate()
  const confirm = useConfirm()
  const signOut = async () => {
    const ok = await confirm({
      title: 'Sign out of Rain2Action?',
      message: 'You will need your email and password to sign in again.',
      confirmLabel: 'Sign out',
      danger: true,
    })
    if (ok) logout()
  }
  const health = useQuery({ queryKey: ['health'], queryFn: () => api('/health'), staleTime: 300_000 })
  const notes = useQuery({ queryKey: ['notifications'], queryFn: () => api('/notifications'), refetchInterval: 60_000 })
  const pending = notes.data?.counts?.pending ?? 0

  const sections: { title: string; items: Item[] }[] = [
    {
      title: 'Situation',
      items: [
        { to: '/', label: 'Dashboard', icon: 'dashboard' },
        { to: '/map', label: 'Risk map', icon: 'map' },
        { to: '/exposure', label: 'Exposure', icon: 'home', perm: 'view_details' },
        { to: '/recommendations', label: 'Recommendations', icon: 'check', perm: 'view_recommendations' },
        { to: '/reports', label: 'Community reports', icon: 'report' },
        { to: '/notifications', label: 'Notifications', icon: 'bell', badge: pending },
      ],
    },
    {
      title: 'Analysis',
      items: [
        { to: '/rainfall', label: 'Rainfall analysis', icon: 'rain' },
        { to: '/scenarios', label: 'Scenario simulator', icon: 'sliders', perm: 'run_scenarios' },
        { to: '/history', label: 'Historical validation', icon: 'history', perm: 'view_details' },
        { to: '/models', label: 'Model performance', icon: 'model', perm: 'view_models' },
      ],
    },
    {
      title: 'Administration',
      items: [
        { to: '/data', label: 'Data management', icon: 'data', perm: 'view_data_management' },
        { to: '/users', label: 'Users', icon: 'users', perm: 'manage_users' },
        { to: '/audit', label: 'Audit log', icon: 'shield', perm: 'view_audit' },
      ],
    },
  ]

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <img src="/favicon.svg" width={30} height={30} alt="" />
          <div>
            <div className="brand-name">Rain2Action AI</div>
            <div className="brand-sub">Rainfall impact decision support</div>
          </div>
        </div>
        {sections.map((s) => {
          const items = s.items.filter((i) => !i.perm || can(i.perm))
          if (!items.length) return null
          return (
            <nav className="nav" key={s.title} aria-label={s.title}>
              <div className="nav-section">{s.title}</div>
              {items.map((i) => (
                <NavLink key={i.to} to={i.to} end={i.to === '/'}>
                  <Icon name={i.icon} />
                  {i.label}
                  {!!i.badge && <span className="badge count">{i.badge}</span>}
                </NavLink>
              ))}
            </nav>
          )
        })}
        <div className="sidebar-foot">
          Prototype v0.2 · Rwanda
          <br />
          Not an official warning service
        </div>
      </aside>
      <div className="main">
        {health.data?.demo_mode && (
          <div className="demo-banner">
            <Icon name="warning" size={16} />
            <span>
              <b>Demonstration mode.</b> Rainfall, forecasts and impact records are <b>simulated</b>. Boundaries, terrain
              and population are real public datasets. Platform date: {health.data.reference_date}.
            </span>
          </div>
        )}
        <header className="topbar">
          <button className="search-trigger" onClick={() => window.dispatchEvent(new Event('r2a-search'))}>
            <Icon name="search" size={16} />
            <span>Search sectors, districts…</span>
            <kbd>Ctrl K</kbd>
          </button>
          <div className="spacer" />
          <button className="btn ghost" onClick={toggle} aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
            title={theme === 'dark' ? 'Light theme' : 'Dark theme'}>
            <Icon name={theme === 'dark' ? 'sun' : 'moon'} />
          </button>
          <button className="btn ghost" onClick={() => nav('/notifications')} aria-label={`Notifications, ${pending} pending`}>
            <Icon name="bell" />
            {pending > 0 && <span className="badge count">{pending}</span>}
          </button>
          <span className="avatar" aria-hidden="true">{initials(user?.full_name)}</span>
          <div className="col who" style={{ gap: 0 }}>
            <b style={{ fontSize: 13 }}>{user?.full_name}</b>
            <span className="subtle">
              {user?.role_label}
              {user?.area_name ? ` · ${user.area_name}` : ''}
            </span>
          </div>
          <button className="btn sm" onClick={signOut}>
            <Icon name="logout" size={16} /> Sign out
          </button>
        </header>
        <main className="content">
          <QuickSearch />
          <Suspense fallback={<Loading />}>
            <Outlet />
          </Suspense>
        </main>
      </div>
    </div>
  )
}

function initials(name?: string) {
  return (name ?? '?').split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]?.toUpperCase()).join('')
}
