'use client';

import { useState } from 'react';

import { api } from '@/lib/api';
import { describePostError, postFieldError } from '@/lib/marketingFormat';
import { ACCOUNT_MAX, SOCIAL_PLATFORM_LABELS } from '@/lib/publicationFormat';
import { SOCIAL_PLATFORMS, type Post, type SocialPlatform } from '@/lib/types';

import { SelectField, TextField } from '../kopi/fields';
import { buttonClass, ErrorBanner } from '../ui';

/** The same post for another platform, as a draft of its own with its own approval. */
export function CopyPost({ post, onCopied, onCancel }: { post: Post; onCopied: (copy: Post) => void; onCancel: () => void }) {
  const [platform, setPlatform] = useState<SocialPlatform>(SOCIAL_PLATFORMS.find((key) => key !== post.platform) ?? 'instagram');
  const [account, setAccount] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const accountError = postFieldError(error, 'account_name');

  async function copy() {
    setBusy(true);
    setError(undefined);
    try {
      onCopied(await api.post<Post>(`/api/v1/marketing/posts/${post.id}/copy`, { platform, account_name: account.trim() || null }));
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <div className="space-y-3 rounded-xl border border-white/10 bg-slate-950/40 p-4" data-testid="copy-post">
      <div className="grid gap-3 sm:grid-cols-2">
        <SelectField
          id="copy-platform"
          label="Salin ke"
          value={platform}
          onChange={setPlatform}
          options={SOCIAL_PLATFORMS.map((key) => ({ value: key, label: SOCIAL_PLATFORM_LABELS[key] }))}
        />
        <TextField id="copy-account" label="Akun di sana (boleh diisi nanti)" value={account} onChange={setAccount} maxLength={ACCOUNT_MAX} error={accountError} />
      </div>
      {error && !accountError ? <ErrorBanner message={describePostError(error)} /> : null}
      <div className="flex flex-wrap gap-2">
        <button type="button" className={buttonClass.primary} onClick={() => void copy()} disabled={busy}>
          {busy ? 'Menyalin…' : 'Buat salinannya'}
        </button>
        <button type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
          Batal
        </button>
      </div>
    </div>
  );
}
