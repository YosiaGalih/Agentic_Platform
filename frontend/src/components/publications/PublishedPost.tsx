'use client';

import { useEffect, useRef, useState } from 'react';

import { formatDateTime } from '@/lib/format';
import { describePublicationError, publicationFieldError, REASON_MAX, socialPlatformLabel } from '@/lib/publicationFormat';
import { visibleText } from '@/lib/safeText';
import type { PublicationDetail } from '@/lib/types';

import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass } from '../ui';
import { RecordAddress } from './RecordAddress';
import { usePublicationCommand } from './usePublicationCommand';

/** Where it is online. The API took only https addresses of the platform; anything else is shown and not linked. */
export function PostAddress({ publication }: { publication: PublicationDetail }) {
  const address = publication.post_url ?? '';
  return (
    <div className="space-y-1 text-sm">
      <p className="text-slate-300">
        Tayang di {socialPlatformLabel(publication.platform)}
        {publication.published_at ? `, dicatat ${formatDateTime(publication.published_at)}` : ''}
      </p>
      {address.startsWith('https://') ? (
        <a
          href={address}
          target="_blank"
          rel="noopener noreferrer"
          className="break-all text-violet-200 underline underline-offset-2 hover:text-white"
          data-testid="post-address"
        >
          {visibleText(address)}
        </a>
      ) : (
        <p className="break-all text-slate-200" data-testid="post-address">
          {visibleText(address)}
        </p>
      )}
    </div>
  );
}

/** An address that was pasted by mistake does not have to stay. */
export function CorrectAddress({ publication, onRecorded }: { publication: PublicationDetail; onRecorded: (result: PublicationDetail, message: string) => void }) {
  const [open, setOpen] = useState(false);
  const opener = useRef<HTMLButtonElement>(null);
  const cancelled = useRef(false);
  useEffect(() => {
    if (cancelled.current) {
      cancelled.current = false;
      opener.current?.focus();
    }
  }, [open]);
  if (!open) {
    return (
      <button ref={opener} type="button" className={buttonClass.secondary} onClick={() => setOpen(true)}>
        Alamatnya salah…
      </button>
    );
  }
  return (
    <RecordAddress
      publication={publication}
      onCancel={() => {
        cancelled.current = true;
        setOpen(false);
      }}
      onRecorded={(result, message) => {
        setOpen(false);
        onRecorded(result, message);
      }}
    />
  );
}

export function RemovedForm({ publication, onRecorded }: { publication: PublicationDetail; onRecorded: (result: PublicationDetail, message: string) => void }) {
  const { busy, error, send } = usePublicationCommand(publication.id, onRecorded);
  const [note, setNote] = useState('');
  const noteError = publicationFieldError(error, 'note');
  return (
    <div className="space-y-3 border-t border-white/10 pt-4">
      <div>
        <label htmlFor="publication-removed-note" className={labelClass}>
          Kenapa diturunkan (boleh kosong)
        </label>
        <input
          id="publication-removed-note"
          className={inputClass}
          value={note}
          maxLength={REASON_MAX}
          onChange={(event) => setNote(event.target.value)}
          aria-invalid={noteError ? true : undefined}
          aria-describedby={noteError ? 'publication-removed-error' : undefined}
        />
        <FieldHint id="publication-removed-error" error={noteError} />
        <p className="mt-1 text-xs text-slate-500">Hapus dulu unggahannya di platformnya. Aplikasi ini hanya mencatat.</p>
      </div>
      {error && !noteError ? <ErrorBanner message={describePublicationError(error)} /> : null}
      <button
        type="button"
        className={buttonClass.danger}
        onClick={() => void send('record', { outcome: 'REMOVED', note: note.trim() || null }, 'Dicatat: sudah diturunkan.')}
        disabled={busy}
      >
        {busy ? 'Menyimpan…' : 'Sudah saya turunkan'}
      </button>
    </div>
  );
}
