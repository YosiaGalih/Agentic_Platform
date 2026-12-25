'use client';

import { useId, useRef, useState, type ReactNode } from 'react';

import { api, fieldErrorsByName } from '@/lib/api';
import { clientFieldErrorText, describeClientError } from '@/lib/clientFormat';

import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass } from '../ui';
import { QuoteDialog } from './QuoteDialog';

/** The API's limit for a reason (void, reject, reverse, cancel). */
export const REASON_MAX = 500;

/**
 * A consequential step that needs a written reason (void an invoice, reject or reverse a payment, reject or
 * cancel a refund, cancel a project): what it does, the reason, and a confirm button. Focus starts on
 * "Batal". `idempotencyKey` is sent when the command takes one; `errors` names what a shared code means here.
 */
export function ReasonDialog<T>({
  title,
  testId,
  path,
  confirmLabel,
  reasonLabel = 'Alasan',
  idempotencyKey,
  errors,
  children,
  onCancel,
  onDone,
}: {
  title: string;
  testId: string;
  path: string;
  confirmLabel: string;
  reasonLabel?: string;
  idempotencyKey?: string;
  errors?: Readonly<Record<string, string>>;
  children?: ReactNode;
  onCancel: () => void;
  onDone: (result: T) => void;
}) {
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const reasonId = useId();
  const cancelButton = useRef<HTMLButtonElement>(null);

  async function confirm() {
    setBusy(true);
    setError(undefined);
    try {
      onDone(await api.post<T>(path, { reason: reason.trim() }, idempotencyKey ? { idempotencyKey } : {}));
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  const reasonError = clientFieldErrorText(fieldErrorsByName(error).reason);
  return (
    <QuoteDialog title={title} testId={testId} busy={busy} onCancel={onCancel} cancelButton={cancelButton}>
      {() => (
        <>
          {children}
          <div>
            <label htmlFor={reasonId} className={labelClass}>
              {reasonLabel}
            </label>
            <textarea
              id={reasonId}
              className={inputClass}
              rows={3}
              maxLength={REASON_MAX}
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              aria-invalid={reasonError ? true : undefined}
              aria-describedby={reasonError ? `${reasonId}-error` : undefined}
            />
            <FieldHint id={`${reasonId}-error`} error={reasonError} />
          </div>
          {error && !reasonError ? <ErrorBanner message={describeClientError(error, errors)} /> : null}
          <div className="flex flex-wrap justify-end gap-2">
            <button ref={cancelButton} type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
              Batal
            </button>
            <button type="button" className={buttonClass.danger} onClick={() => void confirm()} disabled={busy || reason.trim().length === 0}>
              {busy ? 'Mengirim…' : confirmLabel}
            </button>
          </div>
        </>
      )}
    </QuoteDialog>
  );
}
