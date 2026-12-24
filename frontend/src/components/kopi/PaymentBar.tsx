'use client';

import { useId, useState } from 'react';

import { api } from '@/lib/api';
import { parseRupiahInput } from '@/lib/clientFormat';
import { describeKopiError, formatValue, PAYMENT_METHOD_LABELS, PAYMENT_STATUS_LABELS, PAYMENT_STATUS_TONES, REFERENCE_METHODS } from '@/lib/kopiFormat';
import type { KopiChannelKind, KopiOrder, KopiPaymentMethod } from '@/lib/types';

import { buttonClass, Chip, ErrorBanner } from '../ui';
import { hasFieldErrors, KopiFieldErrors, kopiFieldText, TextField, useIntentKey } from './fields';

/** "151.000" for an amount field, from the API's whole rupiah. */
function amountText(digits: string | null): string {
  return digits ? formatValue(digits).replace(/^Rp /, '') : '';
}

/** The methods a channel is paid with (DESIGN section 5.4): Marketplace on a marketplace channel, never elsewhere. */
export function methodsFor(kind: KopiChannelKind | undefined): KopiPaymentMethod[] {
  return kind === 'MARKETPLACE' ? ['MARKETPLACE'] : ['TUNAI', 'QRIS', 'TRANSFER'];
}

/**
 * Records payments on a confirmed or finished order, one or more (a split payment). The amount starts at what
 * the API says is left; QRIS and Transfer need their reference. One Idempotency-Key per payment: a retry after
 * a lost answer is recorded once. What is received and left is always the API's figure.
 */
export function PaymentBar({ order, channelKind, onRecorded }: { order: KopiOrder; channelKind: KopiChannelKind | undefined; onRecorded: (order: KopiOrder) => void }) {
  const [method, setMethod] = useState<KopiPaymentMethod | null>(null);
  const [amount, setAmount] = useState('');
  const [reference, setReference] = useState('');
  const [localError, setLocalError] = useState<{ amount?: string; reference?: string }>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [key, renewKey] = useIntentKey();
  const ids = { amount: useId(), reference: useId() };
  const { money } = order;
  const open = money.remaining !== null && money.remaining !== '0';

  function choose(next: KopiPaymentMethod) {
    setMethod(next);
    setAmount(amountText(money.remaining));
    setReference('');
    setLocalError({});
    setError(undefined);
  }

  async function submit() {
    if (!method) {
      return;
    }
    const digits = parseRupiahInput(amount);
    const problems: { amount?: string; reference?: string } = {};
    if (!digits || /^0+$/.test(digits)) {
      problems.amount = 'Isi jumlah dalam rupiah, misalnya 25.000.';
    }
    const needsReference = REFERENCE_METHODS.has(method);
    if (needsReference && reference.trim() === '') {
      problems.reference = 'Referensi wajib untuk QRIS dan transfer.';
    }
    setLocalError(problems);
    if (problems.amount || problems.reference) {
      return;
    }
    setBusy(true);
    setError(undefined);
    try {
      const updated = await api.post<KopiOrder>(
        `/api/v1/kopi/orders/${order.id}/payments`,
        { method, amount: digits, reference: reference.trim() === '' ? null : reference.trim() },
        { idempotencyKey: key },
      );
      renewKey();
      setMethod(null);
      onRecorded(updated);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-3" data-testid="kopi-payment-bar">
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <Chip tone={PAYMENT_STATUS_TONES[money.status]}>{PAYMENT_STATUS_LABELS[money.status]}</Chip>
        <span className="text-slate-300">{`Diterima ${formatValue(money.received)}`}</span>
        {money.remaining !== null ? (
          <span className="font-medium text-white" data-testid="kopi-remaining">{`Sisa ${formatValue(money.remaining)}`}</span>
        ) : null}
      </div>
      {open ? (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs uppercase tracking-wide text-slate-400">Bayar:</span>
          {methodsFor(channelKind).map((entry) => (
            <button key={entry} type="button" className={method === entry ? buttonClass.primary : buttonClass.secondary} aria-pressed={method === entry} onClick={() => choose(entry)}>
              {PAYMENT_METHOD_LABELS[entry]}
            </button>
          ))}
        </div>
      ) : null}
      {open && method ? (
        <form
          className="grid gap-3 sm:grid-cols-3"
          onSubmit={(event) => {
            event.preventDefault();
            void submit();
          }}
        >
          <TextField id={ids.amount} label="Jumlah (Rp)" value={amount} onChange={setAmount} inputMode="numeric" error={localError.amount ?? kopiFieldText(error, 'amount')} />
          {REFERENCE_METHODS.has(method) || method === 'MARKETPLACE' ? (
            <TextField
              id={ids.reference}
              label={REFERENCE_METHODS.has(method) ? 'Referensi' : 'Referensi (opsional)'}
              value={reference}
              onChange={setReference}
              maxLength={64}
              error={localError.reference ?? kopiFieldText(error, 'reference')}
            />
          ) : (
            <span />
          )}
          <div className="flex items-end">
            <button type="submit" className={buttonClass.primary} disabled={busy}>
              {busy ? 'Menyimpan…' : 'Catat pembayaran'}
            </button>
          </div>
        </form>
      ) : null}
      <KopiFieldErrors error={error} shown={['amount', 'reference']} />
      {error && !hasFieldErrors(error) ? <ErrorBanner message={describeKopiError(error)} /> : null}
    </div>
  );
}
