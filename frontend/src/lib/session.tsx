'use client';

import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';

import { ApiError, apiFetch, setCsrfToken } from './api';
import { busWith, hasAnyBu, hasGlobal, hasInBu } from './permissions';
import type { Me, MeBusinessUnit } from './types';

type SessionState =
  | { status: 'loading' }
  | { status: 'authenticated'; me: Me }
  | { status: 'redirecting' }
  | { status: 'error'; error: unknown };

type SettledState = Exclude<SessionState, { status: 'loading' }>;

const LOADING: SessionState = { status: 'loading' };

export interface SessionContextValue {
  state: SessionState;
  me: Me | null;
  csrfToken: string | null;
  /** Re-fetches `/api/v1/me` (e.g. after a transient error). */
  refresh: () => void;
  hasGlobal: (permission: string) => boolean;
  hasInBu: (permission: string, businessUnitId: string) => boolean;
  hasAnyBu: (permission: string) => boolean;
  busWith: (permission: string) => MeBusinessUnit[];
}

const SessionContext = createContext<SessionContextValue | null>(null);

/**
 * Loads `/api/v1/me` once per mount (and on `refresh`). The session cookie is
 * HttpOnly; the only credential the UI holds is the CSRF token from `/me`.
 * `loading` is derived from whether the settled result belongs to the current
 * request, so no state is set synchronously inside the effect.
 */
export function SessionProvider({ children }: { children: ReactNode }) {
  const [version, setVersion] = useState(0);
  const [settled, setSettled] = useState<{ version: number; state: SettledState } | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    apiFetch<Me>('/api/v1/me', { signal: controller.signal })
      .then((me) => {
        setCsrfToken(me.csrf_token);
        setSettled({ version, state: { status: 'authenticated', me } });
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) {
          return;
        }
        setCsrfToken(null);
        if (error instanceof ApiError && error.status === 401) {
          // apiFetch has already navigated to the login page.
          setSettled({ version, state: { status: 'redirecting' } });
          return;
        }
        setSettled({ version, state: { status: 'error', error } });
      });
    return () => controller.abort();
  }, [version]);

  const refresh = useCallback(() => setVersion((value) => value + 1), []);

  const state: SessionState = settled && settled.version === version ? settled.state : LOADING;

  const value = useMemo<SessionContextValue>(() => {
    const me = state.status === 'authenticated' ? state.me : null;
    return {
      state,
      me,
      csrfToken: me?.csrf_token ?? null,
      refresh,
      hasGlobal: (permission) => hasGlobal(me, permission),
      hasInBu: (permission, businessUnitId) => hasInBu(me, permission, businessUnitId),
      hasAnyBu: (permission) => hasAnyBu(me, permission),
      busWith: (permission) => busWith(me, permission),
    };
  }, [state, refresh]);

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionContextValue {
  const context = useContext(SessionContext);
  if (!context) {
    throw new Error('useSession must be used inside <SessionProvider>');
  }
  return context;
}

/** For pages rendered inside the authenticated shell, where `me` is guaranteed. */
export function useMe(): Me {
  const { me } = useSession();
  if (!me) {
    throw new Error('useMe called before the session was loaded');
  }
  return me;
}
