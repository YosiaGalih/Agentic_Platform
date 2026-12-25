'use client';

import { useId, useRef, useState } from 'react';

import { api } from '@/lib/api';
import { describeClientError, INVOICE_KIND_LABELS, quoteNumberText } from '@/lib/clientFormat';
import type { ClientInvoice, InvoiceKind } from '@/lib/types';

import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass } from '../ui';
import { fieldText } from './fields';
import { QuoteDialog } from './QuoteDialog';

/** The API's bounds for the days between issue and due date of a final or additional invoice. */
const DUE_MIN = 0;
const DUE_MAX = 30;
const DUE_DEFAULT = 7;

/**
 * Issues one invoice from an accepted quote (DESIGN section 5.7): the API computes its amount from the quote
 * (DP from the DP percentage, the final invoice from what is left) and numbers it. A DP is due when issued; the
 * others are due after the days chosen here. One key per dialog, so a repeated click issues one invoice.
 */
export function IssueInvoiceDialog({
  quote,
  kind,
  onCancel,
  onIssued,
}: {
  quote: { id: string; number: string | null };
  kind: InvoiceKind;
  onCancel: () => void;
  onIssued: (invoice: ClientInvoice) => void;
}) {
  const [days, setDays] = useState(String(DUE_DEFAULT));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [idempotencyKey] = useState(() => crypto.randomUUID());
  const daysId = useId();
  const cancelButton = useRef<HTMLButtonElement>(null);
  const dueApplies = kind !== 'DP';
  const daysNumber = /^\d{1,2}$/.test(days.trim()) ? Number(days.trim()) : null;
  const daysValid = !dueApplies || (daysNumber !== null && daysNumber >= DUE_MIN && daysNumber <= DUE_MAX);

  async function issue() {
    setBusy(true);
    setError(undefined);
    try {
      const body = dueApplies ? { quote_id: quote.id, kind, due_in_days: daysNumber } : { quote_id: quote.id, kind };
      onIssued(await api.post<ClientInvoice>('/api/v1/client-invoices', body, { idempotencyKey }));
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  const daysError = fieldText(error, 'due_in_days') ?? (daysValid ? undefined : `Isi ${DUE_MIN}–${DUE_MAX} hari.`);
  return (
    <QuoteDialog title={`Terbitkan invoice ${INVOICE_KIND_LABELS[kind]}`} testId="issue-invoice-dialog" busy={busy} onCancel={onCancel} cancelButton={cancelButton}>
      {() => (
        <>
          <p className="text-sm text-slate-300">
            {`Dari penawaran ${quoteNumberText(quote.number)}. Jumlahnya dihitung server dari penawaran itu; nomor invoice diberikan saat terbit dan tidak dipakai ulang.`}
          </p>
          {dueApplies ? (
            <div>
              <label htmlFor={daysId} className={labelClass}>
                Jatuh tempo (hari setelah terbit)
              </label>
              <input
                id={daysId}
                type="number"
                min={DUE_MIN}
                max={DUE_MAX}
                step={1}
                className={`${inputClass} w-32`}
                value={days}
                onChange={(event) => setDays(event.target.value)}
                aria-invalid={daysError ? true : undefined}
                aria-describedby={daysError ? `${daysId}-error` : undefined}
              />
              <FieldHint id={`${daysId}-error`} error={daysError} />
            </div>
          ) : (
            <p className="text-sm text-slate-300">Invoice DP jatuh tempo pada hari terbit.</p>
          )}
          {error && !fieldText(error, 'due_in_days') ? <ErrorBanner message={describeClientError(error)} /> : null}
          <div className="flex flex-wrap justify-end gap-2">
            <button ref={cancelButton} type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
              Batal
            </button>
            <button type="button" className={buttonClass.primary} onClick={() => void issue()} disabled={busy || !daysValid}>
              {busy ? 'Menerbitkan…' : 'Terbitkan invoice'}
            </button>
          </div>
        </>
      )}
    </QuoteDialog>
  );
}
