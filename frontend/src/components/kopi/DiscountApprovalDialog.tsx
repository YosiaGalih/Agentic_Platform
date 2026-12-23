'use client';

import { useId, useRef, useState } from 'react';

import { api } from '@/lib/api';
import { describeKopiError, formatPercent, formatValue } from '@/lib/kopiFormat';
import type { KopiOrder } from '@/lib/types';

import { QuoteDialog } from '../clients/QuoteDialog';
import { buttonClass, ErrorBanner } from '../ui';
import { kopiFieldText, TextField } from './fields';

/**
 * The Owner's decision on a discount above the policy (DESIGN section 7). It shows the discount and the total the
 * API computed and sends the order's `payload_hash` as shown, so a decision never covers an order changed since
 * (409 ORDER_CHANGED). Both decisions need a fresh MFA (the API asks for it); a rejection carries its reason.
 * Focus starts on "Batal".
 */
export function DiscountApprovalDialog({ order, onClose, onDecided }: { order: KopiOrder; onClose: () => void; onDecided: (order: KopiOrder) => void }) {
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const cancel = useRef<HTMLButtonElement>(null);
  const reasonId = useId();
  const { discount, totals } = order;

  async function decide(decision: 'APPROVED' | 'REJECTED') {
    setBusy(true);
    setError(undefined);
    try {
      const decided = await api.post<KopiOrder>(`/api/v1/kopi/orders/${order.id}/discount-approval`, {
        decision,
        payload_hash: order.payload_hash,
        reason: decision === 'REJECTED' ? reason : null,
      });
      onDecided(decided);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <QuoteDialog title="Putuskan diskon pesanan" testId="kopi-discount-dialog" busy={busy} onCancel={onClose} cancelButton={cancel}>
      {() => (
        <div className="space-y-4">
          <dl className="grid grid-cols-2 gap-2 text-sm">
            <dt className="text-slate-400">{discount.kind === 'PERSEN' ? `Diskon ${formatPercent(discount.value)}` : 'Diskon rupiah'}</dt>
            <dd className="text-right tabular-nums text-white">{formatValue(totals?.discount ?? null)}</dd>
            <dt className="text-slate-400">Subtotal</dt>
            <dd className="text-right tabular-nums text-white">{formatValue(totals?.subtotal ?? null)}</dd>
            <dt className="text-slate-400">Total setelah diskon</dt>
            <dd className="text-right font-semibold tabular-nums text-white">{formatValue(totals?.total ?? null)}</dd>
          </dl>
          <p className="text-xs text-slate-400">Persetujuan berlaku untuk pesanan persis seperti ini; perubahan isi pesanan membatalkannya. Butuh verifikasi MFA baru.</p>
          <TextField id={reasonId} label="Alasan penolakan" value={reason} onChange={setReason} maxLength={200} hint="Wajib bila diskon ditolak." error={kopiFieldText(error, 'reason')} />
          {error ? <ErrorBanner message={describeKopiError(error)} /> : null}
          <div className="flex flex-wrap justify-end gap-2">
            <button ref={cancel} type="button" className={buttonClass.secondary} disabled={busy} onClick={onClose}>
              Batal
            </button>
            <button type="button" className={buttonClass.danger} disabled={busy || reason.trim() === ''} onClick={() => void decide('REJECTED')}>
              Tolak diskon
            </button>
            <button type="button" className={buttonClass.primary} disabled={busy} onClick={() => void decide('APPROVED')}>
              Setujui diskon
            </button>
          </div>
        </div>
      )}
    </QuoteDialog>
  );
}
