'use client';

import type { ReactNode } from 'react';

import { describeApiError } from '@/lib/api';
import { BusinessUnitProvider } from '@/lib/businessUnit';
import { useSession } from '@/lib/session';

import { Sidebar } from './Sidebar';
import { Topbar } from './Topbar';
import { buttonClass } from './ui';

function FullScreenMessage({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-screen items-center justify-center p-6">
      <div role="status" aria-live="polite" className="text-center text-sm text-slate-300">
        {children}
      </div>
    </div>
  );
}

/**
 * Authenticated layout. Rendering here is purely presentational: if /api/v1/me
 * says the visitor is not signed in, the API client has already redirected to
 * the login page. Every request is still authorized by the API.
 */
export function AppShell({ children }: { children: ReactNode }) {
  const { state, refresh } = useSession();

  if (state.status === 'loading') {
    return <FullScreenMessage>Memuat sesi…</FullScreenMessage>;
  }
  if (state.status === 'redirecting') {
    return <FullScreenMessage>Mengalihkan ke halaman masuk…</FullScreenMessage>;
  }
  if (state.status === 'error') {
    return (
      <FullScreenMessage>
        <p className="mb-3">Gagal memuat sesi. {describeApiError(state.error)}</p>
        <button type="button" className={buttonClass.secondary} onClick={refresh}>
          Coba lagi
        </button>
      </FullScreenMessage>
    );
  }

  const { me } = state;
  return (
    <BusinessUnitProvider visibleUnits={me.business_units}>
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:absolute focus:left-4 focus:top-4 focus:z-50 focus:rounded-lg focus:bg-violet-600 focus:px-3 focus:py-2 focus:text-white"
      >
        Lewati ke konten utama
      </a>
      <div className="flex min-h-screen">
        <Sidebar me={me} />
        <div className="flex min-w-0 flex-1 flex-col">
          <Topbar me={me} />
          <main id="main-content" className="flex-1 px-4 py-6 md:px-8">
            {children}
          </main>
        </div>
      </div>
    </BusinessUnitProvider>
  );
}
