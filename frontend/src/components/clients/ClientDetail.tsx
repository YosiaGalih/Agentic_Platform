'use client';

import Link from 'next/link';
import { useMemo, useState } from 'react';

import { api } from '@/lib/api';
import { label } from '@/lib/assetFormat';
import {
  CLIENT_STATUS_LABELS,
  CLIENT_STATUS_TONES,
  describeClientError,
  formatRupiah,
  PROJECT_LIFECYCLE_LABELS,
  PROJECT_STAGE_LABELS,
} from '@/lib/clientFormat';
import { formatDateTime } from '@/lib/format';
import { useApiResource, usePaginatedList } from '@/lib/hooks';
import { canEditClients, canEditQuotes, canReadClients, canReadInvoices } from '@/lib/permissions';
import { isUuid, visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { Client, ClientInvoice, ProjectCard, QuoteSummary } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, LoadingState, PageHeader, Panel, SuccessBanner } from '../ui';
import { ClientForm } from './ClientForm';
import { InvoiceRows } from './InvoiceRows';
import { INVOICES_PATH } from './InvoiceList';
import { LoadMore } from './LoadMore';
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

function ClientProjects({ client }: { client: Client }) {
  const query = useMemo(() => ({ business_unit_id: client.business_unit_id, client_id: client.id, limit: 50 }), [client.business_unit_id, client.id]);
  const projects = usePaginatedList<ProjectCard>('/api/v1/client-projects', query);
  return (
    <Panel title="Proyek">
      {projects.error ? <ErrorBanner message={describeClientError(projects.error)} /> : null}
      {projects.loading ? <LoadingState label="Memuat proyek…" /> : null}
      {!projects.loading && !projects.error && projects.items.length === 0 ? <EmptyState>Belum ada proyek untuk klien ini.</EmptyState> : null}
      <ul className="space-y-2">
        {projects.items.map((project) => (
          <li key={project.id} data-testid="client-project-row" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-white/10 bg-slate-950/40 px-4 py-2 text-sm">
            <div className="min-w-0">
              <Link href={`/clients/projects/${project.id}`} className="font-medium text-white hover:underline">
                {visibleText(project.title)}
              </Link>
              <p className="text-xs text-slate-400">
                {visibleText(project.code)}
                {project.outstanding !== null ? ` · sisa tagihan ${formatRupiah(project.outstanding)}` : ''}
              </p>
            </div>
            <Chip>{visibleText(project.lifecycle === 'OPEN' ? label(PROJECT_STAGE_LABELS, project.stage) : label(PROJECT_LIFECYCLE_LABELS, project.lifecycle))}</Chip>
          </li>
        ))}
      </ul>
      <LoadMore list={projects} />
    </Panel>
  );
}

/** What the client was billed and has not paid off: its issued invoices with the amounts the API computed. The
 * total per client is on the receivables report (Finance); payments are recorded from the project page. */
function ClientReceivables({ client }: { client: Client }) {
  const query = useMemo(
    () => ({ business_unit_id: client.business_unit_id, client_id: client.id, state: 'ISSUED', limit: 50 }),
    [client.business_unit_id, client.id],
  );
  const invoices = usePaginatedList<ClientInvoice>(INVOICES_PATH, query);
  return (
    <Panel title="Piutang">
      {invoices.error ? <ErrorBanner message={describeClientError(invoices.error)} /> : null}
      {invoices.loading ? <LoadingState label="Memuat invoice…" /> : null}
      {!invoices.loading && !invoices.error && invoices.items.length === 0 ? <EmptyState>Tidak ada invoice terbuka untuk klien ini.</EmptyState> : null}
      <InvoiceRows invoices={invoices.items} showClient={false} mayRecord={false} mayVoid={false} onRecord={() => undefined} onVoid={() => undefined} />
      <LoadMore list={invoices} />
    </Panel>
  );
}

/**
 * One client (DESIGN section 12: contacts, quotes, projects, receivables). Contacts are shown only when the API
 * sends them (clients.read); the quotes and projects panels only for clients.read, the open invoices only for
 * clients.invoices.read; editing and archiving only for clients.edit. The API decides every action again.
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
  const mayEdit = canEditClients(me, client.business_unit_id) && !client.erased;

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
      {canReadClients(me, client.business_unit_id) ? <ClientProjects client={client} /> : null}
      {canReadInvoices(me, client.business_unit_id) ? <ClientReceivables client={client} /> : null}
    </div>
  );
}
