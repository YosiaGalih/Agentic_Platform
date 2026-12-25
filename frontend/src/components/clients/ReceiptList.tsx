'use client';

import { useState } from 'react';

import { describeClientError, formatDate, formatRupiah, RECEIPT_STATUS_LABELS } from '@/lib/clientFormat';
import { downloadPdf } from '@/lib/clientMoney';
import { visibleText } from '@/lib/safeText';
import type { ClientReceipt } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner } from '../ui';
import { pdfName } from './InvoiceRows';

/** Numbered receipts of verified cash, each with its PDF; a void one stays listed with its number. */
export function ReceiptList({ receipts }: { receipts: readonly ClientReceipt[] }) {
  const [error, setError] = useState<unknown>(undefined);

  async function download(receipt: ClientReceipt) {
    setError(undefined);
    try {
      await downloadPdf(`/api/v1/client-receipts/${receipt.id}/pdf`, pdfName(receipt.number));
    } catch (caught) {
      setError(caught);
    }
  }

  if (receipts.length === 0) {
    return <EmptyState>Belum ada kwitansi.</EmptyState>;
  }
  return (
    <div className="space-y-2">
      {error ? <ErrorBanner message={describeClientError(error)} /> : null}
      <ul className="divide-y divide-white/5">
        {receipts.map((receipt) => (
          <li key={receipt.id} data-testid="receipt-row" className="flex flex-wrap items-center justify-between gap-3 py-2 text-sm">
            <div className="min-w-0">
              <p className="font-medium text-white">{`${visibleText(receipt.number)} · ${visibleText(receipt.invoice.number)}`}</p>
              <p className="text-xs text-slate-400">{`${visibleText(receipt.client.display_name)} · ${formatDate(receipt.issued_on)} · ${formatRupiah(receipt.amount)}`}</p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {receipt.status === 'VOID' ? <Chip>{RECEIPT_STATUS_LABELS.VOID}</Chip> : null}
              <button type="button" className={buttonClass.secondary} onClick={() => void download(receipt)}>
                Unduh PDF
              </button>
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}
