'use client';

import { ApiError } from '@/lib/api';
import { clientFieldErrorText, parseRupiahInput } from '@/lib/clientFormat';
import { visibleText } from '@/lib/safeText';

import { FieldHint, inputClass, labelClass } from '../ui';

/** The code of the API's field error for `name` ("email", "body.email", "lines.0.quantity"); undefined if none. */
export function fieldCode(error: unknown, name: string): string | undefined {
  if (!(error instanceof ApiError)) {
    return undefined;
  }
  const normalized = (field: string) => field.replace(/^body\./, '').replace(/\[(\d+)\]/g, '.$1');
  return error.fieldErrors.find((item) => normalized(item.field) === name)?.code;
}

/**
 * The typed amounts of a form read as whole rupiah (see `parseRupiahInput`). An amount that cannot be read
 * becomes a local field error shaped like the API's, so the form shows it next to its input and sends nothing.
 */
export function readRupiahFields<K extends string>(
  values: Record<K, string>,
): { amounts: Record<K, string>; error?: undefined } | { amounts?: undefined; error: ApiError } {
  const amounts = {} as Record<K, string>;
  const refused: string[] = [];
  for (const [field, value] of Object.entries(values) as [K, string][]) {
    const digits = parseRupiahInput(value);
    if (digits === null) {
      refused.push(field);
    } else {
      amounts[field] = digits;
    }
  }
  if (refused.length > 0) {
    return { error: new ApiError(400, 'VALIDATION_FAILED', 'Periksa isian.', null, refused.map((field) => ({ field, code: 'rupiah_format' }))) };
  }
  return { amounts };
}

/** True for the local error of `readRupiahFields`, which editing an amount clears (a server refusal stays). */
export function isRupiahFormatError(error: unknown): boolean {
  return error instanceof ApiError && error.fieldErrors.length > 0 && error.fieldErrors.every((item) => item.code === 'rupiah_format');
}

/** Indonesian text of the field error for `name`, if any. */
export function fieldText(error: unknown, name: string): string | undefined {
  return clientFieldErrorText(fieldCode(error, name));
}

/** One labelled input (or textarea) with its field error; the label names the field for assistive tech. */
export function TextField({
  id,
  label,
  value,
  onChange,
  error,
  multiline = false,
  rows = 3,
  maxLength,
  type = 'text',
  inputMode,
  required = false,
  disabled = false,
  hint,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  error?: string;
  multiline?: boolean;
  rows?: number;
  maxLength?: number;
  type?: 'text' | 'email' | 'tel' | 'date' | 'time';
  inputMode?: 'numeric' | 'text' | 'tel' | 'email';
  required?: boolean;
  disabled?: boolean;
  hint?: string;
}) {
  const errorId = `${id}-error`;
  const common = {
    id,
    className: inputClass,
    value,
    maxLength,
    required,
    disabled,
    'aria-invalid': error ? true : undefined,
    'aria-describedby': error ? errorId : hint ? `${id}-hint` : undefined,
  } as const;
  return (
    <div>
      <label htmlFor={id} className={labelClass}>
        {label}
      </label>
      {multiline ? (
        <textarea {...common} rows={rows} onChange={(event) => onChange(event.target.value)} />
      ) : (
        <input {...common} type={type} inputMode={inputMode} onChange={(event) => onChange(event.target.value)} />
      )}
      {hint && !error ? (
        <p id={`${id}-hint`} className="mt-1 text-xs text-slate-500">
          {hint}
        </p>
      ) : null}
      <FieldHint id={errorId} error={error} />
    </div>
  );
}

/** Field errors the form does not show next to an input (e.g. on a nested item), as a readable list. */
export function OtherFieldErrors({ error, shown, labels }: { error: unknown; shown: readonly string[]; labels?: Record<string, string> }) {
  if (!(error instanceof ApiError) || error.fieldErrors.length === 0) {
    return null;
  }
  const rest = error.fieldErrors.filter((item) => !shown.includes(item.field.replace(/^body\./, '')));
  if (rest.length === 0) {
    return null;
  }
  return (
    <ul className="list-disc space-y-1 pl-5 text-xs text-rose-300" data-testid="field-errors">
      {rest.map((item, index) => {
        const field = item.field.replace(/^body\./, '');
        const name = labels && Object.hasOwn(labels, field) ? labels[field] : visibleText(field);
        return <li key={`${item.field}:${index}`}>{`${name}: ${clientFieldErrorText(item.code) ?? ''}`}</li>;
      })}
    </ul>
  );
}

/** `""` → null, else the text as typed (the API trims and checks it). */
export function optional(value: string): string | null {
  return value.trim() === '' ? null : value;
}

/** A whole number typed in a form, or null when the field is empty or not a whole number. */
export function wholeNumber(value: string): number | null {
  const text = value.trim();
  return /^\d{1,9}$/.test(text) ? Number(text) : null;
}
