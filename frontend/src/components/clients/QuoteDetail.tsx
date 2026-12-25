'use client';

import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { useCallback, useState } from 'react';

import { api } from '@/lib/api';
import { label } from '@/lib/assetFormat';
import {
  describeClientError,
  formatDate,
  QUOTE_KIND_LABELS,
  QUOTE_STATUS_LABELS,
  QUOTE_STATUS_TONES,
  quoteNumberText,
} from '@/lib/clientFormat';
import { formatDateTime } from '@/lib/format';
import { useApiResource } from '@/lib/hooks';
import { canApproveQuotes, canEditQuotes, isGlobalOwner } from '@/lib/permissions';
import { isUuid, visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { Quote, QuoteStatus } from '@/lib/types';

import { buttonClass, Chip, ErrorBanner, LoadingState, PageHeader, Panel, SuccessBanner } from '../ui';
import { ApproveQuoteDialog } from './ApproveQuoteDialog';
import { ClientResponseDialog } from './ClientResponseDialog';
import { MarkSentDialog } from './MarkSentDialog';
import { QuoteContent } from './QuoteContent';
import { QuoteEditor } from './QuoteEditor';
import { QuoteTimeline } from './QuoteTimeline';
import { QuoteTotals } from './QuoteTotals';

type Dialog = 'approve' | 'sent' | 'response' | null;

/** A changed quote is a new version from these statuses (backend `NEW_VERSION_FROM`), or an edit of a draft. */
const EDITABLE: ReadonlySet<QuoteStatus> = new Set(['DRAFT', 'PENDING_APPROVAL', 'APPROVED', 'SENT', 'REJECTED', 'DECLINED']);
const WITHDRAWABLE: ReadonlySet<QuoteStatus> = new Set(['DRAFT', 'PENDING_APPROVAL', 'APPROVED']);

/** Keeps the open approval dialog in the address, so the step-up sign-in returns to it. */
function rememberApproveDialog(open: boolean) {
  const url = new URL(window.location.href);
  url.searchParams.delete('approve');
  if (open) {
    url.searchParams.set('approve', '1');
  }
  window.history.replaceState(null, '', `${url.pathname}${url.search}${url.hash}`);
}

function Fact({ term, children }: { term: string; children: React.ReactNode }) {
  return (
    <div className="grid gap-1 sm:grid-cols-[10rem_minmax(0,1fr)]">
      <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">{term}</dt>
      <dd className="min-w-0 break-words text-sm text-slate-100">{children}</dd>
    </div>
  );
}

/**
 * One quote (DESIGN section 12): its current version, totals from the API, the actions its status and the
 * reader's permissions allow, and its versions with their PDFs. The API decides every action again; a button
 * shown here is a convenience, not a permission.
 */
export function QuoteDetail({ quoteId }: { quoteId: string }) {
  const me = useMe();
  const searchParams = useSearchParams();
  const valid = isUuid(quoteId);
  const resource = useApiResource<Quote>(valid ? `/api/v1/client-quotes/${quoteId}` : null);
  const [saved, setSaved] = useState<Quote | null>(null);
  const [dialog, setDialog] = useState<Dialog>(() => (searchParams.get('approve') === '1' ? 'approve' : null));
  const [editing, setEditing] = useState(false);
  const [confirmWithdraw, setConfirmWithdraw] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [message, setMessage] = useState<string | null>(null);
  const loaded = resource.data;
  const quote = saved && loaded && saved.id === loaded.id && saved.version >= loaded.version ? saved : (loaded ?? null);

  const openDialog = useCallback((next: Dialog) => {
    setDialog(next);
    rememberApproveDialog(next === 'approve');
  }, []);

  const apply = useCallback(
    (result: Quote, text: string) => {
      setSaved(result);
      setMessage(text);
      setError(undefined);
      openDialog(null);
    },
    [openDialog],
  );

  if (!valid) {
    return <ErrorBanner message="Alamat penawaran tidak valid." />;
  }
  if (resource.error && !quote) {
    return <ErrorBanner message={describeClientError(resource.error)} />;
  }
  if (!quote) {
    return <LoadingState label="Memuat penawaran…" />;
  }

  const version = quote.current_version;
  const unitId = quote.business_unit_id;
  const mayEdit = canEditQuotes(me, unitId);
  const mayApprove = canApproveQuotes(me, unitId);
  const expired = quote.display_status === 'EXPIRED';
  const ownRequest = version.submitted_by?.id === me.user.id && !isGlobalOwner(me);
  const showApprove = dialog === 'approve' && mayApprove && quote.status === 'PENDING_APPROVAL';

  async function command(path: 'submit' | 'withdraw', text: string, current: Quote) {
    setBusy(true);
    setError(undefined);
    setMessage(null);
    try {
      const result = await api.post<Quote>(`/api/v1/client-quotes/${current.id}/${path}`, { expected_version: current.version });
      setConfirmWithdraw(false);
      apply(result, text);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title={visibleText(version.title)}
        description={
          <span>
            <Link href={`/clients/${quote.client.id}`} className="text-violet-300 hover:underline">
              {visibleText(quote.client.display_name)}
            </Link>
            {` · ${QUOTE_KIND_LABELS[quote.kind] ?? quote.kind}`}
          </span>
        }
        actions={<Chip tone={QUOTE_STATUS_TONES[quote.display_status] ?? 'neutral'}>{visibleText(label(QUOTE_STATUS_LABELS, quote.display_status))}</Chip>}
      />
      {message ? <SuccessBanner message={message} /> : null}
      {error ? <ErrorBanner message={describeClientError(error)} /> : null}
      {expired ? (
        <p className="rounded-lg border border-amber-400/30 bg-amber-500/10 px-3 py-2 text-sm text-amber-100">
          Masa berlaku penawaran sudah lewat. Buat versi baru dengan tanggal berlaku baru sebelum diajukan, dikirim, atau diterima.
        </p>
      ) : null}
      <Panel
        title="Ringkasan"
        actions={
          editing ? null : (
            <div className="flex flex-wrap gap-2">
              {mayApprove && quote.status === 'PENDING_APPROVAL' ? (
                <button type="button" className={buttonClass.primary} onClick={() => openDialog('approve')}>
                  Tinjau persetujuan
                </button>
              ) : null}
              {mayEdit && quote.status === 'DRAFT' && !expired ? (
                <button type="button" className={buttonClass.primary} onClick={() => void command('submit', 'Penawaran diajukan ke Owner untuk disetujui.', quote)} disabled={busy}>
                  Ajukan persetujuan
                </button>
              ) : null}
              {mayEdit && quote.status === 'APPROVED' && !expired ? (
                <button type="button" className={buttonClass.primary} onClick={() => openDialog('sent')}>
                  Tandai terkirim
                </button>
              ) : null}
              {mayEdit && quote.status === 'SENT' && !expired ? (
                <button type="button" className={buttonClass.primary} onClick={() => openDialog('response')}>
                  Catat jawaban klien
                </button>
              ) : null}
              {mayEdit && EDITABLE.has(quote.status) ? (
                <button type="button" className={buttonClass.secondary} onClick={() => setEditing(true)}>
                  Ubah penawaran
                </button>
              ) : null}
              {mayEdit && WITHDRAWABLE.has(quote.status) ? (
                <button type="button" className={buttonClass.ghost} onClick={() => setConfirmWithdraw(true)}>
                  Tarik penawaran
                </button>
              ) : null}
            </div>
          )
        }
      >
        <dl className="space-y-2">
          <Fact term="Nomor">
            <span>{quoteNumberText(quote.number)}</span>
          </Fact>
          <Fact term="Versi berlaku">{`Versi ${version.version_no}`}</Fact>
          <Fact term="Proyek klien">{quote.project ? <span>{visibleText(quote.project.code)}</span> : '—'}</Fact>
          <Fact term="Berlaku sampai">{formatDate(version.valid_until)}</Fact>
          <Fact term="Dibuat">{`${visibleText(quote.created_by.display_name)}, ${formatDateTime(quote.created_at)}`}</Fact>
          {version.approved_by ? <Fact term="Disetujui">{`${visibleText(version.approved_by.display_name)}, ${formatDateTime(version.approved_at)}`}</Fact> : null}
        </dl>
        {confirmWithdraw ? (
          <div role="alertdialog" aria-label="Tarik penawaran" className="mt-4 space-y-2 rounded-lg border border-amber-400/30 bg-amber-500/10 p-3 text-sm text-amber-100">
            <p>Penawaran yang ditarik tidak bisa diajukan, dikirim, atau diterima lagi. Riwayat dan PDF-nya tetap tersimpan.</p>
            <div className="flex justify-end gap-2">
              <button type="button" className={buttonClass.secondary} onClick={() => setConfirmWithdraw(false)} disabled={busy}>
                Batal
              </button>
              <button type="button" className={buttonClass.danger} onClick={() => void command('withdraw', 'Penawaran ditarik.', quote)} disabled={busy}>
                {busy ? 'Menarik…' : 'Ya, tarik penawaran'}
              </button>
            </div>
          </div>
        ) : null}
      </Panel>
      {editing ? (
        <Panel title={quote.status === 'DRAFT' ? 'Ubah draf' : 'Versi baru'}>
          <QuoteEditor
            businessUnitId={unitId}
            quote={quote}
            onCancel={() => setEditing(false)}
            onSaved={(result) => {
              setEditing(false);
              apply(result, 'Draf disimpan. Total di bawah dihitung oleh sistem.');
            }}
          />
        </Panel>
      ) : (
        <>
          <Panel title="Isi penawaran">
            <QuoteContent version={version} />
          </Panel>
          <Panel title="Total">
            <QuoteTotals version={version} />
          </Panel>
        </>
      )}
      <QuoteTimeline quote={quote} />
      {showApprove ? (
        <ApproveQuoteDialog quote={quote} ownRequest={ownRequest} onCancel={() => openDialog(null)} onDecided={apply} />
      ) : null}
      {dialog === 'sent' ? (
        <MarkSentDialog quote={quote} onCancel={() => openDialog(null)} onDone={(result) => apply(result, 'Penawaran dicatat terkirim.')} />
      ) : null}
      {dialog === 'response' ? <ClientResponseDialog quote={quote} onCancel={() => openDialog(null)} onDone={apply} /> : null}
    </div>
  );
}
