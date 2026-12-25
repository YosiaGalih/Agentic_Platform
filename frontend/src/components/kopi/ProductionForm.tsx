'use client';

import { useId, useState } from 'react';

import { api } from '@/lib/api';
import { useApiResource } from '@/lib/hooks';
import { describeKopiError, formatQuantity, kopiUnitLabel } from '@/lib/kopiFormat';
import { visibleText } from '@/lib/safeText';
import type { KopiItem, KopiProductionBatch, KopiRecipe } from '@/lib/types';

import { buttonClass, EmptyState, ErrorBanner, inputClass, labelClass, LoadingState } from '../ui';
import { hasFieldErrors, KopiFieldErrors, kopiFieldText, optional, TextField, useIntentKey } from './fields';

const PRODUCED = new Set(['BAHAN_OLAHAN', 'PRODUK_JADI']);

/**
 * Records production batches of a produced item (a syrup, a bottled product) from its active production recipe:
 * the batch count and what was actually made. The API takes the ingredients off stock and values the output; this
 * form computes nothing. One Idempotency-Key per batch, so a double tap records it once.
 */
export function ProductionForm({ items, onRecorded }: { items: readonly KopiItem[]; onRecorded: (batch: KopiProductionBatch) => void }) {
  const [outputId, setOutputId] = useState('');
  const [batches, setBatches] = useState('1');
  const [actual, setActual] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [key, renewKey] = useIntentKey();
  const ids = { output: useId(), batches: useId(), actual: useId(), note: useId() };
  const outputs = items.filter((item) => item.status === 'ACTIVE' && PRODUCED.has(item.kind));
  const output = outputs.find((item) => item.id === outputId) ?? null;
  const recipes = useApiResource<{ items: KopiRecipe[] }>(output ? `/api/v1/kopi/items/${output.id}/recipes` : null);
  const active = recipes.data?.items.find((recipe) => recipe.status === 'ACTIVE') ?? null;
  const unit = output ? kopiUnitLabel(output.base_unit) : '';

  async function submit() {
    if (!active) return;
    setBusy(true);
    setError(undefined);
    try {
      const body = { recipe_id: active.id, batch_count: batches, actual_yield: actual, note: optional(note) };
      const batch = await api.post<KopiProductionBatch>('/api/v1/kopi/production-batches', body, { idempotencyKey: key });
      renewKey();
      setActual('');
      setNote('');
      onRecorded(batch);
    } catch (caught) {
      setError(caught);
      recipes.reload();
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      className="space-y-3"
      data-testid="kopi-production-form"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <div>
        <label htmlFor={ids.output} className={labelClass}>
          Barang hasil
        </label>
        <select
          id={ids.output}
          className={inputClass}
          value={outputId}
          onChange={(event) => {
            setOutputId(event.target.value);
            setError(undefined);
          }}
        >
          <option value="">Pilih barang hasil…</option>
          {outputs.map((item) => (
            <option key={item.id} value={item.id}>
              {`${visibleText(item.code)} — ${visibleText(item.name)}`}
            </option>
          ))}
        </select>
      </div>
      {output && !recipes.data && !recipes.error ? <LoadingState /> : null}
      {recipes.error ? <ErrorBanner message={describeKopiError(recipes.error)} /> : null}
      {output && recipes.data && !active ? <EmptyState>Barang ini belum punya resep produksi aktif.</EmptyState> : null}
      {output && active ? (
        <div className="space-y-3">
          <div className="rounded-md bg-slate-950/40 p-3 text-sm text-slate-300">
            <p>{`Resep versi ${active.version_number} · Hasil standar per batch: ${formatQuantity(active.standard_yield, output.base_unit)}`}</p>
            <p className="mt-1 text-xs text-slate-400">{`Bahan per batch: ${active.lines.map((line) => `${visibleText(line.item_code)} ${formatQuantity(line.quantity, items.find((item) => item.id === line.item_id)?.base_unit ?? '')}`).join(', ')}`}</p>
          </div>
          <div className="grid gap-3 sm:grid-cols-3">
            <TextField id={ids.batches} label="Jumlah batch" value={batches} onChange={setBatches} error={kopiFieldText(error, 'batch_count')} hint="Boleh pecahan, mis. 0.5." />
            <TextField id={ids.actual} label={`Hasil sebenarnya (${unit})`} value={actual} onChange={setActual} error={kopiFieldText(error, 'actual_yield')} />
            <TextField id={ids.note} label="Catatan (opsional)" value={note} onChange={setNote} maxLength={200} error={kopiFieldText(error, 'note')} />
          </div>
        </div>
      ) : null}
      <KopiFieldErrors error={error} shown={['batch_count', 'actual_yield', 'note']} />
      {error && !hasFieldErrors(error) ? <ErrorBanner message={describeKopiError(error)} /> : null}
      <div className="flex justify-end">
        <button type="submit" className={buttonClass.primary} disabled={busy || !active}>
          {busy ? 'Menyimpan…' : 'Catat produksi'}
        </button>
      </div>
    </form>
  );
}
