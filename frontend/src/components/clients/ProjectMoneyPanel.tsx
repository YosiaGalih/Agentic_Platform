'use client';

import Link from 'next/link';
import { useCallback, useMemo, useState } from 'react';

import { describeClientError, quoteNumberText } from '@/lib/clientFormat';
import { recordedText } from '@/lib/clientMoney';
import { usePaginatedList } from '@/lib/hooks';
import { canIssueInvoices, canRecordPayments, canVoidInvoices } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { ClientInvoice, ClientPayment, ClientProject, InvoiceKind, QuoteSummary, VideoStage } from '@/lib/types';

import { buttonClass, EmptyState, ErrorBanner, LoadingState, Panel, SuccessBanner } from '../ui';
import { InvoiceRows } from './InvoiceRows';
import { INVOICES_PATH, VoidInvoiceDialog } from './InvoiceList';
import { IssueInvoiceDialog } from './IssueInvoiceDialog';
import { PaymentRows } from './PaymentRows';
import { RecordPaymentDialog } from './RecordPaymentForm';
import { useAddressItem } from './useAddressItem';

/** Video stages from which the client has seen the work: the moment to bill what is left. */
const REVIEW_OR_LATER: ReadonlySet<VideoStage> = new Set(['REVIEW', 'DISETUJUI', 'TERKIRIM']);

interface IssueOption {
  quote: QuoteSummary;
  kind: InvoiceKind;
}

function optionLabel(option: IssueOption): string {
  if (option.kind === 'DP') {
    return 'Terbitkan invoice DP';
  }
  if (option.kind === 'FINAL') {
    return 'Terbitkan invoice pelunasan';
  }
  return `Terbitkan invoice tambahan ${quoteNumberText(option.quote.number)}`;
}

/**
 * The invoices an accepted quote may still get: a DP and a final invoice of the base quote, one invoice of each
 * additional quote, unless one that is not void exists. The API decides again (amount, state, duplicates).
 */
export function issueOptions(quotes: readonly QuoteSummary[], invoices: readonly ClientInvoice[]): IssueOption[] {
  const options: IssueOption[] = [];
  for (const quote of quotes) {
    const kinds: InvoiceKind[] = quote.kind === 'BASE' ? ['DP', 'FINAL'] : ['ADDITIONAL'];
    for (const kind of kinds) {
      if (!invoices.some((invoice) => invoice.quote.id === quote.id && invoice.kind === kind && invoice.state !== 'VOID')) {
        options.push({ quote, kind });
      }
    }
  }
  return options;
}

/**
 * The money of one client project for readers of clients.invoices.read (DESIGN sections 5.7 to 5.9): its
 * invoices with PDF and payment recording, its payments, and the invoices its accepted quotes may still get.
 * Once a video reached review and no final invoice exists, the final invoice is suggested.
 */
export function ProjectMoneyPanel({ project, onChanged }: { project: ClientProject; onChanged?: () => void }) {
  const me = useMe();
  const unitId = project.business_unit_id;
  const open = project.lifecycle === 'OPEN';
  const mayIssue = canIssueInvoices(me, unitId) && open;
  const mayVoid = canVoidInvoices(me, unitId);
  const [issuing, setIssuing] = useState<IssueOption | null>(null);
  const [recording, setRecording] = useState<ClientInvoice | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const query = useMemo(() => ({ business_unit_id: unitId, client_project_id: project.id, limit: 50 }), [unitId, project.id]);
  const quoteQuery = useMemo(() => ({ business_unit_id: unitId, client_project_id: project.id, status: 'ACCEPTED', limit: 50 }), [unitId, project.id]);
  const invoices = usePaginatedList<ClientInvoice>(INVOICES_PATH, query);
  const payments = usePaginatedList<ClientPayment>('/api/v1/client-payments', query);
  const quotes = usePaginatedList<QuoteSummary>(mayIssue ? '/api/v1/client-quotes' : null, quoteQuery);
  const voiding = useAddressItem<ClientInvoice>('void', invoices.items, invoices.loading, (id) => `${INVOICES_PATH}/${id}`);
  const { reload: reloadInvoices } = invoices;
  const { reload: reloadPayments } = payments;

  const changed = useCallback(
    (text: string) => {
      setMessage(text);
      reloadInvoices();
      reloadPayments();
      onChanged?.();
    },
    [reloadInvoices, reloadPayments, onChanged],
  );

  const options = mayIssue && !invoices.loading && !invoices.error ? issueOptions(quotes.items, invoices.items) : [];
  const reviewStarted = project.videos.some((video) => REVIEW_OR_LATER.has(video.stage));
  const finalOption = reviewStarted ? options.find((option) => option.kind === 'FINAL') : undefined;
  const otherOptions = options.filter((option) => option !== finalOption);

  return (
    <Panel
      title="Tagihan"
      actions={
        <Link href="/clients/payments" className="text-sm text-violet-300 hover:underline">
          Halaman pembayaran
        </Link>
      }
    >
      <div className="space-y-4">
        {message ? <SuccessBanner message={message} /> : null}
        {finalOption ? (
          <div data-testid="final-invoice-suggestion" className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-violet-400/30 bg-violet-500/10 px-4 py-3">
            <p className="text-sm text-violet-100">
              Video pertama sudah masuk review. Terbitkan invoice pelunasan agar klien bisa melunasi sebelum file final dikirim.
            </p>
            <button type="button" className={buttonClass.primary} onClick={() => setIssuing(finalOption)}>
              {optionLabel(finalOption)}
            </button>
          </div>
        ) : null}
        {otherOptions.length > 0 ? (
          <div className="flex flex-wrap gap-2">
            {otherOptions.map((option) => (
              <button key={`${option.quote.id}:${option.kind}`} type="button" className={buttonClass.secondary} onClick={() => setIssuing(option)}>
                {optionLabel(option)}
              </button>
            ))}
          </div>
        ) : null}
        {quotes.error ? <ErrorBanner message={describeClientError(quotes.error)} /> : null}

        <div className="space-y-2">
          <h3 className="text-sm font-semibold text-slate-200">Invoice</h3>
          {invoices.error ? <ErrorBanner message={describeClientError(invoices.error)} /> : null}
          {invoices.loading ? <LoadingState label="Memuat invoice…" /> : null}
          {!invoices.loading && !invoices.error && invoices.items.length === 0 ? <EmptyState>Belum ada invoice.</EmptyState> : null}
          <InvoiceRows
            invoices={invoices.items}
            showClient={false}
            mayRecord={canRecordPayments(me, unitId)}
            mayVoid={mayVoid}
            onRecord={(invoice) => {
              setMessage(null);
              setRecording(invoice);
            }}
            onVoid={(invoice) => {
              setMessage(null);
              voiding.open(invoice);
            }}
          />
        </div>

        <div className="space-y-2">
          <h3 className="text-sm font-semibold text-slate-200">Pembayaran</h3>
          {payments.error ? <ErrorBanner message={describeClientError(payments.error)} /> : null}
          {!payments.loading && !payments.error && payments.items.length === 0 ? <EmptyState>Belum ada pembayaran.</EmptyState> : null}
          <PaymentRows payments={payments.items} testId="project-payment-row" />
        </div>
      </div>

      {issuing ? (
        <IssueInvoiceDialog
          quote={issuing.quote}
          kind={issuing.kind}
          onCancel={() => setIssuing(null)}
          onIssued={(invoice) => {
            setIssuing(null);
            changed(`Invoice ${visibleText(invoice.number)} terbit. Unduh PDF-nya dari daftar di bawah untuk dikirim ke klien.`);
          }}
        />
      ) : null}
      {recording ? (
        <RecordPaymentDialog
          invoice={recording}
          onCancel={() => setRecording(null)}
          onRecorded={(payment) => {
            setRecording(null);
            changed(recordedText(payment));
          }}
        />
      ) : null}
      {voiding.item && mayVoid ? (
        <VoidInvoiceDialog
          invoice={voiding.item}
          onCancel={() => voiding.open(null)}
          onDone={(invoice) => {
            voiding.open(null);
            changed(`Invoice ${visibleText(invoice.number)} di-void.`);
          }}
        />
      ) : null}
    </Panel>
  );
}
