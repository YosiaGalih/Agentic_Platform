'use client';

import { useId, useRef, useState } from 'react';

import { api } from '@/lib/api';
import { parseRupiahInput } from '@/lib/clientFormat';
import { describeKopiError, formatValue, PAYMENT_METHOD_LABELS } from '@/lib/kopiFormat';
import type { KopiChannelKind, KopiOrder, KopiPaymentMethod, KopiRefund } from '@/lib/types';

import { QuoteDialog } from '../clients/QuoteDialog';
import { buttonClass, ErrorBanner } from '../ui';
import { hasFieldErrors, KopiFieldErrors, kopiFieldText, SelectField, TextField, useIntentKey } from './fields';
import { methodsFor } from './PaymentBar';

/**
 * Asks for a refund on a paid order (DESIGN section 5.5): an amount up to what the API says is refundable, a
 * method that fits the channel, and a reason. The Owner approves it with a fresh MFA before any money leaves; the
 * API refuses more than the order holds (REFUND_EXCEEDS_RECEIVED). One Idempotency-Key per request.
 */
export function RefundDialog({ order, channelKind, onClose, onRequested }: { order: KopiOrder; channelKind: KopiChannelKind | undefined; onClose: () => void; onRequested: (refund: KopiRefund) => void }) {
  const methods = methodsFor(channelKind);
  const [amount, setAmount] = useState('');
  const [method, setMethod] = useState<KopiPaymentMethod>(methods[0]!);
  const [reason, setReason] = useState('');
  const [localError, setLocalError] = useState<string | undefined>(undefined);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [key] = useIntentKey();
  const cancel = useRef<HTMLButtonElement>(null);
  const ids = { amount: useId(), method: useId(), reason: useId() };

  async function submit() {
    const digits = parseRupiahInput(amount);
    if (!digits || /^0+$/.test(digits)) {
      setLocalError('Isi jumlah dalam rupiah, misalnya 25.000.');
      return;
    }
    setLocalError(undefined);
    setBusy(true);
    setError(undefined);
    try {
      onRequested(await api.post<KopiRefund>(`/api/v1/kopi/orders/${order.id}/refunds`, { amount: digits, method, reason }, { idempotencyKey: key }));
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <QuoteDialog title={`Minta refund ${order.number ?? ''}`.trim()} testId="kopi-refund-dialog" busy={busy} onCancel={onClose} cancelButton={cancel}>
      {() => (
        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            void submit();
          }}
        >
          <p className="text-sm text-slate-300">{`Bisa direfund: ${formatValue(order.money.refundable)}`}</p>
          <TextField id={ids.amount} label="Jumlah refund (Rp)" value={amount} onChange={setAmount} inputMode="numeric" required error={localError ?? kopiFieldText(error, 'amount')} />
          <SelectField id={ids.method} label="Cara pengembalian" value={method} onChange={setMethod} options={methods.map((entry) => ({ value: entry, label: PAYMENT_METHOD_LABELS[entry] }))} />
          <TextField id={ids.reason} label="Alasan" value={reason} onChange={setReason} maxLength={200} required error={kopiFieldText(error, 'reason')} />
          <p className="text-xs text-slate-400">Refund menunggu persetujuan Owner sebelum uang dikembalikan.</p>
          <KopiFieldErrors error={error} shown={['amount', 'reason', 'method']} />
          {error && !hasFieldErrors(error) ? <ErrorBanner message={describeKopiError(error)} /> : null}
          <div className="flex justify-end gap-2">
            <button ref={cancel} type="button" className={buttonClass.secondary} disabled={busy} onClick={onClose}>
              Batal
            </button>
            <button type="submit" className={buttonClass.primary} disabled={busy || reason.trim() === ''}>
              {busy ? 'Mengirim…' : 'Kirim permintaan'}
            </button>
          </div>
        </form>
      )}
    </QuoteDialog>
  );
}
