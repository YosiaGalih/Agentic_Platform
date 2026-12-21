'use client';

import { useId, useRef, useState } from 'react';

import { api } from '@/lib/api';
import { describeClientError, formatRupiah, jakartaToday, rupiahPreview } from '@/lib/clientFormat';
import { visibleText } from '@/lib/safeText';
import type { ClientProject, ClientRefund } from '@/lib/types';

import { buttonClass, ErrorBanner, UntrustedText } from '../ui';
import { fieldText, isRupiahFormatError, readRupiahFields, TextField } from './fields';
import { QuoteDialog } from './QuoteDialog';
import { REASON_MAX } from './ReasonDialog';

const REF_MAX = 100;

/** What the refund screens say when the API refuses the person who asked for the refund. */
export const REFUND_DECISION_ERRORS: Readonly<Record<string, string>> = {
  SELF_APPROVAL: 'Refund ini Anda yang mengajukan; Owner lain yang memutuskannya.',
};

/**
 * Finance asks for a refund of a cancelled project (DESIGN section 5.13): an amount in whole rupiah (sent as a
 * string) and a reason. The API caps it at the cash received less other refunds and names what is left when
 * it is too much; PPh 23 withheld was never received and is not refunded.
 */
export function RefundRequestDialog({
  project,
  onCancel,
  onRequested,
}: {
  project: ClientProject;
  onCancel: () => void;
  onRequested: (refund: ClientRefund) => void;
}) {
  const [amount, setAmount] = useState('');
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [idempotencyKey] = useState(() => crypto.randomUUID());
  const amountId = useId();
  const reasonId = useId();
  const cancelButton = useRef<HTMLButtonElement>(null);

  async function submit() {
    const read = readRupiahFields({ amount });
    if (read.error) {
      setError(read.error);
      return;
    }
    setBusy(true);
    setError(undefined);
    try {
      const body = { client_project_id: project.id, amount: read.amounts.amount, reason: reason.trim() };
      onRequested(await api.post<ClientRefund>('/api/v1/client-refunds', body, { idempotencyKey }));
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  const amountError = fieldText(error, 'amount');
  const reasonError = fieldText(error, 'reason');
  return (
    <QuoteDialog title={`Minta refund ${visibleText(project.code)}`} testId="refund-request-dialog" busy={busy} onCancel={onCancel} cancelButton={cancelButton}>
      {() => (
        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault();
            void submit();
          }}
        >
          <p className="text-sm text-slate-300">
            Refund paling banyak sebesar uang yang benar-benar diterima (tanpa PPh 23 yang dipotong klien), dikurangi refund lain. Owner
            menyetujuinya sebelum uang ditransfer; transfernya dilakukan di luar aplikasi.
          </p>
          <TextField id={amountId} label="Jumlah refund (Rp)"
            value={amount}
            onChange={(value) => {
              setAmount(value);
              if (isRupiahFormatError(error)) {
                setError(undefined);
              }
            }} inputMode="numeric" maxLength={20} error={amountError} hint={rupiahPreview(amount)} />
          <TextField id={reasonId} label="Alasan refund" value={reason} onChange={setReason} multiline maxLength={REASON_MAX} error={reasonError} />
          {error && !amountError && !reasonError ? <ErrorBanner message={describeClientError(error)} /> : null}
          <div className="flex flex-wrap justify-end gap-2">
            <button ref={cancelButton} type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
              Batal
            </button>
            <button type="submit" className={buttonClass.primary} disabled={busy || amount.trim() === '' || reason.trim() === ''}>
              {busy ? 'Mengajukan…' : 'Ajukan refund'}
            </button>
          </div>
        </form>
      )}
    </QuoteDialog>
  );
}

/**
 * The Owner approves a refund before any money leaves (CLAUDE.md rule 4): the amount, the project and the
 * reason as text. The API needs a step-up and refuses the requester, the global Owner aside.
 */
export function ApproveRefundDialog({ refund, onCancel, onApproved }: { refund: ClientRefund; onCancel: () => void; onApproved: (refund: ClientRefund) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const cancelButton = useRef<HTMLButtonElement>(null);

  async function approve() {
    setBusy(true);
    setError(undefined);
    try {
      onApproved(await api.post<ClientRefund>(`/api/v1/client-refunds/${refund.id}/approve`, undefined));
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <QuoteDialog title={`Setujui refund ${formatRupiah(refund.amount)}`} testId="approve-refund-dialog" busy={busy} onCancel={onCancel} cancelButton={cancelButton}>
      {() => (
        <>
          <p className="text-sm text-slate-300">
            {`Refund ${formatRupiah(refund.amount)} untuk ${visibleText(refund.client.display_name)} (proyek ${visibleText(refund.project.code)}), diajukan ${visibleText(refund.requested_by.display_name)}.`}
          </p>
          <UntrustedText text={refund.reason} />
          <p className="text-sm text-slate-300">
            Setelah disetujui, transfer dilakukan di luar aplikasi; Finance lalu mencatat tanggal dan referensinya. Tindakan ini meminta verifikasi
            ulang (MFA).
          </p>
          {error ? <ErrorBanner message={describeClientError(error, REFUND_DECISION_ERRORS)} /> : null}
          <div className="flex flex-wrap justify-end gap-2">
            <button ref={cancelButton} type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
              Batal
            </button>
            <button type="button" className={buttonClass.primary} onClick={() => void approve()} disabled={busy}>
              {busy ? 'Menyetujui…' : 'Setujui refund'}
            </button>
          </div>
        </>
      )}
    </QuoteDialog>
  );
}

/** Finance records the transfer of an approved refund made outside the application: the day and the reference. */
export function CompleteRefundDialog({ refund, onCancel, onCompleted }: { refund: ClientRefund; onCancel: () => void; onCompleted: (refund: ClientRefund) => void }) {
  const [paidOn, setPaidOn] = useState(() => jakartaToday());
  const [reference, setReference] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const dateId = useId();
  const referenceId = useId();
  const cancelButton = useRef<HTMLButtonElement>(null);

  async function complete() {
    setBusy(true);
    setError(undefined);
    try {
      const body = { paid_on: paidOn, bank_reference: reference.trim() };
      onCompleted(await api.post<ClientRefund>(`/api/v1/client-refunds/${refund.id}/complete`, body));
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  const dateError = fieldText(error, 'paid_on');
  const referenceError = fieldText(error, 'bank_reference');
  return (
    <QuoteDialog title={`Catat transfer refund ${formatRupiah(refund.amount)}`} testId="complete-refund-dialog" busy={busy} onCancel={onCancel} cancelButton={cancelButton}>
      {() => (
        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault();
            void complete();
          }}
        >
          <p className="text-sm text-slate-300">{`Ke ${visibleText(refund.client.display_name)} untuk proyek ${visibleText(refund.project.code)}. Aplikasi tidak mengirim uang; catat transfer yang sudah Anda lakukan.`}</p>
          <TextField id={dateId} label="Tanggal transfer" type="date" value={paidOn} onChange={setPaidOn} error={dateError} />
          <TextField id={referenceId} label="Referensi transfer bank" value={reference} onChange={setReference} maxLength={REF_MAX} error={referenceError} />
          {error && !dateError && !referenceError ? <ErrorBanner message={describeClientError(error)} /> : null}
          <div className="flex flex-wrap justify-end gap-2">
            <button ref={cancelButton} type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
              Batal
            </button>
            <button type="submit" className={buttonClass.primary} disabled={busy || paidOn === '' || reference.trim() === ''}>
              {busy ? 'Menyimpan…' : 'Catat transfer'}
            </button>
          </div>
        </form>
      )}
    </QuoteDialog>
  );
}
