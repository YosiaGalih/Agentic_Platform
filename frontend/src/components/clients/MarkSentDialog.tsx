'use client';

import { useId, useRef, useState } from 'react';

import { api, fieldErrorsByName } from '@/lib/api';
import { CHANNEL_LABELS, clientFieldErrorText, describeClientError, jakartaToday, quoteNumberText } from '@/lib/clientFormat';
import type { Quote, QuoteChannel } from '@/lib/types';

import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass } from '../ui';
import { QuoteDialog } from './QuoteDialog';

export const CHANNELS: readonly QuoteChannel[] = ['WHATSAPP', 'EMAIL', 'LAINNYA'];

/**
 * Records that the approved PDF went to the client, by hand: the office sends no message itself (DESIGN section
 * 5.3; customer messages need a person). The date is the Jakarta date, never in the future; the API checks both.
 */
export function MarkSentDialog({ quote, onCancel, onDone }: { quote: Quote; onCancel: () => void; onDone: (result: Quote) => void }) {
  const [channel, setChannel] = useState<QuoteChannel>('WHATSAPP');
  const [sentOn, setSentOn] = useState(() => jakartaToday());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const channelId = useId();
  const dateId = useId();
  const cancelButton = useRef<HTMLButtonElement>(null);

  async function submit() {
    setBusy(true);
    setError(undefined);
    try {
      onDone(await api.post<Quote>(`/api/v1/client-quotes/${quote.id}/mark-sent`, { expected_version: quote.version, channel, sent_on: sentOn === '' ? null : sentOn }));
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  const dateError = clientFieldErrorText(fieldErrorsByName(error).sent_on);
  return (
    <QuoteDialog title={`Tandai ${quoteNumberText(quote.number)} terkirim`} testId="mark-sent-dialog" busy={busy} onCancel={onCancel} cancelButton={cancelButton}>
      {() => (
        <>
          <p className="text-sm text-slate-300">
            Kirim PDF versi {quote.current_version.version_no} ke klien lewat saluran Anda sendiri, lalu catat di sini kapan dan lewat apa penawaran dikirim.
          </p>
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
                Tanggal kirim
              </label>
              <input
                id={dateId}
                type="date"
                className={inputClass}
                value={sentOn}
                max={jakartaToday()}
                onChange={(event) => setSentOn(event.target.value)}
                aria-invalid={dateError ? true : undefined}
                aria-describedby={dateError ? `${dateId}-error` : undefined}
              />
              <FieldHint id={`${dateId}-error`} error={dateError} />
            </div>
          </div>
          {error && !dateError ? <ErrorBanner message={describeClientError(error)} /> : null}
          <div className="flex justify-end gap-2">
            <button ref={cancelButton} type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
              Batal
            </button>
            <button type="button" className={buttonClass.primary} onClick={() => void submit()} disabled={busy}>
              {busy ? 'Menyimpan…' : 'Simpan status terkirim'}
            </button>
          </div>
        </>
      )}
    </QuoteDialog>
  );
}
