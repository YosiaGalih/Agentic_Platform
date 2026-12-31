'use client';

import { useState, type FormEvent, type ReactNode } from 'react';

import { api } from '@/lib/api';
import { label } from '@/lib/assetFormat';
import { openSignedUrl } from '@/lib/media';
import {
  blocksOf,
  blockText,
  describePublicationError,
  POST_URL_MAX,
  publicationFieldError,
  socialPlatformLabel,
  UPLOAD_PAGES,
  VISIBILITY_LABELS,
} from '@/lib/publicationFormat';
import { visibleText } from '@/lib/safeText';
import { own } from '@/lib/studioFormat';
import type { PublicationDetail, SignedUrl } from '@/lib/types';

import { CopyText } from '../CopyText';
import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass, Panel } from '../ui';
import { usePublicationCommand } from './usePublicationCommand';

function Step({ number, title, children }: { number: number; title: string; children?: ReactNode }) {
  return (
    <li className="flex gap-3">
      <span aria-hidden className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-violet-600 text-sm font-semibold text-white">
        {number}
      </span>
      <div className="min-w-0 flex-1 space-y-2">
        <h3 className="pt-0.5 text-sm font-semibold text-white">{title}</h3>
        {children}
      </div>
    </li>
  );
}

function DownloadFile({ publicationId }: { publicationId: string }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [refused, setRefused] = useState(false);

  async function download() {
    setBusy(true);
    setError(undefined);
    setRefused(false);
    try {
      const signed = await api.post<SignedUrl>(`/api/v1/publications/${publicationId}/file-url`, { purpose: 'DOWNLOAD' });
      setRefused(!openSignedUrl(signed.url));
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <button type="button" className={buttonClass.primary} onClick={() => void download()} disabled={busy}>
        {busy ? 'Menyiapkan unduhan…' : 'Unduh video'}
      </button>
      {refused ? <ErrorBanner message="Tautan unduhan tidak valid. Muat ulang halaman lalu coba lagi." /> : null}
      {error ? <ErrorBanner message={[describePublicationError(error), ...blocksOf(error).map(blockText)].join(' ')} /> : null}
    </>
  );
}

function RecordAddress({
  publication,
  onRecorded,
}: {
  publication: PublicationDetail;
  onRecorded: (result: PublicationDetail, message: string) => void;
}) {
  const { busy, error, send } = usePublicationCommand(publication.id, onRecorded);
  const [address, setAddress] = useState('');
  const addressError = publicationFieldError(error, 'post_url');

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void send('record', { outcome: 'PUBLISHED', post_url: address.trim() }, 'Alamatnya tercatat. Selesai.');
  }

  return (
    <form className="space-y-2" onSubmit={submit} noValidate>
      <label htmlFor="publication-address" className={labelClass}>
        Alamat unggahan
      </label>
      <input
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
      <button type="submit" className={buttonClass.primary} disabled={busy || address.trim() === ''}>
        {busy ? 'Menyimpan…' : 'Simpan alamat'}
      </button>
    </form>
  );
}

/**
 * How a person puts an approved video online by hand, in five steps (docs/phase-7/DESIGN.md section 5.8). While something
 * stands in the way only the record is left, for the post that is already online.
 */
export function UploadSteps({
  publication,
  onRecorded,
}: {
  publication: PublicationDetail;
  onRecorded: (result: PublicationDetail, message: string) => void;
}) {
  const platform = socialPlatformLabel(publication.platform);
  const page = own(UPLOAD_PAGES, publication.platform);
  if (publication.blocks.length > 0) {
    return (
      <Panel title="Kalau sudah terlanjur diunggah" titleId="publication-steps-heading" data-testid="upload-steps">
        <RecordAddress publication={publication} onRecorded={onRecorded} />
      </Panel>
    );
  }
  return (
    <Panel title={`Unggah ke ${platform}, lima langkah`} titleId="publication-steps-heading" data-testid="upload-steps">
      <ol className="space-y-6">
        <Step number={1} title="Unduh videonya">
          <DownloadFile publicationId={publication.id} />
        </Step>
        <Step number={2} title="Salin teksnya">
          <CopyText text={publication.post_text} label="Salin teks" done="Teks tersalin." />
        </Step>
        <Step number={3} title={`Buka ${platform} dan unggah videonya`}>
          <p className="break-words text-sm text-slate-300">
            Masuk sebagai <strong className="text-white">{visibleText(publication.account_name)}</strong>, pilih video yang baru diunduh, lalu tempel
            teksnya. Atur siapa yang bisa melihat: {label(VISIBILITY_LABELS, publication.visibility)}.
          </p>
          {page ? (
            <a href={page} target="_blank" rel="noopener noreferrer" className={buttonClass.secondary}>
              Buka halaman unggah {platform}
            </a>
          ) : null}
        </Step>
        <Step number={4} title={publication.ai_label ? 'Nyalakan label “konten AI”' : 'Label AI tidak perlu'}>
          <p className="text-sm text-slate-300">
            {publication.ai_label
              ? 'Video ini dibuat dengan AI. Cari pilihannya di pengaturan unggahan sebelum menekan tombol posting.'
              : 'Video ini tercatat bukan buatan AI.'}
          </p>
        </Step>
        <Step number={5} title="Posting, lalu tempel alamatnya di sini">
          <RecordAddress publication={publication} onRecorded={onRecorded} />
        </Step>
      </ol>
    </Panel>
  );
}
