'use client';

import { useId, useState } from 'react';

import { api } from '@/lib/api';
import { describeKopiError, kopiUnitLabel } from '@/lib/kopiFormat';
import { visibleText } from '@/lib/safeText';
import type { KopiItem, KopiWasteEntry } from '@/lib/types';

import { buttonClass, ErrorBanner, inputClass, labelClass } from '../ui';
import { hasFieldErrors, KopiFieldErrors, kopiFieldText, TextField, useIntentKey } from './fields';

/** Records stock thrown away with its reason (one line); the API values it at the moving average. */
export function WasteForm({ items, onRecorded }: { items: readonly KopiItem[]; onRecorded: (entry: KopiWasteEntry) => void }) {
  const [itemId, setItemId] = useState('');
  const [quantity, setQuantity] = useState('');
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [key, renewKey] = useIntentKey();
  const ids = { item: useId(), quantity: useId(), reason: useId() };
  const usable = items.filter((item) => item.status === 'ACTIVE');
  const item = usable.find((entry) => entry.id === itemId);

  async function submit() {
    setBusy(true);
    setError(undefined);
    try {
      const entry = await api.post<KopiWasteEntry>('/api/v1/kopi/waste', { item_id: itemId, quantity, reason }, { idempotencyKey: key });
      renewKey();
      setQuantity('');
      setReason('');
      onRecorded(entry);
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
        <div>
          <label htmlFor={ids.item} className={labelClass}>
            Barang
          </label>
          <select id={ids.item} className={inputClass} value={itemId} onChange={(event) => setItemId(event.target.value)}>
            <option value="">Pilih barang…</option>
            {usable.map((entry) => (
              <option key={entry.id} value={entry.id}>
                {`${visibleText(entry.code)} — ${visibleText(entry.name)}`}
              </option>
            ))}
          </select>
          <p className="mt-1 text-xs text-rose-300">{kopiFieldText(error, 'item_id')}</p>
        </div>
        <TextField id={ids.quantity} label={`Jumlah terbuang (${item ? kopiUnitLabel(item.base_unit) : 'satuan dasar'})`} value={quantity} onChange={setQuantity} error={kopiFieldText(error, 'quantity')} />
        <TextField id={ids.reason} label="Alasan" value={reason} onChange={setReason} maxLength={200} required error={kopiFieldText(error, 'reason')} />
      </div>
      <KopiFieldErrors error={error} shown={['item_id', 'quantity', 'reason']} />
      {error && !hasFieldErrors(error) ? <ErrorBanner message={describeKopiError(error)} /> : null}
      <div className="flex justify-end">
        <button type="submit" className={buttonClass.primary} disabled={busy || !itemId}>
          {busy ? 'Menyimpan…' : 'Catat waste'}
        </button>
      </div>
    </form>
  );
}
