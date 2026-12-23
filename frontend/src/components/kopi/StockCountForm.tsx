'use client';

import { useId, useState } from 'react';

import { api } from '@/lib/api';
import { useApiResource } from '@/lib/hooks';
import { describeKopiError, kopiUnitLabel } from '@/lib/kopiFormat';
import { visibleText } from '@/lib/safeText';
import type { KopiStockCount, KopiStockRow } from '@/lib/types';

import { buttonClass, ErrorBanner, inputClass, LoadingState } from '../ui';
import { hasFieldErrors, KopiFieldErrors, kopiFieldText, localFieldError, optional, TextField, useIntentKey } from './fields';

/**
 * A stock count (opname): the counter types what is physically there, item by item; only the filled-in items are
 * sent. The form does not show the system balance, so the count is not anchored on it; the API records the
 * balance at submission and the approver sees the differences. Another person approves (StockCountReview).
 */
export function StockCountForm({ businessUnitId, onSubmitted }: { businessUnitId: string; onSubmitted: (count: KopiStockCount) => void }) {
  const stock = useApiResource<{ items: KopiStockRow[] }>('/api/v1/kopi/stock', { business_unit_id: businessUnitId });
  const [counted, setCounted] = useState<Record<string, string>>({});
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [key, renewKey] = useIntentKey();
  const uid = useId();
  const rows = stock.data?.items ?? [];

  async function submit() {
    const lines = rows.flatMap((row) => {
      const value = (counted[row.item_id] ?? '').trim();
      return value === '' ? [] : [{ item_id: row.item_id, counted_quantity: value }];
    });
    if (lines.length === 0) {
      setError(localFieldError('lines', 'required'));
      return;
    }
    setBusy(true);
    setError(undefined);
    try {
      const count = await api.post<KopiStockCount>('/api/v1/kopi/stock-counts', { business_unit_id: businessUnitId, lines, note: optional(note) }, { idempotencyKey: key });
      renewKey();
      setCounted({});
      setNote('');
      onSubmitted(count);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      className="space-y-3"
      data-testid="kopi-count-form"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      {stock.error ? <ErrorBanner message={describeKopiError(stock.error)} /> : null}
      {!stock.data && !stock.error ? <LoadingState /> : null}
      {rows.length > 0 ? (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {rows.map((row, index) => {
            const id = `${uid}-${index}`;
            return (
              <div key={row.item_id}>
                <label htmlFor={id} className="mb-1 block text-xs font-medium text-slate-300">{`Hitungan ${visibleText(row.code)} (${kopiUnitLabel(row.base_unit)})`}</label>
                <input
                  id={id}
                  className={inputClass}
                  value={counted[row.item_id] ?? ''}
                  placeholder="kosongkan bila tidak dihitung"
                  onChange={(event) => setCounted((current) => ({ ...current, [row.item_id]: event.target.value }))}
                />
                <p className="mt-1 text-xs text-slate-500">{visibleText(row.name)}</p>
              </div>
            );
          })}
        </div>
      ) : null}
      <TextField id={`${uid}-note`} label="Catatan (opsional)" value={note} onChange={setNote} maxLength={200} error={kopiFieldText(error, 'note')} />
      {kopiFieldText(error, 'lines') ? <p className="text-sm text-rose-300">Isi hitungan paling sedikit satu barang.</p> : null}
      <KopiFieldErrors error={error} shown={['lines', 'note']} />
      {error && !hasFieldErrors(error) ? <ErrorBanner message={describeKopiError(error)} /> : null}
      <div className="flex justify-end">
        <button type="submit" className={buttonClass.primary} disabled={busy || rows.length === 0}>
          {busy ? 'Mengirim…' : 'Ajukan opname'}
        </button>
      </div>
    </form>
  );
}
