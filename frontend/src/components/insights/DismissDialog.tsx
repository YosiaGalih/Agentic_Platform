'use client';

import { useId, useRef, useState } from 'react';

import { fieldErrorsByName } from '@/lib/api';
import { fieldErrorText } from '@/lib/fieldErrors';
import { describeInsightError } from '@/lib/insightFormat';
import { visibleText } from '@/lib/safeText';
import type { Recommendation } from '@/lib/types';

import { QuoteDialog } from '../clients/QuoteDialog';
import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass } from '../ui';

/** The API's limit for the reason, on one line. */
const REASON_MAX = 300;

/** Hides one recommendation for 90 days with a written reason. `onConfirm` sends it; what it throws is shown here. */
export function DismissDialog({
  item,
  onConfirm,
  onCancel,
}: {
  item: Recommendation;
  onConfirm: (reason: string) => Promise<void>;
  onCancel: () => void;
}) {
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const cancelButton = useRef<HTMLButtonElement>(null);
  const reasonId = useId();
  const reasonError = fieldErrorText(fieldErrorsByName(error).reason);

  async function confirm() {
    setBusy(true);
    setError(undefined);
    try {
      await onConfirm(reason.trim());
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <QuoteDialog title="Abaikan rekomendasi" testId="dismiss-dialog" busy={busy} onCancel={onCancel} cancelButton={cancelButton}>
      {() => (
        <form
          className="space-y-4 text-sm text-slate-300"
          noValidate
          onSubmit={(event) => {
            event.preventDefault();
            void confirm();
          }}
        >
          <p className="font-medium text-white">{visibleText(item.title)}</p>
          <p>
            Rekomendasi ini hilang dari daftar semua Owner selama 90 hari, lalu muncul lagi bila masalahnya masih ada. Alasannya tercatat bersama nama Anda.
          </p>
          <div>
            <label htmlFor={reasonId} className={labelClass}>
              Alasan
            </label>
            <input
              id={reasonId}
              className={inputClass}
              autoComplete="off"
              maxLength={REASON_MAX}
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              disabled={busy}
              aria-invalid={reasonError ? true : undefined}
              aria-describedby={reasonError ? `${reasonId}-error` : undefined}
            />
            <FieldHint id={`${reasonId}-error`} error={reasonError} />
          </div>
          {error && !reasonError ? <ErrorBanner message={describeInsightError(error)} /> : null}
          <div className="flex flex-wrap justify-end gap-2">
            <button ref={cancelButton} type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
              Batal
            </button>
            <button type="submit" className={buttonClass.primary} disabled={busy || reason.trim().length === 0}>
              {busy ? 'Menyimpan…' : 'Abaikan 90 hari'}
            </button>
          </div>
        </form>
      )}
    </QuoteDialog>
  );
}
