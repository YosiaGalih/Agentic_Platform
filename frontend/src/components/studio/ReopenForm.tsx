'use client';

import { useEffect, useId, useRef, useState, type FormEvent } from 'react';

import { api, fieldErrorsByName } from '@/lib/api';
import { fieldErrorText } from '@/lib/fieldErrors';
import { describeStudioError } from '@/lib/studioFormat';
import type { CreativeProject, ReopenResult } from '@/lib/types';

import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass } from '../ui';

/** The API's limit for a reopening reason (one line). */
const REASON_MAX_LENGTH = 500;

/**
 * Reopens an approved or delivered project for the next revision round (`creative.approve` and a one-line
 * reason, DESIGN §5.4). The project still names the version approved before, so delivery links to it keep
 * working until another version is approved. The API checks permission and status again.
 */
export function ReopenForm({
  project,
  onReopened,
}: {
  project: CreativeProject;
  onReopened: (result: ReopenResult) => void;
}) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState('');
  const [missing, setMissing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const reasonId = useId();
  const field = useRef<HTMLInputElement>(null);
  const opener = useRef<HTMLButtonElement>(null);
  const returnFocus = useRef(false);

  // Focus follows the form: into the reason when it opens, back to the button when it is cancelled.
  useEffect(() => {
    if (open) {
      field.current?.focus();
    } else if (returnFocus.current) {
      returnFocus.current = false;
      opener.current?.focus();
    }
  }, [open]);

  function close() {
    setOpen(false);
    setReason('');
    setMissing(false);
    setError(undefined);
  }

  function cancel() {
    returnFocus.current = true;
    close();
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = reason.trim();
    if (!trimmed) {
      setMissing(true);
      return;
    }
    setMissing(false);
    setBusy(true);
    setError(undefined);
    try {
      const result = await api.post<ReopenResult>(`/api/v1/creative-projects/${project.id}/reopen`, { reason: trimmed });
      close();
      onReopened(result);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  if (!open) {
    return (
      <button ref={opener} type="button" className={buttonClass.secondary} onClick={() => setOpen(true)}>
        Buka kembali untuk revisi…
      </button>
    );
  }

  const reasonError = missing ? 'Alasan wajib diisi.' : fieldErrorText(fieldErrorsByName(error).reason);
  return (
    <form onSubmit={(event) => void submit(event)} className="mt-3 space-y-3" noValidate data-testid="reopen-form">
      <p className="text-sm text-slate-200">
        Proyek kembali ke penyuntingan untuk ronde revisi ke-{project.revision_round + 1}. Link delivery ke versi yang
        sudah disetujui tetap berlaku sampai versi lain disetujui; cabut dari tab Delivery bila klien tidak boleh
        mengunduhnya lagi.
      </p>
      <div>
        <label htmlFor={reasonId} className={labelClass}>
          Alasan dibuka kembali
        </label>
        <input
          id={reasonId}
          ref={field}
          className={inputClass}
          maxLength={REASON_MAX_LENGTH}
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          aria-invalid={reasonError ? true : undefined}
          aria-describedby={reasonError ? `${reasonId}-error` : undefined}
        />
        <FieldHint id={`${reasonId}-error`} error={reasonError} />
      </div>
      {error && !reasonError ? <ErrorBanner message={describeStudioError(error)} /> : null}
      <div className="flex flex-wrap gap-2">
        <button type="submit" className={buttonClass.primary} disabled={busy}>
          {busy ? 'Membuka…' : 'Buka kembali'}
        </button>
        <button type="button" className={buttonClass.secondary} onClick={cancel} disabled={busy}>
          Batal
        </button>
      </div>
    </form>
  );
}
