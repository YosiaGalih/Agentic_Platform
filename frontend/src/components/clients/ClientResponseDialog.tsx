'use client';

import { useId, useRef, useState } from 'react';

import { api, fieldErrorsByName } from '@/lib/api';
import { CHANNEL_LABELS, clientFieldErrorText, describeClientError, jakartaToday, quoteNumberText } from '@/lib/clientFormat';
import { visibleText } from '@/lib/safeText';
import type { Quote, QuoteChannel } from '@/lib/types';

import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass } from '../ui';
import { CHANNELS } from './MarkSentDialog';
import { QuoteDialog } from './QuoteDialog';

/** The API's limit for the note of a client answer. */
const NOTE_MAX = 1000;

/**
 * Records the client's answer to the version that was sent. An acceptance opens the client project with one video
 * per video the quote sells (DESIGN section 5.4), so it carries an idempotency key that stays the same while the
 * dialog is open: a retried click cannot open a second project. An uploaded acceptance proof comes with the
 * payment flow (Phase 4 M3); until then the proof is optional and left empty.
 */
export function ClientResponseDialog({ quote, onCancel, onDone }: { quote: Quote; onCancel: () => void; onDone: (result: Quote, message: string) => void }) {
  const [answer, setAnswer] = useState<'accept' | 'decline'>('accept');
  const [channel, setChannel] = useState<QuoteChannel>('WHATSAPP');
  const [answeredOn, setAnsweredOn] = useState(() => jakartaToday());
  const [note, setNote] = useState('');
  const [idempotencyKey] = useState(() => crypto.randomUUID());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const name = useId();
  const channelId = useId();
  const dateId = useId();
  const noteId = useId();
  const cancelButton = useRef<HTMLButtonElement>(null);
  const versionNo = quote.current_version.version_no;

  async function submit() {
    setBusy(true);
    setError(undefined);
    const common = { version_no: versionNo, channel, note: note.trim() === '' ? null : note, proof_file_id: null };
    try {
      if (answer === 'accept') {
        const result = await api.post<Quote>(`/api/v1/client-quotes/${quote.id}/accept`, { ...common, accepted_on: answeredOn }, { idempotencyKey });
        onDone(result, 'Penawaran diterima klien. Proyek klien sudah dibuat.');
      } else {
        const result = await api.post<Quote>(`/api/v1/client-quotes/${quote.id}/decline`, { ...common, declined_on: answeredOn });
        onDone(result, 'Penolakan klien dicatat.');
      }
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  const fields = fieldErrorsByName(error);
  const dateError = clientFieldErrorText(fields.accepted_on ?? fields.declined_on);
  const noteError = clientFieldErrorText(fields.note);
  return (
    <QuoteDialog title={`Jawaban klien atas ${quoteNumberText(quote.number)}`} testId="client-response-dialog" busy={busy} onCancel={onCancel} cancelButton={cancelButton}>
      {() => (
        <>
          <p className="text-sm text-slate-300">{`Versi ${versionNo} yang dikirim ke ${visibleText(quote.client.display_name)}.`}</p>
          <fieldset className="space-y-2">
            <legend className={labelClass}>Jawaban</legend>
            <label className="flex items-center gap-2 text-sm text-slate-100">
              <input type="radio" name={name} checked={answer === 'accept'} onChange={() => setAnswer('accept')} />
              Klien menerima
            </label>
            <label className="flex items-center gap-2 text-sm text-slate-100">
              <input type="radio" name={name} checked={answer === 'decline'} onChange={() => setAnswer('decline')} />
              Klien menolak
            </label>
          </fieldset>
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label htmlFor={channelId} className={labelClass}>
                Saluran
              </label>
              <select id={channelId} className={inputClass} value={channel} onChange={(event) => setChannel(event.target.value as QuoteChannel)}>
                {CHANNELS.map((value) => (
                  <option key={value} value={value}>
                    {CHANNEL_LABELS[value]}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor={dateId} className={labelClass}>
                Tanggal jawaban
              </label>
              <input
                id={dateId}
                type="date"
                className={inputClass}
                value={answeredOn}
                max={jakartaToday()}
                onChange={(event) => setAnsweredOn(event.target.value)}
                aria-invalid={dateError ? true : undefined}
                aria-describedby={dateError ? `${dateId}-error` : undefined}
              />
              <FieldHint id={`${dateId}-error`} error={dateError} />
            </div>
          </div>
          <div>
            <label htmlFor={noteId} className={labelClass}>
              Catatan
            </label>
            <textarea
              id={noteId}
              className={inputClass}
              rows={3}
              maxLength={NOTE_MAX}
              value={note}
              onChange={(event) => setNote(event.target.value)}
              aria-invalid={noteError ? true : undefined}
              aria-describedby={noteError ? `${noteId}-error` : undefined}
            />
            <FieldHint id={`${noteId}-error`} error={noteError} />
          </div>
          {answer === 'accept' ? (
            <p className="text-xs text-slate-400">Menyimpan penerimaan membuat proyek klien beserta videonya. Tindakan ini tidak dapat dibatalkan dari sini.</p>
          ) : null}
          {error && !dateError && !noteError ? <ErrorBanner message={describeClientError(error)} /> : null}
          <div className="flex justify-end gap-2">
            <button ref={cancelButton} type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
              Batal
            </button>
            <button type="button" className={buttonClass.primary} onClick={() => void submit()} disabled={busy}>
              {busy ? 'Menyimpan…' : 'Simpan jawaban'}
            </button>
          </div>
        </>
      )}
    </QuoteDialog>
  );
}
