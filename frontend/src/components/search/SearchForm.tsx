'use client';

import type { FormEvent } from 'react';
import { useState } from 'react';

import { askedFor, SEARCH_MAX } from '@/lib/searchFormat';

import { buttonClass, cx, inputClass, labelClass } from '../ui';

export const SEARCH_NAME = 'Cari di seluruh kantor';

/** One line and Enter. Nothing is asked while somebody types: every letter would be a question to ten modules. */
export function SearchForm({ id, asked, onAsk, compact = false }: { id: string; asked: string; onAsk: (asked: string) => void; compact?: boolean }) {
  const [typed, setTyped] = useState(asked);
  const [short, setShort] = useState(false);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const question = askedFor(typed);
    setShort(question === '' && typed.trim() !== '');
    if (question !== '') {
      onAsk(question);
    }
  };
  const change = (value: string) => {
    setTyped(value);
    setShort(false);
  };
  const hint = `${id}-hint`;
  const field = <input id={id} type="search" className={inputClass} value={typed} onChange={(event) => change(event.target.value)} maxLength={SEARCH_MAX} placeholder={compact ? 'Cari nama atau nomor' : undefined} aria-describedby={short ? hint : undefined} />;
  const tooShort = short ? (
    <p id={hint} role="status" className={cx('text-xs text-amber-100', compact ? 'absolute right-0 top-full z-10 mt-1 rounded-lg border border-white/10 bg-slate-900 px-3 py-2' : 'mt-1')}>
      Tulis sedikitnya dua huruf.
    </p>
  ) : null;
  if (compact) {
    return (
      <form role="search" aria-label={SEARCH_NAME} onSubmit={submit} className="relative">
        <label htmlFor={id} className="sr-only">
          {SEARCH_NAME}
        </label>
        {field}
        {tooShort}
      </form>
    );
  }
  return (
    <form role="search" aria-label={SEARCH_NAME} onSubmit={submit}>
      <label htmlFor={id} className={labelClass}>
        Nama, judul, nomor, atau isi dokumen
      </label>
      <div className="flex items-center gap-3">
        <div className="min-w-0 flex-1">{field}</div>
        <button type="submit" className={buttonClass.primary}>
          Cari
        </button>
      </div>
      {tooShort}
    </form>
  );
}
