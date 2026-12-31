'use client';

import { useRef, useState, type FormEvent } from 'react';

import { api, fieldErrorsByName } from '@/lib/api';
import { useFocusFirstInvalid } from '@/lib/hooks';
import { VIDEO_PURPOSES, type StockVideo, type VideoFormat, type VideoPurpose } from '@/lib/types';
import { describeVideoError, DURATIONS, FORMAT_LABELS, FORMATS_BY_PURPOSE, PURPOSE_LABELS, videoFieldErrorText } from '@/lib/videoFormat';

import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass } from '../../ui';
import { VideoEstimate } from './VideoEstimate';

const MAX_SCRIPT = 6000;

/**
 * A script becomes a video. One Idempotency-Key per request as it stands: a retry after a lost answer finds the
 * video that was already started instead of paying for a second one; changing anything makes it a new request.
 */
export function VideoForm({ businessUnitId, onStarted }: { businessUnitId: string; onStarted: (video: StockVideo) => void }) {
  const [script, setScript] = useState('');
  const [purpose, setPurpose] = useState<VideoPurpose>('SOCIAL');
  const [format, setFormat] = useState<VideoFormat>('vertical');
  const [seconds, setSeconds] = useState<number | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const request = useRef<{ body: string; key: string } | null>(null);
  const formRef = useRef<HTMLFormElement>(null);
  useFocusFirstInvalid(formRef, error);
  const fieldErrors = fieldErrorsByName(error);

  function choosePurpose(value: VideoPurpose) {
    setPurpose(value);
    if (!FORMATS_BY_PURPOSE[value].includes(format)) {
      setFormat(FORMATS_BY_PURPOSE[value][0] as VideoFormat);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = { business_unit_id: businessUnitId, script, purpose, format, seconds };
    const body = JSON.stringify(fields);
    if (request.current?.body !== body) {
      request.current = { body, key: crypto.randomUUID() };
    }
    setSubmitting(true);
    setError(undefined);
    try {
      onStarted(await api.post<StockVideo>('/api/v1/stock/videos', fields, { idempotencyKey: request.current.key }));
    } catch (caught) {
      setError(caught);
      setSubmitting(false);
    }
  }

  return (
    <form ref={formRef} className="space-y-4" onSubmit={submit} noValidate>
      <div>
        <label htmlFor="video-script" className={labelClass}>
          Naskah
        </label>
        <textarea
          id="video-script"
          className={`${inputClass} min-h-40`}
          value={script}
          maxLength={MAX_SCRIPT}
          placeholder="Ceritakan videonya. Boleh satu kalimat, boleh naskah lengkap dengan adegannya."
          onChange={(event) => setScript(event.target.value)}
          aria-invalid={fieldErrors.script ? true : undefined}
          aria-describedby={fieldErrors.script ? 'video-script-error' : 'video-script-help'}
        />
        <FieldHint id="video-script-error" error={videoFieldErrorText(fieldErrors.script)} />
        <p id="video-script-help" className="mt-1 text-xs text-slate-500">
          Naskah dibagi menjadi adegan secara otomatis. Hasilnya animasi gambar tanpa suara, bukan rekaman kamera.{' '}
          {script.length.toLocaleString('id-ID')} dari {MAX_SCRIPT.toLocaleString('id-ID')} huruf.
        </p>
      </div>
      <div className="grid gap-4 sm:grid-cols-3">
        <div>
          <label htmlFor="video-purpose" className={labelClass}>
            Kegunaan
          </label>
          <select
            id="video-purpose"
            className={inputClass}
            value={purpose}
            onChange={(event) => choosePurpose(event.target.value as VideoPurpose)}
          >
            {VIDEO_PURPOSES.map((value) => (
              <option key={value} value={value}>
                {PURPOSE_LABELS[value]}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="video-format" className={labelClass}>
            Bentuk
          </label>
          <select
            id="video-format"
            className={inputClass}
            value={format}
            onChange={(event) => setFormat(event.target.value as VideoFormat)}
            aria-invalid={fieldErrors.format ? true : undefined}
            aria-describedby={fieldErrors.format ? 'video-format-error' : undefined}
          >
            {FORMATS_BY_PURPOSE[purpose].map((value) => (
              <option key={value} value={value}>
                {FORMAT_LABELS[value]}
              </option>
            ))}
          </select>
          <FieldHint id="video-format-error" error={videoFieldErrorText(fieldErrors.format)} />
        </div>
        <div>
          <label htmlFor="video-seconds" className={labelClass}>
            Durasi
          </label>
          <select
            id="video-seconds"
            className={inputClass}
            value={seconds ?? ''}
            onChange={(event) => setSeconds(event.target.value ? Number(event.target.value) : null)}
            aria-invalid={fieldErrors.seconds ? true : undefined}
            aria-describedby={fieldErrors.seconds ? 'video-seconds-error' : undefined}
          >
            <option value="">Otomatis dari naskah</option>
            {DURATIONS.map((value) => (
              <option key={value} value={value}>
                {value} detik
              </option>
            ))}
          </select>
          <FieldHint id="video-seconds-error" error={videoFieldErrorText(fieldErrors.seconds)} />
        </div>
      </div>
      {purpose === 'STOCK' ? (
        <p className="text-xs text-slate-400">Video untuk marketplace dibuat tanpa tulisan, angka, atau logo.</p>
      ) : null}
      {error && Object.keys(fieldErrors).length === 0 ? <ErrorBanner message={describeVideoError(error)} /> : null}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <VideoEstimate businessUnitId={businessUnitId} seconds={seconds} baseVersionId={null} />
        <button type="submit" className={buttonClass.primary} disabled={submitting || script.trim() === ''}>
          {submitting ? 'Memulai…' : 'Buat video'}
        </button>
      </div>
    </form>
  );
}
