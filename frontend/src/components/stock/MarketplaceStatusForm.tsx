'use client';

import { useId, useRef, useState, type FormEvent } from 'react';

import { api } from '@/lib/api';
import { describeStockError, REJECTION_CODE_LABELS } from '@/lib/stockFormat';
import { REJECTION_CODES, type StockSubmissionDetail } from '@/lib/types';

import { buttonClass, ErrorBanner, inputClass, labelClass } from '../ui';

// The API's limits (DESIGN section 5.6).
const WITHDRAW_REASON_MAX = 500;
const REJECTION_NOTE_MAX = 1000;
const REMOVAL_NOTE_MAX = 500;
const EXTERNAL_ID_PATTERN = '[A-Za-z0-9_\\-]{1,64}';

type Step = 'mark-submitted' | 'mark-under-review' | 'mark-accepted' | 'mark-rejected' | 'mark-removed' | 'withdraw';

/**
 * What the operator records after acting at the marketplace by hand (DESIGN section 5.6): uploaded, under
 * review, accepted with the marketplace's asset ID, rejected with a reason, taken down; and withdrawing a
 * submission before the upload. Each marketplace status is sent with one idempotency key per distinct
 * record, so a retry is answered with the same result. The API checks the permission and the transition.
 */
export function MarketplaceStatusForm({
  submission,
  onRecorded,
}: {
  submission: StockSubmissionDetail;
  onRecorded: (result: StockSubmissionDetail, message: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [submittedAt, setSubmittedAt] = useState('');
  const [externalId, setExternalId] = useState('');
  const [rejectionCode, setRejectionCode] = useState<string>('OTHER');
  const [note, setNote] = useState('');
  const [withdrawing, setWithdrawing] = useState(false);
  const pending = useRef<{ body: string; key: string } | null>(null);
  const ids = { at: useId(), external: useId(), code: useId(), note: useId(), withdraw: useId() };
  const status = submission.status;

  async function send(step: Step, body: Record<string, unknown>) {
    const serialized = JSON.stringify([step, body]);
    if (pending.current?.body !== serialized) {
      pending.current = { body: serialized, key: crypto.randomUUID() };
    }
    setBusy(true);
    setError(undefined);
    try {
      const options = step === 'withdraw' ? {} : { idempotencyKey: pending.current.key };
      const result = await api.post<StockSubmissionDetail>(`/api/v1/stock/submissions/${submission.id}/${step}`, body, options);
      pending.current = null;
      setNote('');
      setExternalId('');
      setWithdrawing(false);
      onRecorded(result, step === 'withdraw' ? 'Pengajuan ditarik.' : 'Status marketplace tersimpan.');
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  function onSubmitted(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void send('mark-submitted', { submitted_at: submittedAt ? new Date(submittedAt).toISOString() : null });
  }

  function onAccepted(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void send('mark-accepted', { external_asset_id: externalId.trim() });
  }

  function onRejected(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void send('mark-rejected', { rejection_code: rejectionCode, note: note.trim() || null });
  }

  function onRemoved(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void send('mark-removed', { note: note.trim() || null });
  }

  function onWithdraw(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void send('withdraw', { reason: note.trim() || null });
  }

  const canWithdraw = status === 'READY_FOR_APPROVAL' || status === 'APPROVED_TO_SUBMIT';
  const reviewing = status === 'SUBMITTED' || status === 'UNDER_REVIEW';
  return (
    <div className="space-y-4" data-testid="marketplace-status-form">
      {status === 'APPROVED_TO_SUBMIT' && !withdrawing ? (
        <form onSubmit={onSubmitted} className="flex flex-wrap items-end gap-2" noValidate>
          <div>
            <label htmlFor={ids.at} className={labelClass}>
              Waktu dikirim (opsional)
            </label>
            <input id={ids.at} type="datetime-local" className={inputClass} value={submittedAt} onChange={(event) => setSubmittedAt(event.target.value)} />
          </div>
          <button type="submit" className={buttonClass.primary} disabled={busy}>
            Tandai sudah dikirim
          </button>
        </form>
      ) : null}
      {reviewing ? (
        <>
          {status === 'SUBMITTED' ? (
            <button type="button" className={buttonClass.secondary} onClick={() => void send('mark-under-review', {})} disabled={busy}>
              Tandai sedang ditinjau
            </button>
          ) : null}
          <form onSubmit={onAccepted} className="flex flex-wrap items-end gap-2" noValidate>
            <div>
              <label htmlFor={ids.external} className={labelClass}>
                ID aset di marketplace
              </label>
              <input
                id={ids.external}
                className={inputClass}
                value={externalId}
                maxLength={64}
                pattern={EXTERNAL_ID_PATTERN}
                onChange={(event) => setExternalId(event.target.value)}
              />
            </div>
            <button type="submit" className={buttonClass.primary} disabled={busy || externalId.trim().length === 0}>
              Tandai diterima
            </button>
          </form>
          <form onSubmit={onRejected} className="space-y-2" noValidate>
            <div className="grid gap-2 sm:grid-cols-2">
              <div>
                <label htmlFor={ids.code} className={labelClass}>
                  Alasan marketplace
                </label>
                <select id={ids.code} className={inputClass} value={rejectionCode} onChange={(event) => setRejectionCode(event.target.value)}>
                  {REJECTION_CODES.map((code) => (
                    <option key={code} value={code}>
                      {REJECTION_CODE_LABELS[code]}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label htmlFor={ids.note} className={labelClass}>
                  Catatan penolakan (opsional)
                </label>
                <input id={ids.note} className={inputClass} value={note} maxLength={REJECTION_NOTE_MAX} onChange={(event) => setNote(event.target.value)} />
              </div>
            </div>
            <button type="submit" className={buttonClass.danger} disabled={busy}>
              Tandai ditolak
            </button>
          </form>
        </>
      ) : null}
      {status === 'ACCEPTED' ? (
        <form onSubmit={onRemoved} className="flex flex-wrap items-end gap-2" noValidate>
          <div className="min-w-64 flex-1">
            <label htmlFor={ids.note} className={labelClass}>
              Catatan penurunan (opsional)
            </label>
            <input id={ids.note} className={inputClass} value={note} maxLength={REMOVAL_NOTE_MAX} onChange={(event) => setNote(event.target.value)} />
          </div>
          <button type="submit" className={buttonClass.danger} disabled={busy}>
            Tandai diturunkan
          </button>
        </form>
      ) : null}
      {canWithdraw ? (
        withdrawing ? (
          <form onSubmit={onWithdraw} className="space-y-2" noValidate>
            <label htmlFor={ids.withdraw} className={labelClass}>
              Alasan penarikan (opsional)
            </label>
            <textarea
              id={ids.withdraw}
              className={inputClass}
              rows={2}
              maxLength={WITHDRAW_REASON_MAX}
              value={note}
              onChange={(event) => setNote(event.target.value)}
            />
            <div className="flex flex-wrap gap-2">
              <button type="submit" className={buttonClass.danger} disabled={busy}>
                Tarik pengajuan
              </button>
              <button type="button" className={buttonClass.secondary} onClick={() => setWithdrawing(false)} disabled={busy}>
                Batal
              </button>
            </div>
          </form>
        ) : (
          <button type="button" className={buttonClass.ghost} onClick={() => setWithdrawing(true)} disabled={busy}>
            Tarik pengajuan…
          </button>
        )
      ) : null}
      {!canWithdraw && !reviewing && status !== 'ACCEPTED' ? (
        <p className="text-sm text-slate-400">Pengajuan ini sudah selesai; tidak ada status yang dapat dicatat lagi.</p>
      ) : null}
      {error ? <ErrorBanner message={describeStockError(error)} /> : null}
    </div>
  );
}
