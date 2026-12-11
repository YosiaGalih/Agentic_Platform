'use client';

import { useState, type FormEvent } from 'react';

import { describeApiError } from '@/lib/api';
import { formatDateTime, OUTCOME_TONES, shortId } from '@/lib/format';
import { usePaginatedList } from '@/lib/hooks';
import { businessUnitName, PERMISSIONS } from '@/lib/permissions';
import { useMe, useSession } from '@/lib/session';
import type { AuditEntry, AuditOutcome } from '@/lib/types';

import {
  buttonClass,
  Chip,
  EmptyState,
  ErrorBanner,
  Forbidden,
  inputClass,
  labelClass,
  LoadingState,
  PageHeader,
  Panel,
} from '../ui';

const OUTCOME_LABELS: Record<AuditOutcome, string> = {
  SUCCESS: 'Berhasil',
  DENIED: 'Ditolak',
  FAILED: 'Gagal',
};

const ACTION_PATTERN = /^[a-z0-9_.]{1,100}$/;

/** Read-only, append-only audit trail (DESIGN.md §8). Requires the GLOBAL `audit.read` permission. */
export function AuditView() {
  const me = useMe();
  const { hasGlobal } = useSession();
  const canRead = hasGlobal(PERMISSIONS.auditRead);
  const [actionInput, setActionInput] = useState('');
  const [action, setAction] = useState('');
  const [outcome, setOutcome] = useState<AuditOutcome | ''>('');
  const [actionInvalid, setActionInvalid] = useState(false);

  const list = usePaginatedList<AuditEntry>(canRead ? '/api/v1/audit-logs' : null, {
    action: action || undefined,
    outcome: outcome || undefined,
    limit: 50,
  });

  if (!canRead) {
    return (
      <>
        <PageHeader title="Audit Log" />
        <Forbidden />
      </>
    );
  }

  function applyFilter(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const value = actionInput.trim();
    if (value && !ACTION_PATTERN.test(value)) {
      setActionInvalid(true);
      return;
    }
    setActionInvalid(false);
    setAction(value);
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Audit Log"
        description="Catatan append-only untuk login, perubahan akses, penolakan otorisasi, dan pembuatan task. Setiap entri dirantai dengan HMAC untuk deteksi perubahan."
      />
      <Panel title="Filter" titleId="audit-filter-heading">
        <form className="grid gap-4 md:grid-cols-[2fr_1fr_auto]" onSubmit={applyFilter}>
          <div>
            <label htmlFor="audit-action" className={labelClass}>
              Aksi (persis, mis. task.create)
            </label>
            <input
              id="audit-action"
              className={inputClass}
              value={actionInput}
              maxLength={100}
              placeholder="auth.login"
              aria-invalid={actionInvalid}
              aria-describedby={actionInvalid ? 'audit-action-error' : undefined}
              onChange={(event) => setActionInput(event.target.value)}
            />
            {actionInvalid ? (
              <p id="audit-action-error" className="mt-1 text-xs text-rose-300">
                Gunakan huruf kecil, angka, titik, atau garis bawah.
              </p>
            ) : null}
          </div>
          <div>
            <label htmlFor="audit-outcome" className={labelClass}>
              Hasil
            </label>
            <select
              id="audit-outcome"
              className={inputClass}
              value={outcome}
              onChange={(event) => setOutcome(event.target.value as AuditOutcome | '')}
            >
              <option value="">Semua hasil</option>
              {(Object.keys(OUTCOME_LABELS) as AuditOutcome[]).map((value) => (
                <option key={value} value={value}>
                  {OUTCOME_LABELS[value]}
                </option>
              ))}
            </select>
          </div>
          <div className="flex items-end">
            <button type="submit" className={buttonClass.secondary}>
              Terapkan
            </button>
          </div>
        </form>
      </Panel>

      <Panel title="Entri audit" titleId="audit-entries-heading">
        {list.loading ? (
          <LoadingState label="Memuat audit log…" />
        ) : list.error ? (
          <ErrorBanner message={describeApiError(list.error)} />
        ) : list.items.length === 0 ? (
          <EmptyState>Tidak ada entri audit untuk filter ini.</EmptyState>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[960px] text-left text-sm">
              <caption className="sr-only">Daftar entri audit, terbaru lebih dahulu</caption>
              <thead className="text-xs uppercase tracking-wide text-slate-400">
                <tr>
                  <th scope="col" className="py-2 pr-4 font-medium">
                    Waktu
                  </th>
                  <th scope="col" className="py-2 pr-4 font-medium">
                    Aksi
                  </th>
                  <th scope="col" className="py-2 pr-4 font-medium">
                    Hasil
                  </th>
                  <th scope="col" className="py-2 pr-4 font-medium">
                    Aktor
                  </th>
                  <th scope="col" className="py-2 pr-4 font-medium">
                    Unit
                  </th>
                  <th scope="col" className="py-2 pr-4 font-medium">
                    Resource
                  </th>
                  <th scope="col" className="py-2 pr-4 font-medium">
                    Alasan
                  </th>
                  <th scope="col" className="py-2 pr-4 font-medium">
                    ID permintaan
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/5" data-testid="audit-rows">
                {list.items.map((entry) => (
                  <tr key={entry.id} data-action={entry.action} className="align-top">
                    <td className="whitespace-nowrap py-2 pr-4 text-slate-300">{formatDateTime(entry.occurred_at)}</td>
                    <td className="py-2 pr-4 font-mono text-xs text-white">{entry.action}</td>
                    <td className="py-2 pr-4">
                      <Chip tone={OUTCOME_TONES[entry.outcome] ?? 'neutral'}>
                        {OUTCOME_LABELS[entry.outcome] ?? entry.outcome}
                      </Chip>
                    </td>
                    <td className="py-2 pr-4 text-slate-300">
                      {entry.actor_type}
                      {entry.actor_user_id ? (
                        <span className="block font-mono text-xs text-slate-500" title={entry.actor_user_id}>
                          {shortId(entry.actor_user_id)}
                        </span>
                      ) : null}
                    </td>
                    <td className="py-2 pr-4 text-slate-300">{businessUnitName(me, entry.business_unit_id)}</td>
                    <td className="py-2 pr-4 text-slate-300">
                      {entry.resource_type}
                      {entry.resource_id ? (
                        <span className="block font-mono text-xs text-slate-500" title={entry.resource_id}>
                          {shortId(entry.resource_id)}
                        </span>
                      ) : null}
                    </td>
                    <td className="py-2 pr-4 font-mono text-xs text-slate-300">{entry.reason_code ?? '—'}</td>
                    <td className="py-2 pr-4">
                      <span className="font-mono text-xs text-slate-500" title={entry.request_id ?? undefined}>
                        {shortId(entry.request_id)}
                      </span>
                      {entry.metadata && Object.keys(entry.metadata).length > 0 ? (
                        <details className="mt-1">
                          <summary className="cursor-pointer text-xs text-slate-400">Metadata</summary>
                          {/* Rendered as text only; metadata is server-redacted but still untrusted. */}
                          <pre className="mt-1 max-w-xs overflow-x-auto whitespace-pre-wrap break-all rounded bg-slate-950/60 p-2 text-[11px] text-slate-300">
                            {JSON.stringify(entry.metadata, null, 2)}
                          </pre>
                        </details>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {list.loadMoreError ? (
          <div className="mt-3">
            <ErrorBanner message={describeApiError(list.loadMoreError)} />
          </div>
        ) : null}
        {list.nextCursor ? (
          <div className="mt-4 flex justify-center">
            <button
              type="button"
              className={buttonClass.secondary}
              disabled={list.loadingMore}
              onClick={() => void list.loadMore()}
            >
              {list.loadingMore ? 'Memuat…' : 'Muat lagi'}
            </button>
          </div>
        ) : null}
      </Panel>
    </div>
  );
}
