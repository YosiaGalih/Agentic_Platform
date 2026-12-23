'use client';

import { useId, useRef, useState } from 'react';

import { api } from '@/lib/api';
import { CANCEL_STOCK_LABELS, describeKopiError } from '@/lib/kopiFormat';
import type { KopiCancelStock, KopiOrder } from '@/lib/types';

import { QuoteDialog } from '../clients/QuoteDialog';
import { buttonClass, ErrorBanner } from '../ui';
import { kopiFieldText, TextField } from './fields';

const STOCK_CHOICES: KopiCancelStock[] = ['BELUM_DIBUAT', 'SUDAH_DIBUAT'];

/**
 * Cancels an order with its reason (DESIGN section 5.3). A confirmed order asks "Sudah dibuat?": not made yet
 * puts its stock back at the same cost, already made keeps the stock used and reports it as waste of a cancelled
 * order. Focus starts on "Kembali", never on the cancellation.
 */
export function CancelOrderDialog({ order, onClose, onCancelled }: { order: KopiOrder; onClose: () => void; onCancelled: (order: KopiOrder) => void }) {
  const [reason, setReason] = useState('');
  const [stock, setStock] = useState<KopiCancelStock | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const back = useRef<HTMLButtonElement>(null);
  const reasonId = useId();
  const confirmed = order.status === 'DIKONFIRMASI';

  async function submit() {
    setBusy(true);
    setError(undefined);
    try {
      const cancelled = await api.post<KopiOrder>(`/api/v1/kopi/orders/${order.id}/cancel`, { reason, stock: confirmed ? stock : null });
      onCancelled(cancelled);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <QuoteDialog title={order.number ? `Batalkan pesanan ${order.number}` : 'Batalkan pesanan draf'} testId="kopi-cancel-order-dialog" busy={busy} onCancel={onClose} cancelButton={back}>
      {() => (
        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            void submit();
          }}
        >
          <TextField id={reasonId} label="Alasan pembatalan" value={reason} onChange={setReason} maxLength={200} required error={kopiFieldText(error, 'reason')} />
          {confirmed ? (
            <fieldset className="space-y-2">
              <legend className="text-sm font-medium text-white">Sudah dibuat?</legend>
              {STOCK_CHOICES.map((choice) => (
                <label key={choice} className="flex items-center gap-2 text-sm text-slate-100">
                  <input type="radio" name={`${reasonId}-stock`} checked={stock === choice} onChange={() => setStock(choice)} />
                  {CANCEL_STOCK_LABELS[choice]}
                </label>
              ))}
            </fieldset>
          ) : null}
          {error ? <ErrorBanner message={describeKopiError(error)} /> : null}
          <div className="flex justify-end gap-2">
            <button ref={back} type="button" className={buttonClass.secondary} disabled={busy} onClick={onClose}>
              Kembali
            </button>
            <button type="submit" className={buttonClass.danger} disabled={busy || reason.trim() === '' || (confirmed && stock === null)}>
              {busy ? 'Membatalkan…' : 'Batalkan pesanan'}
            </button>
          </div>
        </form>
      )}
    </QuoteDialog>
  );
}
