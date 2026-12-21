'use client';

import { useRouter, useSearchParams } from 'next/navigation';
import { useId, useMemo, useState } from 'react';

import { describeClientError, QUOTE_STATUS_LABELS } from '@/lib/clientFormat';
import { usePaginatedList } from '@/lib/hooks';
import { canEditQuotes, PERMISSIONS } from '@/lib/permissions';
import { useMe } from '@/lib/session';
import type { QuoteStatus, QuoteSummary } from '@/lib/types';

import { buttonClass, EmptyState, ErrorBanner, Forbidden, inputClass, LoadingState, PageHeader, Panel } from '../ui';
import { ClientUnitSelect, useClientUnit } from './ClientUnit';
import { QuoteEditor } from './QuoteEditor';
import { QuoteRows } from './QuoteRows';

const STATUSES: readonly QuoteStatus[] = ['DRAFT', 'PENDING_APPROVAL', 'APPROVED', 'SENT', 'ACCEPTED', 'DECLINED', 'REJECTED', 'WITHDRAWN'];

/**
 * The quotes of a CLIENT_SERVICES unit per status, newest first (DESIGN section 12). `?new=1&client=<id>` opens
 * the editor for a new quote to that client (the client page links here). Names-only readers have no quotes.
 */
export function QuoteList() {
  const me = useMe();
  const router = useRouter();
  const searchParams = useSearchParams();
  const { units, unitId, setUnitId } = useClientUnit(PERMISSIONS.clientsRead);
  const [statusFilter, setStatusFilter] = useState<QuoteStatus | ''>('');
  const [creating, setCreating] = useState(() => searchParams.get('new') === '1');
  const selectId = useId();
  const statusId = useId();
  const query = useMemo(() => ({ business_unit_id: unitId ?? undefined, status: statusFilter || undefined, limit: 50 }), [unitId, statusFilter]);
  const list = usePaginatedList<QuoteSummary>(unitId ? '/api/v1/client-quotes' : null, query);

  if (!unitId) {
    return <Forbidden message="Penawaran terbuka bagi peran yang mengurus klien di unit layanan video klien." />;
  }
  const mayCreate = canEditQuotes(me, unitId);
  return (
    <div className="space-y-6">
      <PageHeader
        title="Penawaran"
        description="Penawaran klien: diajukan Sales, disetujui Owner, lalu dikirim dan dicatat jawabannya."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <ClientUnitSelect id={selectId} units={units} unitId={unitId} onChange={setUnitId} />
            {mayCreate && !creating ? (
              <button type="button" className={buttonClass.primary} onClick={() => setCreating(true)}>
                Penawaran baru
              </button>
            ) : null}
          </div>
        }
      />
      {creating && mayCreate ? (
        <Panel title="Penawaran baru">
          <QuoteEditor
            businessUnitId={unitId}
            clientId={searchParams.get('client')}
            onCancel={() => setCreating(false)}
            onSaved={(quote) => router.push(`/clients/quotes/${quote.id}`)}
          />
        </Panel>
      ) : null}
      <Panel
        actions={
          <div>
            <label htmlFor={statusId} className="sr-only">
              Status penawaran
            </label>
            <select id={statusId} className={`${inputClass} w-56`} value={statusFilter} onChange={(event) => setStatusFilter(event.target.value as QuoteStatus | '')}>
              <option value="">Semua status</option>
              {STATUSES.map((status) => (
                <option key={status} value={status}>
                  {QUOTE_STATUS_LABELS[status]}
                </option>
              ))}
            </select>
          </div>
        }
      >
        {list.error ? <ErrorBanner message={describeClientError(list.error)} /> : null}
        {list.loading ? <LoadingState label="Memuat penawaran…" /> : null}
        {!list.loading && !list.error && list.items.length === 0 ? <EmptyState>Belum ada penawaran.</EmptyState> : null}
        <QuoteRows quotes={list.items} />
        {list.nextCursor ? (
          <div className="mt-3 flex justify-center">
            <button type="button" className={buttonClass.secondary} onClick={() => void list.loadMore()} disabled={list.loadingMore}>
              {list.loadingMore ? 'Memuat…' : 'Muat lebih banyak'}
            </button>
          </div>
        ) : null}
      </Panel>
    </div>
  );
}
