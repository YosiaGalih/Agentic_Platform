'use client';

import { useState } from 'react';

import { describePublicationError, publicationFieldError, REASON_MAX } from '@/lib/publicationFormat';
import type { PublicationDetail } from '@/lib/types';

import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass } from '../ui';
import { usePublicationCommand } from './usePublicationCommand';

/** Taking a request back before it is online. */
export function WithdrawForm({ publication, onWithdrawn }: { publication: PublicationDetail; onWithdrawn: (result: PublicationDetail, message: string) => void }) {
  const { busy, error, send } = usePublicationCommand(publication.id, onWithdrawn);
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState('');
  const reasonError = publicationFieldError(error, 'reason');

  if (!open) {
    return (
      <button type="button" className={buttonClass.ghost} onClick={() => setOpen(true)}>
        Batalkan permintaan ini…
      </button>
    );
  }
  return (
    <div className="space-y-3 rounded-xl border border-white/10 bg-slate-900/60 p-5" data-testid="publication-withdraw">
      <div>
        <label htmlFor="publication-withdraw-reason" className={labelClass}>
          Alasan membatalkan (boleh kosong)
        </label>
        <input
          id="publication-withdraw-reason"
          className={inputClass}
          value={reason}
          maxLength={REASON_MAX}
          onChange={(event) => setReason(event.target.value)}
          aria-invalid={reasonError ? true : undefined}
          aria-describedby={reasonError ? 'publication-withdraw-error' : undefined}
        />
        <FieldHint id="publication-withdraw-error" error={reasonError} />
      </div>
      {error && !reasonError ? <ErrorBanner message={describePublicationError(error)} /> : null}
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          className={buttonClass.danger}
          onClick={() => void send('withdraw', { reason: reason.trim() || null }, 'Permintaan dibatalkan.')}
          disabled={busy}
        >
          {busy ? 'Membatalkan…' : 'Batalkan permintaan'}
        </button>
        <button type="button" className={buttonClass.secondary} onClick={() => setOpen(false)} disabled={busy}>
          Tidak jadi
        </button>
      </div>
    </div>
  );
}
