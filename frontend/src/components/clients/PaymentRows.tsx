'use client';

import type { ReactNode } from 'react';

import { formatDate, formatRupiah, PAYMENT_STATUS_LABELS, PAYMENT_STATUS_TONES } from '@/lib/clientFormat';
import { visibleText } from '@/lib/safeText';
import type { ClientPayment } from '@/lib/types';

import { Chip, UntrustedText } from '../ui';

/** `"Rp 9.800.000 + PPh 23 Rp 200.000 = Rp 10.000.000"`, or the cash alone when nothing was withheld. */
export function paymentAmounts(payment: ClientPayment): string {
  return payment.withholding_amount === '0'
    ? formatRupiah(payment.cash_amount)
    : `${formatRupiah(payment.cash_amount)} + PPh 23 ${formatRupiah(payment.withholding_amount)} = ${formatRupiah(payment.applied_amount)}`;
}

/** Payments as rows (amounts and status from the API, the bank reference and any reason to reject or reverse as
 * untrusted text); `actions` adds the buttons the reader holds per row. */
export function PaymentRows({
  payments,
  testId,
  actions,
}: {
  payments: readonly ClientPayment[];
  testId: string;
  actions?: (payment: ClientPayment) => ReactNode;
}) {
  return (
    <ul className="space-y-2">
      {payments.map((payment) => (
        <li
          key={payment.id}
          data-testid={testId}
          data-payment-id={payment.id}
          className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/10 bg-slate-950/40 px-4 py-3"
        >
          <div className="min-w-0">
            <p className="truncate font-medium text-white">{`${visibleText(payment.invoice.number)} · ${visibleText(payment.client.display_name)}`}</p>
            <p className="mt-1 text-xs text-slate-300">{paymentAmounts(payment)}</p>
            <p className="mt-1 text-xs text-slate-400">
              {`Diterima ${formatDate(payment.received_on)} · dicatat ${visibleText(payment.recorded_by.display_name)}`}
              {payment.receipt ? ` · kwitansi ${visibleText(payment.receipt.number)}` : ''}
              {payment.bank_reference ? ` · Ref. bank ${visibleText(payment.bank_reference)}` : ''}
            </p>
            {payment.reject_reason ? <UntrustedText text={`Ditolak: ${payment.reject_reason}`} /> : null}
            {payment.reverse_reason ? <UntrustedText text={`Dibatalkan: ${payment.reverse_reason}`} /> : null}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {payment.withholding_reference.matches === false ? <Chip tone="warning">PPh 23 bukan 2 %/4 %</Chip> : null}
            <Chip tone={PAYMENT_STATUS_TONES[payment.status] ?? 'neutral'}>{PAYMENT_STATUS_LABELS[payment.status] ?? visibleText(payment.status)}</Chip>
            {actions ? actions(payment) : null}
          </div>
        </li>
      ))}
    </ul>
  );
}
