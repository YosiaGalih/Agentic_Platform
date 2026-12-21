'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useId, useMemo, useState } from 'react';

import { label } from '@/lib/assetFormat';
import { CLIENT_STATUS_LABELS, CLIENT_STATUS_TONES, describeClientError } from '@/lib/clientFormat';
import { usePaginatedList } from '@/lib/hooks';
import { canEditClients, PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { Client, ClientStatus } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, Forbidden, inputClass, LoadingState, PageHeader, Panel } from '../ui';
import { ClientForm } from './ClientForm';
import { ClientUnitSelect, useClientUnit } from './ClientUnit';

function ClientRow({ client }: { client: Client }) {
  const details = client.details;
  const contact = details ? [details.contact_name, details.phone, details.email].filter((part): part is string => Boolean(part)) : [];
  return (
    <li data-testid="client-row" data-client-id={client.id}>
      <Link
        href={`/clients/${client.id}`}
        className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/10 bg-slate-950/40 px-4 py-3 hover:border-violet-400/40 hover:bg-white/5"
      >
        <div className="min-w-0">
          <p className="truncate font-medium text-white">{visibleText(client.display_name)}</p>
          {contact.length > 0 ? (
            <p className="mt-1 truncate text-xs text-slate-400">{contact.map((part) => visibleText(part)).join(' · ')}</p>
          ) : null}
        </div>
        <Chip tone={CLIENT_STATUS_TONES[client.status] ?? 'neutral'}>{visibleText(label(CLIENT_STATUS_LABELS, client.status))}</Chip>
      </Link>
    </li>
  );
}

/**
 * The clients of a CLIENT_SERVICES unit. A names-only reader (clients.summary.read: the Administrator) gets
 * names and statuses; contacts come only with clients.read, because the API sends `details: null` otherwise.
 */
export function ClientList() {
  const me = useMe();
  const router = useRouter();
  const { units, unitId, setUnitId } = useClientUnit(PERMISSIONS.clientsSummaryRead);
  const [statusFilter, setStatusFilter] = useState<ClientStatus | ''>('ACTIVE');
  const [creating, setCreating] = useState(false);
  const selectId = useId();
  const statusId = useId();
  const query = useMemo(() => ({ business_unit_id: unitId ?? undefined, status: statusFilter || undefined, limit: 50 }), [unitId, statusFilter]);
  const list = usePaginatedList<Client>(unitId ? '/api/v1/clients' : null, query);

  if (!unitId) {
    return <Forbidden message="Menu Klien terbuka bagi peran yang dapat melihat klien di unit layanan video klien." />;
  }
  const mayCreate = canEditClients(me, unitId);
  return (
    <div className="space-y-6">
      <PageHeader
        title="Klien"
        description="Klien layanan video. Kontak hanya terlihat oleh peran yang mengurus klien."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <ClientUnitSelect id={selectId} units={units} unitId={unitId} onChange={setUnitId} />
            {mayCreate && !creating ? (
              <button type="button" className={buttonClass.primary} onClick={() => setCreating(true)}>
                Klien baru
              </button>
            ) : null}
          </div>
        }
      />
      {creating ? (
        <Panel title="Klien baru">
          <ClientForm
            businessUnitId={unitId}
            onCancel={() => setCreating(false)}
            onSaved={(client) => router.push(`/clients/${client.id}`)}
          />
        </Panel>
      ) : null}
      <Panel
        actions={
          <div>
            <label htmlFor={statusId} className="sr-only">
              Status klien
            </label>
            <select id={statusId} className={`${inputClass} w-44`} value={statusFilter} onChange={(event) => setStatusFilter(event.target.value as ClientStatus | '')}>
              <option value="ACTIVE">Aktif</option>
              <option value="ARCHIVED">Diarsipkan</option>
              <option value="">Semua status</option>
            </select>
          </div>
        }
      >
        {list.error ? <ErrorBanner message={describeClientError(list.error)} /> : null}
        {list.loading ? <LoadingState label="Memuat klien…" /> : null}
        {!list.loading && !list.error && list.items.length === 0 ? <EmptyState>Belum ada klien.</EmptyState> : null}
        <ul className="space-y-2">
          {list.items.map((client) => (
            <ClientRow key={client.id} client={client} />
          ))}
        </ul>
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
