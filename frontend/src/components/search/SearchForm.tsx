'use client';

import type { FormEvent } from 'react';
import { useState } from 'react';

import { askedFor, SEARCH_MAX } from '@/lib/searchFormat';

import { buttonClass, inputClass, labelClass } from '../ui';

export const SEARCH_NAME = 'Cari di seluruh kantor';

/** One line and Enter. Nothing is asked while somebody types: every letter would be a question to ten modules. */
export function SearchForm({ id, asked, onAsk, compact = false }: { id: string; asked: string; onAsk: (asked: string) => void; compact?: boolean }) {
  const [typed, setTyped] = useState(asked);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const question = askedFor(typed);
    if (question !== '') {
      onAsk(question);
    }
  };
  const field = <input id={id} type="search" className={inputClass} value={typed} onChange={(event) => setTyped(event.target.value)} maxLength={SEARCH_MAX} placeholder={compact ? 'Cari nama atau nomor' : undefined} />;
  if (compact) {
    return (
      <form role="search" aria-label={SEARCH_NAME} onSubmit={submit}>
        <label htmlFor={id} className="sr-only">
          {SEARCH_NAME}
        </label>
        {field}
      </form>
    );
  }
  return (
    <form role="search" aria-label={SEARCH_NAME} onSubmit={submit} className="flex items-end gap-3">
      <div className="min-w-0 flex-1">
        <label htmlFor={id} className={labelClass}>
          Nama, judul, atau nomor
        </label>
        {field}
      </div>
      <button type="submit" className={buttonClass.primary} disabled={askedFor(typed) === ''}>
        Cari
      </button>
    </form>
  );
}
