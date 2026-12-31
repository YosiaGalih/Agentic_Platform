'use client';

import { useRef, useState, type FormEvent } from 'react';

import { api } from '@/lib/api';
import { describeKopiError, formatValue } from '@/lib/kopiFormat';
import type { KopiReceipt } from '@/lib/types';

import { QuoteDialog } from '../clients/QuoteDialog';
import { buttonClass, ErrorBanner } from '../ui';
import { hasFieldErrors, KopiFieldErrors, kopiFieldText, TextField } from './fields';

/** A receipt that was typed wrong is called off and written again; nothing of it is changed or removed. */
export function ReceiptVoidDialog({ receipt, onClose, onVoided }: { receipt: KopiReceipt; onClose: () => void; onVoided: (receipt: KopiReceipt) => void }) {
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const back = useRef<HTMLButtonElement>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      onVoided(await api.post<KopiReceipt>(`/api/v1/kopi/receipts/${receipt.id}/void`, { reason: reason.trim() }));
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <QuoteDialog title={`Batalkan penerimaan ${formatValue(receipt.total)}?`} testId="kopi-receipt-void" busy={busy} onCancel={onClose} cancelButton={back}>
      {() => (
        <form className="space-y-4" onSubmit={(event) => void submit(event)} noValidate>
          <p className="text-sm text-slate-300">
            Untuk penerimaan yang salah ketik atau tercatat dua kali. Barangnya keluar lagi dari stok dan biaya rata-rata dihitung ulang seolah penerimaan ini tidak pernah ada.
            {receipt.payment_source === 'KAS_LACI' ? ' Uang yang keluar dari laci dikembalikan bila hari usahanya belum ditutup.' : ''} Setelah itu catat yang benar sebagai penerimaan baru.
          </p>
          <p className="text-xs text-slate-400">HPP pesanan yang sudah dikonfirmasi tidak berubah. Bila barang ini sudah dihitung lewat stock opname sesudah diterima, hitung lagi setelah selesai. Meminta verifikasi ulang (MFA).</p>
          <TextField id="kopi-receipt-void-reason" label="Alasan" value={reason} onChange={setReason} maxLength={200} required error={kopiFieldText(error, 'reason')} />
          <KopiFieldErrors error={error} shown={['reason']} />
          {error && !hasFieldErrors(error) ? <ErrorBanner message={describeKopiError(error)} /> : null}
          <div className="flex justify-end gap-2">
            <button ref={back} type="button" className={buttonClass.secondary} disabled={busy} onClick={onClose}>
              Kembali
            </button>
            <button type="submit" className={buttonClass.danger} disabled={busy || reason.trim() === ''}>
              {busy ? 'Membatalkan…' : 'Batalkan penerimaan'}
            </button>
          </div>
        </form>
      )}
    </QuoteDialog>
  );
}
