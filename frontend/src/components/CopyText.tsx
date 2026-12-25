'use client';

import { useState } from 'react';

import { hasHiddenCharacters } from '@/lib/safeText';

import { buttonClass, ErrorBanner, SuccessBanner } from './ui';

/**
 * A button that puts `text` on the clipboard, and what became of it. Text with invisible or direction-changing
 * characters is refused: what is pasted elsewhere would not be what was read here.
 */
export function CopyText({ text, label = 'Salin', done }: { text: string; label?: string; done: string }) {
  const [copied, setCopied] = useState<{ text: string; ok: boolean } | null>(null);

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopied({ text, ok: true });
    } catch {
      setCopied({ text, ok: false });
    }
  }

  if (hasHiddenCharacters(text)) {
    return <ErrorBanner message="Teks ini berisi karakter tersembunyi dan tidak dapat disalin." />;
  }
  const outcome = copied?.text === text ? copied : null;
  return (
    <div className="space-y-2">
      <button type="button" className={buttonClass.primary} onClick={() => void copy()}>
        {label}
      </button>
      {outcome?.ok ? <SuccessBanner message={done} /> : null}
      {outcome && !outcome.ok ? <ErrorBanner message="Teks tidak dapat disalin otomatis. Pilih teksnya lalu salin secara manual." /> : null}
    </div>
  );
}
