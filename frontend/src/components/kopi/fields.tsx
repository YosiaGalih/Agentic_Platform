'use client';

import { useCallback, useState } from 'react';

import { ApiError } from '@/lib/api';
import { fieldErrorText } from '@/lib/fieldErrors';
import { kopiFieldErrorText } from '@/lib/kopiFormat';
import { visibleText } from '@/lib/safeText';

import { fieldCode } from '../clients/fields';
import { inputClass, labelClass } from '../ui';

export { optional, TextField } from '../clients/fields';

/** Indonesian text of the API's field error for `name` ("code", "lines.0.quantity"), if any. */
export function kopiFieldText(error: unknown, name: string): string | undefined {
  return kopiFieldErrorText(fieldCode(error, name), fieldErrorText);
}

/** A field error made in the browser, shaped like the API's, for input that cannot be sent at all. */
export function localFieldError(field: string, code = 'invalid'): ApiError {
  return new ApiError(400, 'VALIDATION_FAILED', 'Periksa isian.', null, [{ field, code }]);
}

/** True when the API refused the request with field errors (they are shown next to the fields). */
export function hasFieldErrors(error: unknown): boolean {
  return error instanceof ApiError && error.fieldErrors.length > 0;
}

/** Field errors not shown next to an input (e.g. on a nested line), as a readable list. */
export function KopiFieldErrors({ error, shown = [] }: { error: unknown; shown?: readonly string[] }) {
  if (!(error instanceof ApiError) || error.fieldErrors.length === 0) {
    return null;
  }
  // The API names a line `lines[0].quantity`; forms name it `lines.0.quantity` (see fieldCode).
  const rest = error.fieldErrors.filter((item) => !shown.includes(item.field.replace(/^body\./, '').replace(/\[(\d+)\]/g, '.$1')));
  if (rest.length === 0) {
    return null;
  }
  return (
    <ul className="list-disc space-y-1 pl-5 text-xs text-rose-300" data-testid="field-errors">
      {rest.map((item, index) => (
        <li key={`${item.field}:${index}`}>{`${visibleText(item.field.replace(/^body\./, ''))}: ${
          kopiFieldErrorText(item.code, fieldErrorText) ?? ''
        }`}</li>
      ))}
    </ul>
  );
}

/**
 * One `Idempotency-Key` per user intent (DESIGN section 11): a double click or a retry after a lost answer sends
 * the same key, so the API records the entry once. `renew` starts the next intent after a success.
 */
export function useIntentKey(): [string, () => void] {
  const [key, setKey] = useState(() => crypto.randomUUID());
  const renew = useCallback(() => setKey(crypto.randomUUID()), []);
  return [key, renew];
}

/** A labelled select over fixed options. */
export function SelectField<T extends string>({
  id,
  label,
  value,
  onChange,
  options,
  error,
  disabled = false,
}: {
  id: string;
  label: string;
  value: T;
  onChange: (value: T) => void;
  options: readonly { value: T; label: string }[];
  error?: string;
  disabled?: boolean;
}) {
  return (
    <div>
      <label htmlFor={id} className={labelClass}>
        {label}
      </label>
      <select
        id={id}
        className={inputClass}
        value={value}
        disabled={disabled}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? `${id}-error` : undefined}
        onChange={(event) => onChange(event.target.value as T)}
      >
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
      {error ? (
        <p id={`${id}-error`} className="mt-1 text-xs text-rose-300">
          {error}
        </p>
      ) : null}
    </div>
  );
}
