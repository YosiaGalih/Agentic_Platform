'use client';

import { useId, useRef, useState } from 'react';

import { api } from '@/lib/api';
import { describeClientError, formatRupiah } from '@/lib/clientFormat';
import { visibleText } from '@/lib/safeText';
import type { ClientPayment } from '@/lib/types';

import { buttonClass, ErrorBanner } from '../ui';
import { fieldText, TextField } from './fields';
import { ProofField, sendProof, useProofPick } from './ProofField';
import { QuoteDialog } from './QuoteDialog';

const REF_MAX = 100;

/**
 * The withholding slip that arrives after the payment (DESIGN section 5.10): its number, once, and optionally
 * its scan. The payment, its receipt and its amounts do not change.
 */
export function WithholdingRefDialog({
  payment,
  onCancel,
  onSaved,
}: {
  payment: ClientPayment;
  onCancel: () => void;
  onSaved: (payment: ClientPayment) => void;
}) {
  const [ref, setRef] = useState('');
  const slip = useProofPick();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const refId = useId();
  const fileId = useId();
  const cancelButton = useRef<HTMLButtonElement>(null);

  async function save() {
    setBusy(true);
    setError(undefined);
    try {
      const proofId = await sendProof(payment.business_unit_id, 'WITHHOLDING_PROOF', slip.picked);
      const body = proofId ? { withholding_ref: ref.trim(), withholding_proof_file_id: proofId } : { withholding_ref: ref.trim() };
      onSaved(await api.post<ClientPayment>(`/api/v1/client-payments/${payment.id}/withholding-ref`, body));
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  const refError = fieldText(error, 'withholding_ref');
  const proofError = slip.problem ?? fieldText(error, 'withholding_proof_file_id');
  return (
    <QuoteDialog title={`Bukti potong ${visibleText(payment.invoice.number)}`} testId="withholding-ref-dialog" busy={busy} onCancel={onCancel} cancelButton={cancelButton}>
      {() => (
        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault();
            void save();
          }}
        >
          <p className="text-sm text-slate-300">
            {`${visibleText(payment.client.display_name)} memotong PPh 23 ${formatRupiah(payment.withholding_amount)}. Nomor bukti potong dicatat sekali dan tidak bisa diubah.`}
          </p>
          <TextField id={refId} label="Nomor bukti potong" value={ref} onChange={setRef} maxLength={REF_MAX} error={refError} />
          {payment.withholding_proof ? (
            <p className="text-xs text-slate-400">File bukti potong sudah tercatat bersama pembayaran ini.</p>
          ) : (
            <ProofField id={fileId} label="Bukti potong (opsional)" picked={slip.picked} onPick={slip.pick} error={proofError} />
          )}
          {error && !refError && !fieldText(error, 'withholding_proof_file_id') ? <ErrorBanner message={describeClientError(error)} /> : null}
          <div className="flex flex-wrap justify-end gap-2">
            <button ref={cancelButton} type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
              Batal
            </button>
            <button type="submit" className={buttonClass.primary} disabled={busy || ref.trim() === ''}>
              {busy ? 'Menyimpan…' : 'Simpan'}
            </button>
          </div>
        </form>
      )}
    </QuoteDialog>
  );
}
