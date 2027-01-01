'use client';

import { useId, useState, type FormEvent } from 'react';

import { api, fieldErrorFor } from '@/lib/api';
import {
  DATE_FORMAT_LABELS,
  describeRoyaltyError,
  ROYALTY_FIELD_LABELS,
  royaltyFieldErrorText,
} from '@/lib/royaltyFormat';
import { visibleText } from '@/lib/safeText';
import {
  ROYALTY_CURRENCIES,
  ROYALTY_DATE_FORMATS,
  ROYALTY_FIELDS,
  type RoyaltyField,
  type RoyaltyMapping,
} from '@/lib/types';

import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass } from '../ui';

const NOT_MAPPED = '— tidak dipetakan —';
const NAME_MAX = 100;

/**
 * Builds a column mapping from the header of the file being imported (DESIGN section 5.8). Every select offers
 * exactly the report's column names and nothing else; they are untrusted text, shown with hidden characters
 * revealed, and sent back to the API as written. The API validates the mapping again (required fields, the
 * currency list, text rules) and saves a new immutable version under the same name.
 */
export function MappingEditor({
  businessUnitId,
  platformKey,
  delimiter,
  header,
  onSaved,
}: {
  businessUnitId: string;
  platformKey: string;
  delimiter: string;
  header: string[];
  onSaved: (mapping: RoyaltyMapping) => void;
}) {
  const base = useId();
  const [name, setName] = useState('');
  const [columns, setColumns] = useState<Partial<Record<RoyaltyField, string>>>({});
  const [dateFormat, setDateFormat] = useState<string>('YYYY-MM-DD');
  const [decimalSeparator, setDecimalSeparator] = useState('.');
  const [fixedCurrency, setFixedCurrency] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const choices = Array.from(new Set(header));

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(undefined);
    const mapped = Object.fromEntries(Object.entries(columns).filter(([, column]) => column)) as Partial<Record<RoyaltyField, string>>;
    try {
      const mapping = await api.post<RoyaltyMapping>('/api/v1/stock/royalties/mappings', {
        business_unit_id: businessUnitId,
        platform_key: platformKey,
        name: name.trim(),
        columns: mapped,
        fixed_currency: fixedCurrency || null,
        date_format: dateFormat,
        decimal_separator: decimalSeparator,
        delimiter,
      });
      setBusy(false);
      onSaved(mapping);
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  const nameError = royaltyFieldErrorText(fieldErrorFor(error, 'name'));
  const currencyError = royaltyFieldErrorText(fieldErrorFor(error, 'fixed_currency'));
  const fieldErrors = ROYALTY_FIELDS.map((field) => royaltyFieldErrorText(fieldErrorFor(error, `columns.${field}`)));
  const anyFieldError = Boolean(nameError || currencyError || fieldErrors.some(Boolean));

  return (
    <form onSubmit={(event) => void save(event)} className="space-y-4" data-testid="mapping-editor" noValidate>
      <p className="text-sm text-slate-400">
        Pilih kolom laporan untuk tiap isian. Wajib: tanggal, ID aset atau nama file, bruto atau neto, dan mata uang (atau mata uang
        tetap). Nama kolom diambil dari header file ini.
      </p>
      <div>
        <label htmlFor={`${base}-name`} className={labelClass}>
          Nama pemetaan
        </label>
        <input
          id={`${base}-name`}
          className={inputClass}
          maxLength={NAME_MAX}
          value={name}
          onChange={(event) => setName(event.target.value)}
          aria-invalid={nameError ? true : undefined}
          aria-describedby={nameError ? `${base}-name-error` : undefined}
        />
        <FieldHint id={`${base}-name-error`} error={nameError} />
      </div>
      <div className="grid gap-3 md:grid-cols-2">
        {ROYALTY_FIELDS.map((field, index) => {
          const id = `${base}-${field}`;
          const fieldError = fieldErrors[index];
          return (
            <div key={field}>
              <label htmlFor={id} className={labelClass}>
                {ROYALTY_FIELD_LABELS[field]}
              </label>
              <select
                id={id}
                className={inputClass}
                value={columns[field] ?? ''}
                onChange={(event) => setColumns((previous) => ({ ...previous, [field]: event.target.value }))}
                aria-invalid={fieldError ? true : undefined}
                aria-describedby={fieldError ? `${id}-error` : undefined}
              >
                <option value="">{NOT_MAPPED}</option>
                {choices.map((column) => (
                  <option key={column} value={column}>
                    {visibleText(column)}
                  </option>
                ))}
              </select>
              <FieldHint id={`${id}-error`} error={fieldError} />
            </div>
          );
        })}
      </div>
      <div className="grid gap-3 md:grid-cols-3">
        <div>
          <label htmlFor={`${base}-date-format`} className={labelClass}>
            Format tanggal
          </label>
          <select id={`${base}-date-format`} className={inputClass} value={dateFormat} onChange={(event) => setDateFormat(event.target.value)}>
            {ROYALTY_DATE_FORMATS.map((format) => (
              <option key={format} value={format}>
                {DATE_FORMAT_LABELS[format]}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor={`${base}-decimal`} className={labelClass}>
            Pemisah desimal
          </label>
          <select id={`${base}-decimal`} className={inputClass} value={decimalSeparator} onChange={(event) => setDecimalSeparator(event.target.value)}>
            <option value=".">Titik (12.50)</option>
            <option value=",">Koma (12,50)</option>
          </select>
        </div>
        <div>
          <label htmlFor={`${base}-fixed-currency`} className={labelClass}>
            Mata uang tetap
          </label>
          <select
            id={`${base}-fixed-currency`}
            className={inputClass}
            value={fixedCurrency}
            onChange={(event) => setFixedCurrency(event.target.value)}
            aria-invalid={currencyError ? true : undefined}
            aria-describedby={currencyError ? `${base}-fixed-currency-error` : undefined}
          >
            <option value="">Dari kolom mata uang</option>
            {ROYALTY_CURRENCIES.map((currency) => (
              <option key={currency} value={currency}>
                {currency}
              </option>
            ))}
          </select>
          <FieldHint id={`${base}-fixed-currency-error`} error={currencyError} />
        </div>
      </div>
      {error && !anyFieldError ? <ErrorBanner message={describeRoyaltyError(error)} /> : null}
      <button type="submit" className={buttonClass.primary} disabled={busy}>
        {busy ? 'Menyimpan…' : 'Simpan pemetaan'}
      </button>
    </form>
  );
}
