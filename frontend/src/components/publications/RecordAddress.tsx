'use client';

import { useEffect, useRef, useState, type FormEvent } from 'react';

import { describePublicationError, POST_URL_MAX, publicationFieldError } from '@/lib/publicationFormat';
import type { PublicationDetail } from '@/lib/types';

import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass } from '../ui';
import { usePublicationCommand } from './usePublicationCommand';

/** Where the post is: the first time, or again (with a way back) because the one that was recorded is wrong. */
export function RecordAddress({
  publication,
  onCancel,
  onRecorded,
}: {
  publication: PublicationDetail;
  /** Given when this corrects an address. */
  onCancel?: () => void;
  onRecorded: (result: PublicationDetail, message: string) => void;
}) {
  const { busy, error, send } = usePublicationCommand(publication.id, onRecorded);
  const [address, setAddress] = useState('');
  const corrects = onCancel !== undefined;
  const field = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (corrects) {
      field.current?.focus(); // the button that opened it is gone
    }
  }, [corrects]);
  const addressError = publicationFieldError(error, 'post_url');

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void send(
      'record',
      { outcome: corrects ? 'CORRECTED' : 'PUBLISHED', post_url: address.trim() },
      corrects ? 'Alamatnya sudah diperbaiki.' : 'Alamatnya tercatat. Selesai.',
    );
  }

  return (
    <form className="space-y-2" onSubmit={submit} noValidate>
      <label htmlFor="publication-address" className={labelClass}>
        {corrects ? 'Alamat yang benar' : 'Alamat unggahan'}
      </label>
      <input
        ref={field}
        id="publication-address"
        type="url"
        inputMode="url"
        className={inputClass}
        value={address}
        maxLength={POST_URL_MAX}
        placeholder="https://"
        onChange={(event) => setAddress(event.target.value)}
        aria-invalid={addressError ? true : undefined}
        aria-describedby={addressError ? 'publication-address-error' : undefined}
      />
      <FieldHint id="publication-address-error" error={addressError} />
      {error && !addressError ? <ErrorBanner message={describePublicationError(error)} /> : null}
      <div className="flex flex-wrap gap-2">
        <button type="submit" className={buttonClass.primary} disabled={busy || address.trim() === ''}>
          {busy ? 'Menyimpan…' : 'Simpan alamat'}
        </button>
        {onCancel ? (
          <button type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
            Batal
          </button>
        ) : null}
      </div>
    </form>
  );
}
