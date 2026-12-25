'use client';

import { useEffect, useId, useRef, useState, type ReactNode } from 'react';

import { api, ApiError } from '@/lib/api';
import { describeClientError, formatDate, formatRupiah, INVOICE_KIND_LABELS, PAYMENT_METHOD_LABELS } from '@/lib/clientFormat';
import { formatDateTime } from '@/lib/format';
import { visibleText } from '@/lib/safeText';
import type { ClientPayment } from '@/lib/types';

import { buttonClass, ErrorBanner, UntrustedText } from '../ui';
import { fieldText, TextField } from './fields';
import { ProofButton } from './ProofField';
import { QuoteDialog } from './QuoteDialog';

const REFERENCE_MAX = 100;

/** What a screen says when the API refuses the person who recorded the payment. */
export const VERIFY_ERRORS: Readonly<Record<string, string>> = {
  SELF_APPROVAL: 'Pembayaran ini Anda yang mencatat; orang lain yang memverifikasinya.',
};

function Fact({ term, children }: { term: string; children: ReactNode }) {
  return (
    <div className="grid gap-1 sm:grid-cols-[11rem_minmax(0,1fr)]">
      <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">{term}</dt>
      <dd className="min-w-0 break-words text-sm text-slate-100">{children}</dd>
    </div>
  );
}

/** The facts of one payment as the API reports them: amounts, dates, who recorded it and its proofs. */
export function PaymentFacts({ payment }: { payment: ClientPayment }) {
  return (
    <dl className="space-y-2">
      <Fact term="Invoice">{`${visibleText(payment.invoice.number)} · ${INVOICE_KIND_LABELS[payment.invoice.kind] ?? visibleText(payment.invoice.kind)}`}</Fact>
      <Fact term="Klien">{visibleText(payment.client.display_name)}</Fact>
      <Fact term="Uang diterima">{formatRupiah(payment.cash_amount)}</Fact>
      <Fact term="PPh 23 dipotong">{formatRupiah(payment.withholding_amount)}</Fact>
      <Fact term="Jumlah dilunasi">{formatRupiah(payment.applied_amount)}</Fact>
      <Fact term="Tanggal terima">{`${formatDate(payment.received_on)} · ${PAYMENT_METHOD_LABELS[payment.method] ?? visibleText(payment.method)}`}</Fact>
      <Fact term="Dicatat">{`${visibleText(payment.recorded_by.display_name)}, ${formatDateTime(payment.recorded_at)}`}</Fact>
      {payment.withholding_ref ? <Fact term="Nomor bukti potong">{visibleText(payment.withholding_ref)}</Fact> : null}
      {payment.note ? (
        <Fact term="Catatan">
          <UntrustedText text={payment.note} />
        </Fact>
      ) : null}
      {payment.payment_proof || payment.withholding_proof ? (
        <Fact term="Bukti">
          <span className="flex flex-col gap-2">
            {payment.payment_proof ? <ProofButton proof={payment.payment_proof} label="Bukti transfer" /> : null}
            {payment.withholding_proof ? <ProofButton proof={payment.withholding_proof} label="Bukti potong" /> : null}
          </span>
        </Fact>
      ) : null}
    </dl>
  );
}

/** "PPh 23 … tidak sama dengan 2 % … atau 4 % …" when the withheld amount matches neither rate (a warning only). */
export function WithholdingWarning({ payment }: { payment: ClientPayment }) {
  if (payment.withholding_reference.matches !== false) {
    return null;
  }
  const { two_percent: two, four_percent: four } = payment.withholding_reference;
  return (
    <p data-testid="withholding-warning" className="rounded-lg border border-amber-400/30 bg-amber-500/10 px-4 py-3 text-sm text-amber-100">
      {`PPh 23 yang dipotong (${formatRupiah(payment.withholding_amount)}) tidak sama dengan 2 % (${formatRupiah(two)}) atau 4 % (${formatRupiah(four)}) dari jumlah yang dilunasi. Periksa bukti potongnya sebelum memverifikasi.`}
    </p>
  );
}

function duplicateInvoices(error: unknown): readonly string[] | null {
  return error instanceof ApiError && error.code === 'DUPLICATE_BANK_REFERENCE' ? (error.details.invoice_numbers ?? []) : null;
}

/**
 * Finance compares the entry with the bank or cash statement and verifies it with the statement's reference
 * (DESIGN section 5.9). A reference already used elsewhere is named with its invoices and verified only after
 * a second, explicit confirmation (one transfer may pay several invoices). The API needs a step-up and refuses
 * the person who recorded it, the global Owner aside.
 */
export function VerifyPaymentDialog({
  payment,
  onCancel,
  onVerified,
}: {
  payment: ClientPayment;
  onCancel: () => void;
  onVerified: (payment: ClientPayment) => void;
}) {
  const [reference, setReference] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const referenceId = useId();
  const confirmTitleId = useId();
  const cancelButton = useRef<HTMLButtonElement>(null);
  const changeButton = useRef<HTMLButtonElement>(null);
  const duplicates = duplicateInvoices(error);

  useEffect(() => {
    if (duplicates) {
      changeButton.current?.focus();
    }
  }, [duplicates]);

  async function verify(acknowledge: boolean) {
    setBusy(true);
    setError(undefined);
    try {
      const body = acknowledge ? { bank_reference: reference.trim(), acknowledge_duplicate_reference: true } : { bank_reference: reference.trim() };
      onVerified(await api.post<ClientPayment>(`/api/v1/client-payments/${payment.id}/verify`, body));
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  const referenceError = fieldText(error, 'bank_reference');
  return (
    <QuoteDialog title={`Verifikasi pembayaran ${visibleText(payment.invoice.number)}`} testId="verify-payment-dialog" busy={busy} onCancel={onCancel} cancelButton={cancelButton}>
      {() => (
        <>
          <PaymentFacts payment={payment} />
          <WithholdingWarning payment={payment} />
          <TextField
            id={referenceId}
            label="Referensi mutasi bank/kas"
            value={reference}
            onChange={(value) => {
              setReference(value);
              if (duplicates) {
                setError(undefined);
              }
            }}
            maxLength={REFERENCE_MAX}
            error={referenceError}
            hint="Nomor atau keterangan baris mutasi rekening/kas tempat uang ini masuk."
          />
          {duplicates ? (
            <div role="alertdialog" aria-labelledby={confirmTitleId} className="space-y-3 rounded-lg border border-amber-400/40 bg-amber-500/10 p-4">
              <p id={confirmTitleId} className="text-sm font-medium text-amber-100">
                {`Referensi ${visibleText(reference.trim())} sudah dipakai untuk ${duplicates.map((number) => visibleText(number)).join(', ')}.`}
              </p>
              <p className="text-sm text-amber-100/90">
                Satu transfer bisa melunasi beberapa invoice. Lanjutkan hanya bila mutasi itu memang juga mencakup pembayaran ini; konfirmasi Anda
                dicatat di audit.
              </p>
              <div className="flex flex-wrap justify-end gap-2">
                <button ref={changeButton} type="button" className={buttonClass.secondary} onClick={() => setError(undefined)} disabled={busy}>
                  Ganti referensi
                </button>
                <button type="button" className={buttonClass.primary} onClick={() => void verify(true)} disabled={busy}>
                  Tetap verifikasi
                </button>
              </div>
            </div>
          ) : null}
          {error && !duplicates && !referenceError ? <ErrorBanner message={describeClientError(error, VERIFY_ERRORS)} /> : null}
          <p className="text-xs text-slate-400">Verifikasi meminta verifikasi ulang (MFA). Pembayaran tunai yang terverifikasi mendapat kwitansi bernomor.</p>
          <div className="flex flex-wrap justify-end gap-2">
            <button ref={cancelButton} type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
              Batal
            </button>
            <button type="button" className={buttonClass.primary} onClick={() => void verify(false)} disabled={busy || reference.trim() === '' || duplicates !== null}>
              {busy ? 'Memverifikasi…' : 'Verifikasi pembayaran'}
            </button>
          </div>
        </>
      )}
    </QuoteDialog>
  );
}
