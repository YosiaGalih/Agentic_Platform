'use client';

import { useId, useState } from 'react';

import { api, ApiError, describeApiError, fieldErrorsByName } from '@/lib/api';
import { DRAFT_REASONS, draftReasonLabel, draftVerdictLabel, draftVerdictTone } from '@/lib/agentFormat';
import { fieldErrorText } from '@/lib/fieldErrors';
import { formatDateTime } from '@/lib/format';
import { visibleText } from '@/lib/safeText';
import type { DraftRating, DraftReason } from '@/lib/types';

import { buttonClass, Chip, ErrorBanner, FieldHint, inputClass, labelClass } from '../ui';

/** The API's limit for a note. */
const NOTE_MAX = 300;

function describeRatingError(error: unknown): string {
  // The shared text for this code is about tasks.
  return error instanceof ApiError && error.code === 'VERSION_CONFLICT'
    ? 'Draf ini baru saja dinilai orang lain. Muat ulang halaman untuk melihat penilaiannya.'
    : describeApiError(error);
}

/**
 * "Dipakai" / "Tidak dipakai" for one draft an agent wrote (docs/phase-6/DESIGN.md section 5.2). A draft nobody rated
 * says so instead of counting as either. The API decides who may rate and refuses a rating given on an older one.
 */
export function DraftFeedback({
  runId,
  stepId,
  feedback,
  canRate,
}: {
  runId: string;
  stepId: string;
  feedback: DraftRating | null;
  canRate: boolean;
}) {
  const [saved, setSaved] = useState<DraftRating | null>(null);
  const [step, setStep] = useState<'closed' | 'choose' | 'reason'>('closed');
  const [reason, setReason] = useState<DraftReason | ''>('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const id = useId();
  // The newest of: what the page loaded, or what the last click stored.
  const current = saved && (!feedback || saved.version >= feedback.version) ? saved : feedback;

  if (!current && !canRate) {
    return null;
  }

  async function rate(body: { verdict: 'USED' } | { verdict: 'NOT_USED'; reason: DraftReason; note?: string }) {
    setBusy(true);
    setError(undefined);
    try {
      const path = `/api/v1/agent-runs/${runId}/steps/${stepId}/feedback`;
      setSaved(await api.put<DraftRating>(path, { ...body, expected_version: current?.version ?? 0 }));
      setStep('closed');
      setReason('');
      setNote('');
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  if (current && step === 'closed') {
    const by = visibleText(current.decided_by.display_name);
    return (
      <div className="flex flex-wrap items-center gap-2 text-xs text-slate-400">
        <Chip tone={draftVerdictTone(current.verdict)}>
          <span data-testid="draft-verdict">{draftVerdictLabel(current.verdict)}</span>
        </Chip>
        {current.reason ? <span>{`Alasan: ${draftReasonLabel(current.reason)}`}</span> : null}
        {current.note ? <span>{`Catatan: ${visibleText(current.note)}`}</span> : null}
        <span>
          {current.source === 'ACTION' ? `tercatat dari tindakan ${by}` : `dinilai ${by}`}, {formatDateTime(current.decided_at)}
        </span>
        {canRate ? (
          <button type="button" className={buttonClass.ghost} onClick={() => setStep('choose')}>
            Ubah penilaian
          </button>
        ) : null}
      </div>
    );
  }

  const noteError = fieldErrorText(fieldErrorsByName(error).note);
  return (
    <div className="space-y-2 text-xs text-slate-400">
      <div className="flex flex-wrap items-center gap-2">
        {current ? null : <span>Belum dinilai</span>}
        <button type="button" className={buttonClass.secondary} disabled={busy} onClick={() => void rate({ verdict: 'USED' })}>
          Dipakai
        </button>
        <button type="button" className={buttonClass.secondary} disabled={busy} aria-expanded={step === 'reason'} onClick={() => setStep('reason')}>
          Tidak dipakai
        </button>
        {current || step === 'reason' ? (
          <button type="button" className={buttonClass.ghost} disabled={busy} onClick={() => setStep('closed')}>
            Batal
          </button>
        ) : null}
      </div>
      {step === 'reason' ? (
        <form
          className="flex flex-wrap items-end gap-2"
          noValidate
          onSubmit={(event) => {
            event.preventDefault();
            if (reason) {
              void rate({ verdict: 'NOT_USED', reason, ...(note.trim() ? { note: note.trim() } : {}) });
            }
          }}
        >
          <div>
            <label htmlFor={`${id}-reason`} className={labelClass}>
              Alasan
            </label>
            <select id={`${id}-reason`} className={inputClass} value={reason} onChange={(event) => setReason(event.target.value as DraftReason | '')}>
              <option value="">Pilih alasan</option>
              {DRAFT_REASONS.map((option) => (
                <option key={option} value={option}>
                  {draftReasonLabel(option)}
                </option>
              ))}
            </select>
          </div>
          <div className="min-w-56 flex-1">
            <label htmlFor={`${id}-note`} className={labelClass}>
              Catatan (opsional)
            </label>
            <input
              id={`${id}-note`}
              className={inputClass}
              value={note}
              maxLength={NOTE_MAX}
              onChange={(event) => setNote(event.target.value)}
              aria-invalid={noteError ? true : undefined}
              aria-describedby={noteError ? `${id}-note-error` : undefined}
            />
            <FieldHint id={`${id}-note-error`} error={noteError} />
          </div>
          <button type="submit" className={buttonClass.primary} disabled={busy || !reason}>
            {busy ? 'Menyimpan…' : 'Simpan penilaian'}
          </button>
        </form>
      ) : null}
      {error && !noteError ? <ErrorBanner message={describeRatingError(error)} /> : null}
    </div>
  );
}
