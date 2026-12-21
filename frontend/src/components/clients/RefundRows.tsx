'use client';

import type { ReactNode } from 'react';

import { formatDate, formatRupiah, REFUND_STATUS_LABELS, REFUND_STATUS_TONES } from '@/lib/clientFormat';
import { formatDateTime } from '@/lib/format';
import { visibleText } from '@/lib/safeText';
import type { ClientRefund } from '@/lib/types';

import { Chip, UntrustedText } from '../ui';

/** Refunds as rows: amount and status from the API, the reason as text, who asked and who decided. */
export function RefundRows({
  refunds,
  showProject = true,
  actions,
}: {
  refunds: readonly ClientRefund[];
  showProject?: boolean;
  actions?: (refund: ClientRefund) => ReactNode;
}) {
  return (
    <ul className="space-y-2">
      {refunds.map((refund) => (
        <li
          key={refund.id}
          data-testid="refund-row"
          data-refund-id={refund.id}
          className="flex flex-wrap items-start justify-between gap-3 rounded-xl border border-white/10 bg-slate-950/40 px-4 py-3"
        >
          <div className="min-w-0 space-y-1">
            <p className="font-medium text-white">
              {formatRupiah(refund.amount)}
              {showProject ? ` · ${visibleText(refund.project.code)} · ${visibleText(refund.client.display_name)}` : ''}
            </p>
            <UntrustedText text={refund.reason} />
            <p className="text-xs text-slate-400">
              {`Diajukan ${visibleText(refund.requested_by.display_name)}, ${formatDateTime(refund.requested_at)}`}
              {refund.decided_by && refund.decided_at ? ` · diputuskan ${visibleText(refund.decided_by.display_name)}, ${formatDateTime(refund.decided_at)}` : ''}
              {refund.paid_on ? ` · ditransfer ${formatDate(refund.paid_on)}` : ''}
              {refund.bank_reference ? ` · ref. ${visibleText(refund.bank_reference)}` : ''}
            </p>
            {refund.reject_reason ? <p className="text-xs text-rose-200">{`Ditolak: ${visibleText(refund.reject_reason)}`}</p> : null}
            {refund.cancel_reason ? <p className="text-xs text-slate-300">{`Dibatalkan: ${visibleText(refund.cancel_reason)}`}</p> : null}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Chip tone={REFUND_STATUS_TONES[refund.status] ?? 'neutral'}>{REFUND_STATUS_LABELS[refund.status] ?? visibleText(refund.status)}</Chip>
            {actions ? actions(refund) : null}
          </div>
        </li>
      ))}
    </ul>
  );
}
