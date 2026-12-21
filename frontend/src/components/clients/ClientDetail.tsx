'use client';

import Link from 'next/link';
import { useMemo, useState } from 'react';

import { api } from '@/lib/api';
import { label } from '@/lib/assetFormat';
import { CLIENT_STATUS_LABELS, CLIENT_STATUS_TONES, describeClientError } from '@/lib/clientFormat';
import { formatDateTime } from '@/lib/format';
import { useApiResource, usePaginatedList } from '@/lib/hooks';
import { canEditClients, canEditQuotes, canReadClients } from '@/lib/permissions';
import { isUuid, visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { Client, QuoteSummary } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, LoadingState, PageHeader, Panel, SuccessBanner } from '../ui';
import { ClientForm } from './ClientForm';
import { QuoteRows } from './QuoteRows';

function Detail({ term, value }: { term: string; value: string | null }) {
  return (
    <div className="grid gap-1 sm:grid-cols-[10rem_minmax(0,1fr)]">
      <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">{term}</dt>
      <dd className="whitespace-pre-wrap break-words text-sm text-slate-100">{value ? visibleText(value) : '—'}</dd>
    </div>
  );
}

function ClientQuotes({ client }: { client: Client }) {
  const me = useMe();
  const query = useMemo(() => ({ client_id: client.id, limit: 50 }), [client.id]);
  const quotes = usePaginatedList<QuoteSummary>('/api/v1/client-quotes', query);
  const mayQuote = canEditQuotes(me, client.business_unit_id) && client.status === 'ACTIVE';
  return (
    <Panel
      title="Penawaran"
      actions={
        mayQuote ? (
          <Link className={buttonClass.primary} href={`/clients/quotes?new=1&client=${client.id}`}>
            Buat penawaran
          </Link>
        ) : null
      }
    >
      {quotes.error ? <ErrorBanner message={describeClientError(quotes.error)} /> : null}
      {quotes.loading ? <LoadingState label="Memuat penawaran…" /> : null}
      {!quotes.loading && !quotes.error && quotes.items.length === 0 ? <EmptyState>Belum ada penawaran untuk klien ini.</EmptyState> : null}
      <QuoteRows quotes={quotes.items} showClient={false} />
    </Panel>
  );
}

/**
 * One client. Contacts are shown only when the API sends them (clients.read); the quotes panel only for
 * clients.read; editing and archiving only for clients.edit. The API decides every action again.
 */
export function ClientDetail({ clientId }: { clientId: string }) {
  const me = useMe();
  const valid = isUuid(clientId);
  const resource = useApiResource<Client>(valid ? `/api/v1/clients/${clientId}` : null);
  const [saved, setSaved] = useState<Client | null>(null);
  const [editing, setEditing] = useState(false);
  const [confirmArchive, setConfirmArchive] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [message, setMessage] = useState<string | null>(null);
  const client = saved && saved.id === resource.data?.id && saved.version >= resource.data.version ? saved : resource.data;

  if (!valid) {
    return <ErrorBanner message="Alamat klien tidak valid." />;
  }
  if (resource.error) {
    return <ErrorBanner message={describeClientError(resource.error)} />;
  }
  if (!client) {
    return <LoadingState label="Memuat klien…" />;
  }
  const mayEdit = canEditClients(me, client.business_unit_id);

  async function archive(current: Client) {
    setBusy(true);
    setError(undefined);
    try {
      const result = await api.post<Client>(`/api/v1/clients/${current.id}/archive`, { expected_version: current.version });
      setSaved(result);
      setConfirmArchive(false);
      setMessage('Klien diarsipkan.');
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title={visibleText(client.display_name)}
        description={`Dibuat oleh ${visibleText(client.created_by.display_name)}, ${formatDateTime(client.created_at)}`}
        actions={<Chip tone={CLIENT_STATUS_TONES[client.status] ?? 'neutral'}>{visibleText(label(CLIENT_STATUS_LABELS, client.status))}</Chip>}
      />
      {message ? <SuccessBanner message={message} /> : null}
      {error ? <ErrorBanner message={describeClientError(error)} /> : null}
      {client.details ? (
        <Panel
          title="Kontak"
          actions={
            mayEdit && !editing ? (
              <div className="flex flex-wrap gap-2">
                <button type="button" className={buttonClass.secondary} onClick={() => setEditing(true)}>
                  Ubah data klien
                </button>
                {client.status === 'ACTIVE' ? (
                  <button type="button" className={buttonClass.secondary} onClick={() => setConfirmArchive(true)}>
                    Arsipkan klien
                  </button>
                ) : null}
              </div>
            ) : null
          }
        >
          {editing ? (
            <ClientForm
              key={client.version}
              businessUnitId={client.business_unit_id}
              client={client}
              onCancel={() => setEditing(false)}
              onSaved={(result) => {
                setSaved(result);
                setEditing(false);
                setMessage('Data klien disimpan.');
              }}
            />
          ) : (
            <dl className="space-y-2">
              <Detail term="Nama kontak" value={client.details.contact_name} />
              <Detail term="Telepon" value={client.details.phone} />
              <Detail term="Email" value={client.details.email} />
              <Detail term="Alamat penagihan" value={client.details.billing_address} />
              <Detail term="NPWP" value={client.details.npwp} />
              <Detail term="Catatan" value={client.details.note} />
            </dl>
          )}
          {confirmArchive ? (
            <div role="alertdialog" aria-label="Arsipkan klien" className="mt-4 space-y-2 rounded-lg border border-amber-400/30 bg-amber-500/10 p-3 text-sm text-amber-100">
              <p>Klien yang diarsipkan tidak bisa diberi penawaran baru. Penawaran dan proyek yang ada tetap tersimpan.</p>
              <div className="flex justify-end gap-2">
                <button type="button" className={buttonClass.secondary} onClick={() => setConfirmArchive(false)} disabled={busy}>
                  Batal
                </button>
                <button type="button" className={buttonClass.danger} onClick={() => void archive(client)} disabled={busy}>
                  {busy ? 'Mengarsipkan…' : 'Ya, arsipkan'}
                </button>
              </div>
            </div>
          ) : null}
        </Panel>
      ) : null}
      {canReadClients(me, client.business_unit_id) ? <ClientQuotes client={client} /> : null}
    </div>
  );
}
