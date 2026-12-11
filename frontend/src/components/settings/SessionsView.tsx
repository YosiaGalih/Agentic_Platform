'use client';

import { useState } from 'react';

import { api, describeApiError } from '@/lib/api';
import { formatDateTime } from '@/lib/format';
import { useApiResource } from '@/lib/hooks';
import type { SessionInfo } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, LoadingState, PageHeader, Panel, SuccessBanner } from '../ui';

export function SessionsView() {
  const sessions = useApiResource<{ items: SessionInfo[] }>('/api/v1/sessions', undefined, { keepPreviousData: true });
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(undefined);
  const [message, setMessage] = useState<string | null>(null);

  async function revoke(id: string) {
    setBusyId(id);
    setError(undefined);
    setMessage(null);
    try {
      await api.post<void>(`/api/v1/sessions/${encodeURIComponent(id)}/revoke`);
      setMessage('Sesi berhasil dicabut.');
      sessions.reload();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusyId(null);
    }
  }

  async function revokeOthers() {
    setBusyId('others');
    setError(undefined);
    setMessage(null);
    try {
      const result = await api.post<{ revoked: number }>('/api/v1/sessions/revoke-others');
      setMessage(
        result.revoked > 0 ? `${result.revoked} sesi lain berhasil dicabut.` : 'Tidak ada sesi lain yang aktif.',
      );
      sessions.reload();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusyId(null);
    }
  }

  const items = sessions.data?.items ?? [];
  const otherSessions = items.filter((item) => !item.current);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Sesi Login"
        description="Perangkat yang sedang masuk ke akun Anda. Cabut sesi yang tidak Anda kenali."
        actions={
          <button
            type="button"
            className={buttonClass.danger}
            onClick={() => void revokeOthers()}
            disabled={busyId !== null || otherSessions.length === 0}
          >
            Keluar dari semua perangkat lain
          </button>
        }
      />
      {error ? <ErrorBanner message={describeApiError(error)} /> : null}
      {message ? <SuccessBanner message={message} /> : null}
      <Panel title="Sesi aktif" titleId="sessions-heading">
        {sessions.error ? (
          <ErrorBanner message={describeApiError(sessions.error)} />
        ) : !sessions.data ? (
          <LoadingState label="Memuat sesi…" />
        ) : items.length === 0 ? (
          <EmptyState>Tidak ada sesi aktif.</EmptyState>
        ) : (
          <ul className="divide-y divide-white/5" aria-busy={sessions.loading}>
            {items.map((item) => (
              <li key={item.id} className="flex flex-wrap items-start justify-between gap-3 py-4">
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    {item.current ? <Chip tone="violet">Sesi ini</Chip> : null}
                    {item.mfa_authenticated ? <Chip tone="success">MFA</Chip> : <Chip tone="neutral">Tanpa MFA</Chip>}
                    <span className="text-xs text-slate-400">IP {item.ip_address ?? 'tidak diketahui'}</span>
                  </div>
                  <p className="max-w-xl truncate text-sm text-slate-200" title={item.user_agent ?? undefined}>
                    {item.user_agent ?? 'Perangkat tidak dikenal'}
                  </p>
                  <p className="text-xs text-slate-400">
                    Masuk {formatDateTime(item.created_at)} · Aktivitas terakhir {formatDateTime(item.last_seen_at)} ·
                    Berakhir {formatDateTime(item.expires_at)}
                  </p>
                </div>
                {item.current ? (
                  <span className="text-xs text-slate-500">Gunakan tombol Keluar untuk sesi ini</span>
                ) : (
                  <button
                    type="button"
                    className={buttonClass.secondary}
                    onClick={() => void revoke(item.id)}
                    disabled={busyId !== null}
                  >
                    {busyId === item.id ? 'Mencabut…' : 'Cabut sesi'}
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}
      </Panel>
    </div>
  );
}
