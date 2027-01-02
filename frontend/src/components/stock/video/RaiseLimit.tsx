'use client';

import { useId, useState } from 'react';
import type { FormEvent } from 'react';

import { api, ApiError } from '@/lib/api';
import type { StockVideo, StockVideoVersion } from '@/lib/types';
import { describeVideoError, pageIsBehind, roundedUsd, typedUsd } from '@/lib/videoFormat';

import { buttonClass, ErrorBanner, inputClass } from '../../ui';

const NOT_AN_AMOUNT = 'Tulis jumlah dolar, misalnya 7 atau 7,50.';
const REFUSALS: Record<string, string> = {
  ALREADY_SPENT: 'Harus lebih besar dari yang sudah terpakai.',
  ABOVE_DAILY_LIMIT: 'Tidak boleh melewati batas satu hari.',
  OUT_OF_RANGE: NOT_AN_AMOUNT,
};

/**
 * A version stopped because it reached what it may cost. What is finished stays paid for, so the Owner may let it cost
 * more and it goes on from there. The API checks the amount and asks for a second factor of at most 15 minutes ago.
 */
export function RaiseLimit({ version, onChanged }: { version: StockVideoVersion; onChanged: () => void }) {
  const [amount, setAmount] = useState('');
  const [busy, setBusy] = useState(false);
  const [refusal, setRefusal] = useState<string>();
  const [error, setError] = useState<unknown>(undefined);
  const id = useId();

  async function submit(event: FormEvent) {
    event.preventDefault();
    const limit = typedUsd(amount);
    setError(undefined);
    setRefusal(limit === null ? NOT_AN_AMOUNT : undefined);
    if (limit === null) {
      return;
    }
    setBusy(true);
    try {
      await api.post<StockVideo>(`/api/v1/stock/video-versions/${version.id}/retry`, { limit_usd: limit });
      onChanged();
    } catch (caught) {
      const code = caught instanceof ApiError ? caught.fieldErrors.find((one) => one.field === 'limit_usd')?.code : undefined;
      if (code !== undefined && Object.hasOwn(REFUSALS, code)) {
        setRefusal(REFUSALS[code]);
      } else {
        setError(caught);
      }
      if (pageIsBehind(caught)) {
        onChanged();
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={(event) => void submit(event)} className="space-y-2 rounded-lg border border-white/10 bg-white/5 p-3">
      <label htmlFor={id} className="block text-sm text-slate-200">
        Batas baru untuk video ini (US$)
      </label>
      <p id={`${id}-facts`} className="text-xs text-slate-400">
        Terpakai {roundedUsd(version.cost_usd)} dari batas {roundedUsd(version.limit_usd)}. Paling tinggi{' '}
        {roundedUsd(version.may_reach_usd ?? version.limit_usd)}, yaitu batas semua video satu hari.
      </p>
      <input
        id={id}
        className={inputClass}
        inputMode="decimal"
        autoComplete="off"
        value={amount}
        onChange={(event) => setAmount(event.target.value)}
        aria-describedby={refusal === undefined ? `${id}-facts` : `${id}-facts ${id}-refusal`}
        aria-invalid={refusal !== undefined}
      />
      {refusal === undefined ? null : (
        <p id={`${id}-refusal`} role="alert" className="text-xs text-rose-200">
          {refusal}
        </p>
      )}
      {error ? <ErrorBanner message={describeVideoError(error)} /> : null}
      <button type="submit" className={buttonClass.primary} disabled={busy}>
        {busy ? 'Melanjutkan…' : 'Naikkan dan lanjutkan'}
      </button>
    </form>
  );
}
