'use client';

import { useState } from 'react';

import { apiFetch, setCsrfToken } from '@/lib/api';
import { useBusinessUnit } from '@/lib/businessUnit';
import type { Me } from '@/lib/types';

import { NotificationBell } from './notifications/NotificationBell';
import { SearchBox } from './search/SearchBox';
import { NavList } from './Sidebar';
import { buttonClass, Chip, inputClass } from './ui';

export function Topbar({ me }: { me: Me }) {
  const { selected, select, visibleUnits } = useBusinessUnit();
  const [signingOut, setSigningOut] = useState(false);

  async function signOut() {
    setSigningOut(true);
    try {
      await apiFetch<void>('/api/v1/auth/logout', { method: 'POST', authRedirect: false });
    } catch {
      // Even if the session is already gone, the browser should end up on the login page.
    }
    setCsrfToken(null);
    // Hard navigation (not router.push) so every piece of in-memory client state is discarded,
    // and replace() so "Back" does not return to the signed-out page.
    window.location.replace('/login');
  }

  return (
    <header className="sticky top-0 z-10 border-b border-white/10 bg-slate-950/70 backdrop-blur-sm">
      <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 md:px-6">
        <div className="flex items-center gap-3">
          <details className="relative md:hidden">
            <summary className={buttonClass.secondary}>Menu</summary>
            <div className="absolute left-0 mt-2 w-72 rounded-xl border border-white/10 bg-slate-950 p-3 shadow-xl">
              <NavList me={me} />
            </div>
          </details>
          <label htmlFor="business-unit-select" className="sr-only">
            Unit bisnis
          </label>
          <select
            id="business-unit-select"
            className={`${inputClass} w-56`}
            value={selected}
            onChange={(event) => select(event.target.value)}
          >
            <option value="all">Semua Bisnis</option>
            {visibleUnits.map((unit) => (
              <option key={unit.id} value={unit.id}>
                {unit.name}
              </option>
            ))}
          </select>
        </div>
        <div className="flex min-w-0 items-center gap-3">
          <SearchBox />
          <NotificationBell />
          <div className="min-w-0 text-right">
            <p className="truncate text-sm font-medium text-white" data-testid="current-user-name">
              {me.user.display_name}
            </p>
            <p className="truncate text-xs text-slate-400">{me.user.email}</p>
          </div>
          {me.session.mfa_authenticated ? (
            <Chip tone="success">MFA</Chip>
          ) : (
            <Chip tone="neutral">Tanpa MFA</Chip>
          )}
          <button type="button" className={buttonClass.secondary} onClick={signOut} disabled={signingOut}>
            {signingOut ? 'Keluar…' : 'Keluar'}
          </button>
        </div>
      </div>
    </header>
  );
}
