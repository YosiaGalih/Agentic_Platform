'use client';

import { useRouter } from 'next/navigation';
import { useId, useRef, useState, type FormEvent } from 'react';

import { api, ApiError, fieldErrorFor } from '@/lib/api';
import { describeRoyaltyError, royaltyFieldErrorText } from '@/lib/royaltyFormat';
import { platformLabel } from '@/lib/stockFormat';
import { ROYALTY_CURRENCIES, STOCK_PLATFORM_KEYS, type RoyaltyImport } from '@/lib/types';

import { buttonClass, cx, ErrorBanner, FieldHint, inputClass, labelClass } from '../ui';

/** The API's limit of typed lines per import. */
const MAX_LINES = 50;
const INTEGER = /^-?\d+$/;

type TextField = 'period_date' | 'currency' | 'external_asset_id' | 'filename' | 'gross_amount' | 'withholding_amount' | 'net_amount';

interface Draft {
  key: string;
  period_date: string;
  currency: string;
  external_asset_id: string;
  filename: string;
  gross_amount: string;
  withholding_amount: string;
  net_amount: string;
  units: string;
}

const FIELDS: ReadonlyArray<{ name: TextField | 'units'; label: string; type?: string; inputMode?: 'decimal' | 'numeric'; maxLength?: number }> = [
  { name: 'period_date', label: 'Tanggal', type: 'date' },
  { name: 'currency', label: 'Mata uang' },
  { name: 'external_asset_id', label: 'ID aset', maxLength: 200 },
  { name: 'filename', label: 'Nama file', maxLength: 255 },
  { name: 'gross_amount', label: 'Bruto', inputMode: 'decimal', maxLength: 40 },
  { name: 'withholding_amount', label: 'Potongan', inputMode: 'decimal', maxLength: 40 },
  { name: 'net_amount', label: 'Neto', inputMode: 'decimal', maxLength: 40 },
  { name: 'units', label: 'Unit', inputMode: 'numeric', maxLength: 8 },
];

function emptyDraft(): Draft {
  return {
    key: crypto.randomUUID(),
    period_date: '',
    currency: '',
    external_asset_id: '',
    filename: '',
    gross_amount: '',
    withholding_amount: '',
    net_amount: '',
    units: '',
  };
}

/** The request body of one typed line: only what was filled in, amounts as the decimal text typed. */
function lineBody(draft: Draft): Record<string, string | number> {
  const body: Record<string, string | number> = {};
  for (const name of ['period_date', 'currency', 'external_asset_id', 'filename', 'gross_amount', 'withholding_amount', 'net_amount'] as const) {
    const value = draft[name].trim();
    if (value) {
      body[name] = value;
    }
  }
  const units = draft.units.trim();
  if (INTEGER.test(units)) {
    body.units = Number.parseInt(units, 10);
  }
  return body;
}

/**
 * Typed royalty lines (at most 50) for a marketplace whose report cannot be imported (DESIGN section 5.8): they
 * become a `MANUAL` import in preview and follow the same posting approval. Amounts are sent as the decimal
 * text typed (a dot for decimals); the API parses and limits them, and names a refused field as
 * `lines.<n>.<field>`, shown next to that field.
 */
export function ManualEntry({ businessUnitId }: { businessUnitId: string }) {
  const router = useRouter();
  const base = useId();
  const [platformKey, setPlatformKey] = useState<string>(STOCK_PLATFORM_KEYS[0]);
  const [drafts, setDrafts] = useState<Draft[]>(() => [emptyDraft()]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [unitsInvalid, setUnitsInvalid] = useState<number[]>([]);
  const pending = useRef<{ body: string; key: string } | null>(null);

  function change(index: number, name: keyof Omit<Draft, 'key'>, value: string) {
    setDrafts((previous) => previous.map((draft, position) => (position === index ? { ...draft, [name]: value } : draft)));
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const badUnits = drafts.flatMap((draft, index) => (draft.units.trim() && !INTEGER.test(draft.units.trim()) ? [index] : []));
    setUnitsInvalid(badUnits);
    if (badUnits.length > 0) {
      return;
    }
    const body = { business_unit_id: businessUnitId, platform_key: platformKey, lines: drafts.map(lineBody) };
    const serialized = JSON.stringify(body);
    if (pending.current?.body !== serialized) {
      pending.current = { body: serialized, key: crypto.randomUUID() };
    }
    setBusy(true);
    setError(undefined);
    try {
      const created = await api.post<RoyaltyImport>('/api/v1/stock/royalties/imports/manual', body, { idempotencyKey: pending.current.key });
      router.push(`/stock/royalties/${created.id}`);
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  const lineErrors = drafts.map((_, index) =>
    Object.fromEntries(
      FIELDS.map(({ name }) => [
        name,
        name === 'units' && unitsInvalid.includes(index)
          ? 'Isi dengan bilangan bulat.'
          : royaltyFieldErrorText(fieldErrorFor(error, `lines.${index}.${name}`)),
      ]),
    ) as Record<string, string | undefined>,
  );
  const shownInFields = lineErrors.some((errors) => Object.values(errors).some(Boolean));
  const generalError = error && !shownInFields ? describeRoyaltyError(error) : null;
  const linesError = error instanceof ApiError ? royaltyFieldErrorText(error.fieldErrors.find((item) => item.field === 'lines')?.code) : undefined;

  return (
    <form onSubmit={(event) => void submit(event)} className="space-y-4" noValidate>
      <p className="text-sm text-slate-400">
        Untuk marketplace yang laporannya tidak bisa diimpor. Isi tanggal, mata uang, ID aset atau nama file, dan bruto atau neto. Pakai
        titik untuk desimal, mis. 12.50; nilai negatif untuk refund.
      </p>
      <div className="w-56">
        <label htmlFor={`${base}-platform`} className={labelClass}>
          Marketplace
        </label>
        <select id={`${base}-platform`} className={inputClass} value={platformKey} onChange={(event) => setPlatformKey(event.target.value)}>
          {STOCK_PLATFORM_KEYS.map((key) => (
            <option key={key} value={key}>
              {platformLabel(key)}
            </option>
          ))}
        </select>
      </div>
      <ol className="space-y-3">
        {drafts.map((draft, index) => (
          <li key={draft.key} className="rounded-lg border border-white/10 p-3" data-testid={`manual-line-${index}`}>
            <div className="mb-2 flex items-center justify-between">
              <p className="text-sm font-medium text-slate-200">Baris {index + 1}</p>
              {drafts.length > 1 ? (
                <button
                  type="button"
                  className={buttonClass.ghost}
                  onClick={() => setDrafts((previous) => previous.filter((_, position) => position !== index))}
                >
                  Hapus baris {index + 1}
                </button>
              ) : null}
            </div>
            <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
              {FIELDS.map((field) => {
                const id = `${base}-${index}-${field.name}`;
                const fieldError = lineErrors[index]?.[field.name];
                const common = {
                  id,
                  className: cx(inputClass),
                  'aria-invalid': fieldError ? true : undefined,
                  'aria-describedby': fieldError ? `${id}-error` : undefined,
                } as const;
                return (
                  <div key={field.name}>
                    <label htmlFor={id} className={labelClass}>
                      {field.label} baris {index + 1}
                    </label>
                    {field.name === 'currency' ? (
                      <select {...common} value={draft.currency} onChange={(event) => change(index, 'currency', event.target.value)}>
                        <option value="">Pilih…</option>
                        {ROYALTY_CURRENCIES.map((currency) => (
                          <option key={currency} value={currency}>
                            {currency}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <input
                        {...common}
                        type={field.type ?? 'text'}
                        inputMode={field.inputMode}
                        maxLength={field.maxLength}
                        value={draft[field.name]}
                        onChange={(event) => change(index, field.name, event.target.value)}
                      />
                    )}
                    <FieldHint id={`${id}-error`} error={fieldError} />
                  </div>
                );
              })}
            </div>
          </li>
        ))}
      </ol>
      {linesError ? <ErrorBanner message={linesError} /> : null}
      {generalError ? <ErrorBanner message={generalError} /> : null}
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          className={buttonClass.secondary}
          onClick={() => setDrafts((previous) => [...previous, emptyDraft()])}
          disabled={drafts.length >= MAX_LINES}
        >
          Tambah baris
        </button>
        <button type="submit" className={buttonClass.primary} disabled={busy}>
          {busy ? 'Menyimpan…' : 'Simpan ke pratinjau'}
        </button>
      </div>
    </form>
  );
}
