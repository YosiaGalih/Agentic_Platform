'use client';

import { useId, useState } from 'react';

import { api } from '@/lib/api';
import { parseRupiahInput, rupiahPreview } from '@/lib/clientFormat';
import { CASH_KIND_LABELS, describeKopiError, OWNER_CASH_KINDS } from '@/lib/kopiFormat';
import type { KopiCashKind, KopiCashMovement } from '@/lib/types';

import { buttonClass, ErrorBanner } from '../ui';
import { hasFieldErrors, KopiFieldErrors, kopiFieldText, SelectField, TextField, useIntentKey } from './fields';

const KINDS: readonly KopiCashKind[] = ['MODAL_AWAL', 'KAS_KELUAR', 'SETORAN_OWNER', 'PENGAMBILAN_OWNER'];

/**
 * Records one drawer entry on the current business date (DESIGN section 5.6): the opening float or cash paid from
 * the drawer for anyone with kopi.cash.record, an Owner deposit or drawing only for Finance and the Owner (the API
 * checks kopi.dayclose.manage again). The amount is whole rupiah as typed; the reason is required. One
 * Idempotency-Key per entry, so a double click or a retry records it once.
 */
export function CashMovementForm({ businessUnitId, ownerKinds, onRecorded }: { businessUnitId: string; ownerKinds: boolean; onRecorded: (movement: KopiCashMovement) => void }) {
  const kinds = KINDS.filter((kind) => ownerKinds || !OWNER_CASH_KINDS.has(kind));
  const [kind, setKind] = useState<KopiCashKind>('MODAL_AWAL');
  const [amount, setAmount] = useState('');
  const [reason, setReason] = useState('');
  const [localError, setLocalError] = useState<string | undefined>(undefined);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [key, renewKey] = useIntentKey();
  const ids = { kind: useId(), amount: useId(), reason: useId() };

  async function submit() {
    const digits = parseRupiahInput(amount);
    if (!digits || /^0+$/.test(digits)) {
      setLocalError('Isi jumlah dalam rupiah, misalnya 50.000.');
      return;
    }
    setLocalError(undefined);
    setBusy(true);
    setError(undefined);
    try {
      const movement = await api.post<KopiCashMovement>(
        '/api/v1/kopi/cash-movements',
        { business_unit_id: businessUnitId, kind, amount: digits, reason },
        { idempotencyKey: key },
      );
      renewKey();
      setAmount('');
      setReason('');
      onRecorded(movement);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <div className="grid gap-3 sm:grid-cols-3">
        <SelectField id={ids.kind} label="Jenis" value={kind} onChange={setKind} options={kinds.map((entry) => ({ value: entry, label: CASH_KIND_LABELS[entry] }))} />
        <TextField id={ids.amount} label="Jumlah (Rp)" value={amount} onChange={setAmount} inputMode="numeric" required hint={rupiahPreview(amount)} error={localError ?? kopiFieldText(error, 'amount')} />
        <TextField id={ids.reason} label="Alasan" value={reason} onChange={setReason} maxLength={200} required error={kopiFieldText(error, 'reason')} />
      </div>
      <KopiFieldErrors error={error} shown={['amount', 'reason', 'kind']} />
      {error && !hasFieldErrors(error) ? <ErrorBanner message={describeKopiError(error)} /> : null}
      <div className="flex justify-end">
        <button type="submit" className={buttonClass.primary} disabled={busy || reason.trim() === ''}>
          {busy ? 'Menyimpan…' : 'Catat'}
        </button>
      </div>
    </form>
  );
}
