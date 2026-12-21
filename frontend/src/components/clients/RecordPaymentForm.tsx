'use client';

import { useId, useRef, useState } from 'react';

import { api } from '@/lib/api';
import { describeClientError, formatRupiah, INVOICE_KIND_LABELS, jakartaToday, PAYMENT_METHOD_LABELS } from '@/lib/clientFormat';
import { visibleText } from '@/lib/safeText';
import type { ClientInvoice, ClientPayment, PaymentMethod } from '@/lib/types';

import { buttonClass, ErrorBanner, inputClass, labelClass } from '../ui';
import { fieldText, optional, OtherFieldErrors, TextField } from './fields';
import { ProofField, sendProof, useProofPick } from './ProofField';
import { QuoteDialog } from './QuoteDialog';
import { priceText } from './RateCardEditor';

const METHODS: readonly PaymentMethod[] = ['BANK_TRANSFER', 'CASH', 'LAINNYA'];
const NOTE_MAX = 500;
const REF_MAX = 100;

/**
 * Records one payment of an invoice (DESIGN section 5.8): the cash received and the PPh 23 the client withheld,
 * kept apart and sent as strings of whole rupiah; the slip number may follow later. Proof files are sent first
 * (each with its own key, so a retry does not upload twice), then the entry, which waits for Finance. What it
 * paid off (`applied_amount`) is the API's answer, shown by the caller.
 */
export function RecordPaymentDialog({
  invoice,
  onCancel,
  onRecorded,
}: {
  invoice: ClientInvoice;
  onCancel: () => void;
  onRecorded: (payment: ClientPayment) => void;
}) {
  const today = jakartaToday();
  const [cash, setCash] = useState('');
  const [withholding, setWithholding] = useState('0');
  const [slip, setSlip] = useState('');
  const [receivedOn, setReceivedOn] = useState(today);
  const [method, setMethod] = useState<PaymentMethod>('BANK_TRANSFER');
  const [note, setNote] = useState('');
  const paymentProof = useProofPick();
  const slipProof = useProofPick();
  const [idempotencyKey] = useState(() => crypto.randomUUID());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const cancelButton = useRef<HTMLButtonElement>(null);
  const ids = { cash: useId(), withholding: useId(), slip: useId(), date: useId(), method: useId(), note: useId(), proof: useId(), slipProof: useId() };

  async function submit() {
    setBusy(true);
    setError(undefined);
    try {
      const paymentProofId = await sendProof(invoice.business_unit_id, 'PAYMENT_PROOF', paymentProof.picked);
      const slipProofId = await sendProof(invoice.business_unit_id, 'WITHHOLDING_PROOF', slipProof.picked);
      const body = {
        invoice_id: invoice.id,
        cash_amount: priceText(cash) || '0',
        withholding_amount: priceText(withholding) || '0',
        withholding_ref: optional(slip),
        received_on: receivedOn,
        method,
        note: optional(note),
        payment_proof_file_id: paymentProofId,
        withholding_proof_file_id: slipProofId,
      };
      onRecorded(await api.post<ClientPayment>('/api/v1/client-payments', body, { idempotencyKey }));
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  const shown = ['cash_amount', 'withholding_amount', 'withholding_ref', 'received_on', 'note', 'payment_proof_file_id', 'withholding_proof_file_id'];
  const hasFieldErrors = shown.some((name) => fieldText(error, name));
  return (
    <QuoteDialog title={`Catat pembayaran ${visibleText(invoice.number)}`} testId="record-payment-dialog" busy={busy} onCancel={onCancel} cancelButton={cancelButton}>
      {() => (
        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault();
            void submit();
          }}
        >
          <p className="text-sm text-slate-300">
            {`${INVOICE_KIND_LABELS[invoice.kind]} · ${visibleText(invoice.client.display_name)} · sisa tagihan ${formatRupiah(invoice.outstanding)}`}
          </p>
          <div className="grid gap-3 sm:grid-cols-2">
            <TextField id={ids.cash} label="Uang diterima (Rp)" value={cash} onChange={setCash} inputMode="numeric" error={fieldText(error, 'cash_amount')} />
            <TextField
              id={ids.withholding}
              label="PPh 23 dipotong (Rp)"
              value={withholding}
              onChange={setWithholding}
              inputMode="numeric"
              error={fieldText(error, 'withholding_amount')}
              hint="Isi 0 bila klien tidak memotong PPh 23."
            />
            <TextField
              id={ids.slip}
              label="Nomor bukti potong (opsional)"
              value={slip}
              onChange={setSlip}
              maxLength={REF_MAX}
              error={fieldText(error, 'withholding_ref')}
              hint="Boleh menyusul; Finance menambahkannya nanti."
            />
            <TextField id={ids.date} label="Tanggal terima" type="date" value={receivedOn} onChange={setReceivedOn} error={fieldText(error, 'received_on')} />
            <div>
              <label htmlFor={ids.method} className={labelClass}>
                Metode
              </label>
              <select id={ids.method} className={inputClass} value={method} onChange={(event) => setMethod(event.target.value as PaymentMethod)}>
                {METHODS.map((value) => (
                  <option key={value} value={value}>
                    {PAYMENT_METHOD_LABELS[value]}
                  </option>
                ))}
              </select>
            </div>
            <TextField id={ids.note} label="Catatan (opsional)" value={note} onChange={setNote} maxLength={NOTE_MAX} error={fieldText(error, 'note')} />
            <ProofField
              id={ids.proof}
              label="Bukti transfer (opsional)"
              picked={paymentProof.picked}
              onPick={paymentProof.pick}
              error={paymentProof.problem ?? fieldText(error, 'payment_proof_file_id')}
            />
            <ProofField
              id={ids.slipProof}
              label="Bukti potong (opsional)"
              picked={slipProof.picked}
              onPick={slipProof.pick}
              error={slipProof.problem ?? fieldText(error, 'withholding_proof_file_id')}
            />
          </div>
          <p className="text-xs text-slate-400">Jumlah yang dilunasi = uang diterima + PPh 23 dipotong; tidak boleh melebihi sisa tagihan. Finance memverifikasinya dengan mutasi rekening.</p>
          <OtherFieldErrors error={error} shown={shown} />
          {error && !hasFieldErrors ? <ErrorBanner message={describeClientError(error)} /> : null}
          <div className="flex flex-wrap justify-end gap-2">
            <button ref={cancelButton} type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
              Batal
            </button>
            <button type="submit" className={buttonClass.primary} disabled={busy}>
              {busy ? 'Menyimpan…' : 'Simpan pembayaran'}
            </button>
          </div>
        </form>
      )}
    </QuoteDialog>
  );
}
