'use client';

import { useRef, useState, type FormEvent } from 'react';

import { api } from '@/lib/api';
import { useFocusFirstInvalid } from '@/lib/hooks';
import {
  ACCOUNT_MAX,
  blocksOf,
  blockText,
  describePublicationError,
  HASHTAGS_MAX,
  POST_TEXT_MAX,
  postLength,
  publicationFieldError,
  SOCIAL_PLATFORM_LABELS,
  splitHashtags,
  VISIBILITY_LABELS,
} from '@/lib/publicationFormat';
import { SOCIAL_PLATFORMS, VISIBILITIES, type PublicationCheck, type PublicationDetail, type SocialPlatform, type Visibility } from '@/lib/types';

import { NeedsAi } from '../NeedsAi';
import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass } from '../ui';
import { CaptionDraft } from './CaptionDraft';

/** The same account whatever its capitals, with or without its "@": as the API compares them. */
const accountKey = (name: string) => name.trim().replace(/^@+/, '').toLowerCase();

/**
 * Asks for the approval of one post: this file, this text, this account. Nothing of it can be changed afterwards; another
 * text is another request. One Idempotency-Key per request as it stands, so a retry finds the request already made.
 */
export function PublishForm({
  assetId,
  fileId,
  check,
  mayDraft,
  onCancel,
  onRequested,
}: {
  assetId: string;
  fileId: string;
  check: PublicationCheck;
  mayDraft: boolean;
  onCancel: () => void;
  onRequested: (publication: PublicationDetail) => void;
}) {
  const [platform, setPlatform] = useState<SocialPlatform>('tiktok');
  const [account, setAccount] = useState('');
  const [caption, setCaption] = useState('');
  const [tags, setTags] = useState('');
  const [visibility, setVisibility] = useState<Visibility>('PUBLIC');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const request = useRef<{ body: string; key: string } | null>(null);
  const formRef = useRef<HTMLFormElement>(null);
  useFocusFirstInvalid(formRef, error);

  const hashtags = splitHashtags(tags);
  const length = postLength(caption, hashtags);
  const tooLong = length > POST_TEXT_MAX;
  const name = accountKey(account);
  const again = name !== '' && check.published.some((post) => post.platform === platform && accountKey(post.account_name) === name);
  const errors = {
    account: publicationFieldError(error, 'account_name'),
    caption: publicationFieldError(error, 'caption'),
    hashtags: publicationFieldError(error, 'hashtags'),
  };
  const atField = Object.values(errors).some(Boolean);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = { asset_id: assetId, asset_version_id: fileId, platform, account_name: account, caption, hashtags, visibility };
    const body = JSON.stringify(fields);
    if (request.current?.body !== body) {
      request.current = { body, key: crypto.randomUUID() };
    }
    setBusy(true);
    setError(undefined);
    try {
      onRequested(await api.post<PublicationDetail>('/api/v1/publications', fields, { idempotencyKey: request.current.key }));
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <form ref={formRef} className="space-y-4" onSubmit={(event) => void submit(event)} noValidate data-testid="publish-form">
      <div className="grid gap-4 sm:grid-cols-3">
        <div>
          <label htmlFor="publish-platform" className={labelClass}>
            Diunggah ke
          </label>
          <select id="publish-platform" className={inputClass} value={platform} onChange={(event) => setPlatform(event.target.value as SocialPlatform)}>
            {SOCIAL_PLATFORMS.map((key) => (
              <option key={key} value={key}>
                {SOCIAL_PLATFORM_LABELS[key]}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="publish-account" className={labelClass}>
            Nama akun atau halaman
          </label>
          <input
            id="publish-account"
            className={inputClass}
            value={account}
            maxLength={ACCOUNT_MAX}
            placeholder="@kopibukatutup"
            onChange={(event) => setAccount(event.target.value)}
            aria-invalid={errors.account ? true : undefined}
            aria-describedby={errors.account ? 'publish-account-error' : undefined}
          />
          <FieldHint id="publish-account-error" error={errors.account} />
        </div>
        <div>
          <label htmlFor="publish-visibility" className={labelClass}>
            Siapa yang bisa melihat
          </label>
          <select id="publish-visibility" className={inputClass} value={visibility} onChange={(event) => setVisibility(event.target.value as Visibility)}>
            {VISIBILITIES.map((key) => (
              <option key={key} value={key}>
                {VISIBILITY_LABELS[key]}
              </option>
            ))}
          </select>
        </div>
      </div>
      {again ? (
        <p role="status" className="text-sm text-amber-200">
          Video ini sudah tayang di akun itu. Boleh diunggah lagi, asal memang disengaja.
        </p>
      ) : null}
      {mayDraft && check.caption_version_id !== null ? (
        <NeedsAi>
          <CaptionDraft
            versionId={check.caption_version_id}
            platform={platform}
            replaces={caption.trim() !== '' || tags.trim() !== ''}
            onUse={(text, words) => {
              setCaption(text);
              setTags(words.map((word) => `#${word}`).join(' '));
            }}
          />
        </NeedsAi>
      ) : null}
      <div>
        <label htmlFor="publish-caption" className={labelClass}>
          Teks unggahan
        </label>
        <textarea
          id="publish-caption"
          className={`${inputClass} min-h-32`}
          value={caption}
          onChange={(event) => setCaption(event.target.value)}
          aria-invalid={errors.caption || tooLong ? true : undefined}
          aria-describedby={errors.caption ? 'publish-caption-error publish-caption-length' : 'publish-caption-length'}
        />
        <FieldHint id="publish-caption-error" error={errors.caption} />
        <p id="publish-caption-length" className={tooLong ? 'mt-1 text-xs text-rose-300' : 'mt-1 text-xs text-slate-500'}>
          {length.toLocaleString('id-ID')} dari {POST_TEXT_MAX.toLocaleString('id-ID')} huruf, termasuk tagar.
        </p>
      </div>
      <div>
        <label htmlFor="publish-hashtags" className={labelClass}>
          Tagar (boleh kosong)
        </label>
        <input
          id="publish-hashtags"
          className={inputClass}
          value={tags}
          placeholder="#kopi #kopisusu"
          onChange={(event) => setTags(event.target.value)}
          aria-invalid={errors.hashtags ? true : undefined}
          aria-describedby={errors.hashtags ? 'publish-hashtags-error' : 'publish-hashtags-help'}
        />
        <FieldHint id="publish-hashtags-error" error={errors.hashtags} />
        <p id="publish-hashtags-help" className="mt-1 text-xs text-slate-500">
          Pisahkan dengan spasi; paling banyak {HASHTAGS_MAX}.
        </p>
      </div>
      <p className="text-xs text-slate-400">
        Setelah dikirim, isinya tidak bisa diubah lagi. Kalau ada yang salah, batalkan permintaannya lalu buat yang baru.
      </p>
      {error && !atField ? <ErrorBanner message={[describePublicationError(error), ...blocksOf(error).map(blockText)].join(' ')} /> : null}
      <div className="flex flex-wrap justify-end gap-2">
        <button type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
          Batal
        </button>
        <button
          type="submit"
          className={buttonClass.primary}
          disabled={busy || tooLong || account.trim() === '' || caption.trim() === ''}
        >
          {busy ? 'Mengirim…' : 'Minta persetujuan'}
        </button>
      </div>
    </form>
  );
}
