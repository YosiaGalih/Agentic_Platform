'use client';

import { useId } from 'react';

import { revisionsText } from '@/lib/clientFormat';
import type { RevisionUsage } from '@/lib/types';

import { FieldHint, labelClass } from '../ui';

/** The words shown when a linked project's change request or reopening has no answer to the question. */
export const CLIENT_REQUESTED_MISSING = 'Pilih apakah perubahan ini diminta klien.';

/**
 * "Permintaan klien?" for a studio project linked to a client video (Phase 4 DESIGN §8): a client round counts
 * against the video's revision allowance, an internal one does not. It has no default, so nobody counts a round
 * by not reading the question; the API refuses a linked project's request without the answer and counts again.
 */
export function ClientRequestedQuestion({
  value,
  onChange,
  usage,
  error,
}: {
  value: boolean | null;
  onChange: (value: boolean) => void;
  /** Null when the reader may not see the client's numbers. */
  usage: RevisionUsage | null;
  error: string | undefined;
}) {
  const name = useId();
  const hintId = useId();
  return (
    <fieldset
      className="space-y-2 rounded-lg border border-white/10 p-3"
      aria-describedby={error ? hintId : undefined}
      aria-invalid={error ? true : undefined}
    >
      <legend className={labelClass}>Permintaan klien?</legend>
      {usage ? <p className="text-xs text-slate-400">{`${revisionsText(usage)}.`}</p> : null}
      <label className="flex items-start gap-2 text-sm text-slate-200">
        <input type="radio" name={name} className="mt-1" checked={value === true} onChange={() => onChange(true)} />
        <span>Ya, diminta klien (dihitung dari jatah revisi video ini)</span>
      </label>
      <label className="flex items-start gap-2 text-sm text-slate-200">
        <input type="radio" name={name} className="mt-1" checked={value === false} onChange={() => onChange(false)} />
        <span>Tidak, revisi internal (tidak mengurangi jatah klien)</span>
      </label>
      <FieldHint id={hintId} error={error} />
    </fieldset>
  );
}
