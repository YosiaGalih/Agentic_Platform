'use client';

import { useId, useRef, useState } from 'react';

import { api, fieldErrorsByName } from '@/lib/api';
import { clientFieldErrorText, describeClientError, quoteNumberText } from '@/lib/clientFormat';
import { formatDateTime } from '@/lib/format';
import { visibleText } from '@/lib/safeText';
import type { Quote } from '@/lib/types';

import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass } from '../ui';
import { QuoteContent } from './QuoteContent';
import { QuoteDialog } from './QuoteDialog';
import { QuoteTotals } from './QuoteTotals';

/** The API's limit for a rejection reason. */
const REJECT_REASON_MAX = 500;

/**
 * The Owner's view of a quote waiting for approval (DESIGN section 12): the full content, the totals, the number of
 * videos and the bank account the PDF will print, exactly as submitted. Approving sends the version's
 * `payload_hash`; the API recomputes it (with the active profile's bank account) and refuses a mismatch, refuses
 * self-approval by anyone but the Owner, and needs an MFA step-up of at most 15 minutes: on `STEP_UP_REQUIRED` the
 * API client signs the approver in again and returns to this page, whose address names the open dialog.
 * Rejecting needs a reason. `ownRequest` (the reader submitted it and is not the Owner) leaves only the rejection.
 */
export function ApproveQuoteDialog({
  quote,
  ownRequest = false,
  onCancel,
  onDecided,
}: {
  quote: Quote;
  ownRequest?: boolean;
  onCancel: () => void;
  onDecided: (result: Quote, message: string) => void;
}) {
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const reasonId = useId();
  const cancelButton = useRef<HTMLButtonElement>(null);
  const version = quote.current_version;

  async function decide(action: 'approve' | 'reject') {
    setBusy(true);
    setError(undefined);
    try {
      const body = action === 'approve' ? { payload_hash: version.payload_hash } : { reason: reason.trim() };
      const result = await api.post<Quote>(`/api/v1/client-quotes/${quote.id}/${action}`, body);
      onDecided(result, action === 'approve' ? 'Penawaran disetujui. PDF siap diunduh dan dikirim ke klien.' : 'Penawaran ditolak dan dikembalikan ke Sales.');
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  const reasonError = clientFieldErrorText(fieldErrorsByName(error).reason);
  return (
    <QuoteDialog title={`Setujui penawaran ${quoteNumberText(quote.number)}?`} testId="approve-quote-dialog" busy={busy} onCancel={onCancel} cancelButton={cancelButton}>
      {() => (
        <>
          <dl className="grid gap-2 text-sm sm:grid-cols-2">
            <div>
              <dt className="text-xs uppercase tracking-wide text-slate-400">Klien</dt>
              <dd className="text-slate-100">{visibleText(quote.client.display_name)}</dd>
            </div>
            <div>
              <dt className="text-xs uppercase tracking-wide text-slate-400">{`Versi ${version.version_no}`}</dt>
              <dd className="text-slate-100">{visibleText(version.title)}</dd>
            </div>
            <div>
              <dt className="text-xs uppercase tracking-wide text-slate-400">Diajukan</dt>
              <dd className="text-slate-100">
                {version.submitted_by ? `${visibleText(version.submitted_by.display_name)}, ${formatDateTime(version.submitted_at)}` : '—'}
              </dd>
            </div>
            <div>
              <dt className="text-xs uppercase tracking-wide text-slate-400">Rekening yang tercetak</dt>
              <dd className="text-slate-100" data-testid="approve-bank">
                {version.bank
                  ? `${visibleText(version.bank.bank_name)} ${visibleText(version.bank.bank_account_number)} a.n. ${visibleText(version.bank.bank_account_holder)}`
                  : 'Belum terikat; persetujuan akan ditolak.'}
              </dd>
            </div>
          </dl>
          <QuoteContent version={version} />
          <QuoteTotals version={version} testId="approve-totals" />
          <p className="text-xs text-slate-400">
            Persetujuan memerlukan verifikasi MFA terbaru (paling lama 15 menit). Bila MFA Anda sudah lebih lama, Anda akan diminta masuk ulang lalu kembali ke
            dialog ini; setujui lagi setelahnya. Kode persetujuan: <code>{(version.payload_hash ?? '').slice(0, 12)}</code>
          </p>
          {ownRequest ? (
            <p className="text-sm text-amber-100">Ini penawaran yang Anda ajukan sendiri: Owner yang menyetujuinya. Anda tetap dapat menolaknya.</p>
          ) : null}
          {rejecting ? (
            <div>
              <label htmlFor={reasonId} className={labelClass}>
                Alasan penolakan
              </label>
              <textarea
                id={reasonId}
                className={inputClass}
                rows={3}
                maxLength={REJECT_REASON_MAX}
                value={reason}
                onChange={(event) => setReason(event.target.value)}
                aria-invalid={reasonError ? true : undefined}
                aria-describedby={reasonError ? `${reasonId}-error` : undefined}
              />
              <FieldHint id={`${reasonId}-error`} error={reasonError} />
            </div>
          ) : null}
          {error && !reasonError ? <ErrorBanner message={describeClientError(error)} /> : null}
          <div className="flex flex-wrap justify-end gap-2">
            <button ref={cancelButton} type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
              Batal
            </button>
            {rejecting ? (
              <button type="button" className={buttonClass.danger} onClick={() => void decide('reject')} disabled={busy || reason.trim().length === 0}>
                {busy ? 'Mengirim…' : 'Kirim penolakan'}
              </button>
            ) : (
              <>
                <button type="button" className={buttonClass.danger} onClick={() => setRejecting(true)} disabled={busy}>
                  Tolak penawaran…
                </button>
                {ownRequest ? null : (
                  <button type="button" className={buttonClass.primary} onClick={() => void decide('approve')} disabled={busy || !version.payload_hash}>
                    {busy ? 'Mengirim…' : 'Setujui penawaran'}
                  </button>
                )}
              </>
            )}
          </div>
        </>
      )}
    </QuoteDialog>
  );
}
