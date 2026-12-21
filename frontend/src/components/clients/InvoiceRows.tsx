'use client';

import { useState } from 'react';

import {
  describeClientError,
  formatDate,
  formatRupiah,
  INVOICE_KIND_LABELS,
  INVOICE_PAYMENT_STATUS_LABELS,
  INVOICE_PAYMENT_STATUS_TONES,
  INVOICE_STATE_LABELS,
} from '@/lib/clientFormat';
import { downloadPdf } from '@/lib/clientMoney';
import { visibleText } from '@/lib/safeText';
import type { ClientInvoice } from '@/lib/types';

import { buttonClass, Chip, ErrorBanner, UntrustedText } from '../ui';

/** `INV/2026/0001` → `INV-2026-0001.pdf`, the name used when the server sends none. */
export function pdfName(number: string): string {
  return `${number.replace(/[^A-Za-z0-9_-]+/g, '-')}.pdf`;
}

/**
 * Invoices as rows: number, kind, client, dates, amount, what was paid and what is left (all from the API), its
 * PDF, and the actions the reader holds. "Catat pembayaran" only on an issued invoice that is not paid off;
 * "Void…" only on an issued invoice without payments (the API checks both again).
 */
export function InvoiceRows({
  invoices,
  showClient = true,
  mayRecord,
  mayVoid,
  onRecord,
  onVoid,
}: {
  invoices: readonly ClientInvoice[];
  showClient?: boolean;
  mayRecord: boolean;
  mayVoid: boolean;
  onRecord: (invoice: ClientInvoice) => void;
  onVoid: (invoice: ClientInvoice) => void;
}) {
  const [downloadError, setDownloadError] = useState<unknown>(undefined);

  async function download(invoice: ClientInvoice) {
    setDownloadError(undefined);
    try {
      await downloadPdf(`/api/v1/client-invoices/${invoice.id}/pdf`, pdfName(invoice.number));
    } catch (caught) {
      setDownloadError(caught);
    }
  }

  return (
    <div className="space-y-2">
      {downloadError ? <ErrorBanner message={describeClientError(downloadError)} /> : null}
      <ul className="space-y-2">
        {invoices.map((invoice) => {
          const issued = invoice.state === 'ISSUED';
          // A CLOSED invoice (cancelled project) is not billed any more, but money that still arrives is recorded.
          const takesMoney = (issued || invoice.state === 'CLOSED') && invoice.payment_status !== 'PAID';
          return (
            <li
              key={invoice.id}
              data-testid="invoice-row"
              data-invoice-id={invoice.id}
              className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/10 bg-slate-950/40 px-4 py-3"
            >
              <div className="min-w-0">
                <p className="truncate font-medium text-white">
                  {`${visibleText(invoice.number)} · ${INVOICE_KIND_LABELS[invoice.kind] ?? visibleText(invoice.kind)}`}
                </p>
                <p className="mt-1 text-xs text-slate-400">
                  {showClient ? `${visibleText(invoice.client.display_name)} · ` : ''}
                  {`proyek ${visibleText(invoice.project.code)} · terbit ${formatDate(invoice.issued_on)} · jatuh tempo ${formatDate(invoice.due_on)}`}
                </p>
                <p className="mt-1 text-xs text-slate-300">
                  {`Tagihan ${formatRupiah(invoice.amount)} · dibayar ${formatRupiah(invoice.paid_amount)} · sisa ${formatRupiah(invoice.outstanding)}`}
                </p>
                {invoice.void_reason ? <UntrustedText text={`Alasan void: ${invoice.void_reason}`} /> : null}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {issued ? (
                  <Chip tone={INVOICE_PAYMENT_STATUS_TONES[invoice.payment_status] ?? 'neutral'}>
                    {INVOICE_PAYMENT_STATUS_LABELS[invoice.payment_status] ?? visibleText(invoice.payment_status)}
                  </Chip>
                ) : (
                  <Chip>{INVOICE_STATE_LABELS[invoice.state] ?? visibleText(invoice.state)}</Chip>
                )}
                <button type="button" className={buttonClass.secondary} onClick={() => void download(invoice)}>
                  Unduh PDF
                </button>
                {mayRecord && takesMoney ? (
                  <button type="button" className={buttonClass.primary} onClick={() => onRecord(invoice)}>
                    Catat pembayaran
                  </button>
                ) : null}
                {mayVoid && issued && invoice.payment_status === 'UNPAID' ? (
                  <button type="button" className={buttonClass.danger} onClick={() => onVoid(invoice)}>
                    Void…
                  </button>
                ) : null}
              </div>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
