'use client';

import { useId, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';

import { api, fieldErrorsByName } from '@/lib/api';
import { fieldErrorText } from '@/lib/fieldErrors';
import { useFocusTrap } from '@/lib/focus';
import { describeRevisionError } from '@/lib/clientFormat';
import type { DecisionResult, ReviewDecisionKind, StudioClientLink, Version } from '@/lib/types';

import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass } from '../ui';
import { CLIENT_REQUESTED_MISSING, ClientRequestedQuestion } from './ClientRequestedQuestion';

/** What approving a version does to the project's delivery links, in the dialog's words. */
function supersedeText(count: number | undefined): string {
  if (count === undefined) {
    return 'Link delivery aktif ke versi lain akan dicabut.';
  }
  if (count === 0) {
    return 'Tidak ada link delivery aktif ke versi lain yang akan dicabut.';
  }
  return `${count} link delivery aktif ke versi lain akan dicabut dan tidak dapat dipakai lagi.`;
}

/**
 * Confirms a review decision on the latest version of a project in review. Approving names how many active
 * delivery links to other versions the approval revokes (`active_links_to_supersede`, DESIGN §5.4) and needs
 * an MFA step-up of at most 15 minutes: when the API answers `STEP_UP_REQUIRED`, the API client sends the
 * user to sign in again and back to this page. The API checks permission, status and version again.
 *
 * Asking for changes on a project linked to a client video also asks whether the client requested them (no
 * default); so does a project the API says is linked since the page read the link (a `client_requested` field
 * error). Only then is the answer sent.
 *
 * It is modal: focus starts in the note, stays inside the dialog and goes back to the button that opened it
 * when it is cancelled.
 */
export function DecisionDialog({
  kind,
  projectId,
  version,
  revisionRound,
  linksToSupersede,
  clientLink,
  onCancel,
  onDecided,
}: {
  kind: ReviewDecisionKind;
  projectId: string;
  version: Version;
  revisionRound: number;
  /** Undefined when unknown (the version's details need `assets.read`). */
  linksToSupersede: number | undefined;
  /** The project's link to a client video; null or undefined while unknown. */
  clientLink?: StudioClientLink | null;
  onCancel: () => void;
  onDecided: (result: DecisionResult) => void;
}) {
  const [note, setNote] = useState('');
  const [clientRequested, setClientRequested] = useState<boolean | null>(null);
  const [missingAnswer, setMissingAnswer] = useState(false);
  const [askedByServer, setAskedByServer] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const titleId = useId();
  const noteId = useId();
  const noteField = useRef<HTMLTextAreaElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const approve = kind === 'APPROVE';
  const ask = !approve && (clientLink?.linked === true || askedByServer);
  useFocusTrap(panel, noteField);

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === 'Escape' && !busy) {
      event.stopPropagation();
      onCancel();
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (ask && clientRequested === null) {
      setMissingAnswer(true);
      return;
    }
    setMissingAnswer(false);
    setBusy(true);
    setError(undefined);
    try {
      const result = await api.post<DecisionResult>(
        `/api/v1/creative-projects/${projectId}/versions/${version.id}/decisions`,
        ask ? { decision: kind, note: note.trim() || null, client_requested: clientRequested } : { decision: kind, note: note.trim() || null },
      );
      onDecided(result);
    } catch (caught) {
      if (!approve && fieldErrorsByName(caught).client_requested) {
        setAskedByServer(true);
      }
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  const fieldErrors = fieldErrorsByName(error);
  const noteError = fieldErrorText(fieldErrors.note);
  const answerError = missingAnswer || fieldErrors.client_requested ? CLIENT_REQUESTED_MISSING : undefined;
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4" onKeyDown={onKeyDown}>
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className="w-full max-w-lg space-y-4 rounded-xl border border-white/10 bg-slate-900 p-6 shadow-2xl"
        data-testid="decision-dialog"
      >
        <h2 id={titleId} className="text-lg font-semibold text-white">
          {approve ? `Setujui versi v${version.version_number}?` : `Minta perubahan pada v${version.version_number}?`}
        </h2>
        {approve ? (
          <div className="space-y-2 text-sm text-slate-300">
            <p>
              Versi ini menjadi hasil akhir proyek. Brief, aset, storyboard dan render terkunci sampai proyek dibuka
              kembali.
            </p>
            <p className="font-medium text-amber-200" data-testid="supersede-notice">
              {supersedeText(linksToSupersede)}
            </p>
            <p className="text-xs text-slate-400">
              Persetujuan memerlukan verifikasi MFA terbaru (paling lama 15 menit). Bila MFA Anda sudah lebih lama,
              Anda akan diminta masuk ulang lalu kembali ke halaman ini; setujui lagi setelahnya.
            </p>
          </div>
        ) : (
          <p className="text-sm text-slate-300">
            Proyek kembali ke penyuntingan untuk ronde revisi ke-{revisionRound + 1}. Jelaskan perubahan yang
            diminta di catatan ini atau di komentar bercap waktu.
          </p>
        )}
        <form onSubmit={(event) => void submit(event)} className="space-y-4" noValidate>
          <div>
            <label htmlFor={noteId} className={labelClass}>
              Catatan (opsional)
            </label>
            <textarea
              id={noteId}
              ref={noteField}
              className={inputClass}
              rows={3}
              maxLength={1000}
              value={note}
              onChange={(event) => setNote(event.target.value)}
              aria-invalid={noteError ? true : undefined}
              aria-describedby={noteError ? `${noteId}-error` : undefined}
            />
            <FieldHint id={`${noteId}-error`} error={noteError} />
          </div>
          {ask ? (
            <ClientRequestedQuestion
              value={clientRequested}
              onChange={(value) => {
                setClientRequested(value);
                setMissingAnswer(false);
                setError(undefined);
              }}
              usage={clientLink?.revisions ?? null}
              error={answerError}
            />
          ) : null}
          {error && !noteError && !answerError ? (
            <ErrorBanner message={describeRevisionError(error, clientLink?.revisions ?? null)} />
          ) : null}
          <div className="flex flex-wrap justify-end gap-2">
            <button type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
              Batal
            </button>
            <button type="submit" className={approve ? buttonClass.primary : buttonClass.danger} disabled={busy}>
              {busy ? 'Mengirim…' : approve ? `Setujui v${version.version_number}` : 'Kirim permintaan perubahan'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
