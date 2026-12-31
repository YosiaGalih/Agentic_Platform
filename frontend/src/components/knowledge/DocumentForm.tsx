'use client';

import { useRef, useState, type FormEvent, type ReactNode } from 'react';

import { ApiError } from '@/lib/api';
import { useFocusFirstInvalid } from '@/lib/hooks';
import { describeKnowledgeError, knowledgeFieldError, standingOf } from '@/lib/knowledgeFormat';
import type { KnowledgeText } from '@/lib/types';

import { TextField } from '../kopi/fields';
import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass } from '../ui';
import { DocumentText } from './DocumentText';

/** The API's limits, in letters. */
const TITLE_MAX = 120;
const BODY_MAX = 20_000;
const SOURCE_MAX = 200;
const FIELDS = ['title', 'body', 'source', 'effective_from'] as const;

export interface DocumentWords {
  title: string;
  body: string;
  source: string | null;
  effective_from: string;
}

/**
 * The words of one version. `onReload` reads the newest version after somebody else saved first; what was typed
 * stays, and the newest stands below it to compare.
 */
export function DocumentForm({ start, changedOnly = false, onSave, onReload, children }: { start: DocumentWords; changedOnly?: boolean; onSave: (words: DocumentWords) => Promise<void>; onReload?: () => Promise<KnowledgeText | null>; children?: ReactNode }) {
  const [title, setTitle] = useState(start.title);
  const [body, setBody] = useState(start.body);
  const [source, setSource] = useState(start.source ?? '');
  const [from, setFrom] = useState(start.effective_from);
  const [newest, setNewest] = useState<KnowledgeText | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const form = useRef<HTMLFormElement>(null);
  useFocusFirstInvalid(form, error);
  const wrong = Object.fromEntries(FIELDS.map((field) => [field, knowledgeFieldError(error, field)])) as Record<(typeof FIELDS)[number], string | undefined>;
  const beside = Object.values(wrong).some(Boolean);
  const length = [...body.trim()].length;
  const words: DocumentWords = { title: title.trim(), body: body.trim(), source: source.trim() || null, effective_from: from };
  const same = changedOnly && FIELDS.every((field) => words[field] === start[field]);

  /** The form stays busy after a save: the page moves on to the document. */
  async function attempt(action: () => Promise<void>, stay: boolean) {
    setBusy(true);
    setError(undefined);
    try {
      await action();
    } catch (caught) {
      setError(caught);
      setBusy(false);
      return;
    }
    setBusy(!stay);
  }
  const save = (event: FormEvent) => {
    event.preventDefault();
    void attempt(() => onSave(words), false);
  };

  return (
    <form ref={form} className="space-y-4" onSubmit={save} noValidate>
      {children}
      <TextField id="knowledge-title" label="Judul" value={title} onChange={setTitle} maxLength={TITLE_MAX} required error={wrong.title} />
      <div>
        <label htmlFor="knowledge-body" className={labelClass}>
          Isi
        </label>
        <textarea
          id="knowledge-body"
          rows={16}
          className={inputClass}
          value={body}
          required
          onChange={(event) => setBody(event.target.value)}
          aria-invalid={wrong.body ? true : undefined}
          aria-describedby={wrong.body ? 'knowledge-body-error' : 'knowledge-body-hint'}
          placeholder={'# Takaran\nTiga takar kopi untuk satu gelas.\n- Giling halus\n- Air 92 derajat'}
        />
        <p id="knowledge-body-hint" className="mt-1 text-xs text-slate-500">
          {'Baris yang diawali “# ” menjadi judul bagian, dan “- ” menjadi daftar. Judul bagian membantu orang dan AI menemukan bagiannya.'}
        </p>
        <p className={`mt-1 text-xs ${length > BODY_MAX ? 'text-rose-300' : 'text-slate-500'}`}>{`${length.toLocaleString('id-ID')} dari ${BODY_MAX.toLocaleString('id-ID')} huruf`}</p>
        <FieldHint id="knowledge-body-error" error={wrong.body} />
      </div>
      {length > 0 ? (
        <details className="rounded-lg border border-white/10 bg-slate-950/40 p-3 text-sm">
          <summary className="cursor-pointer text-slate-300">Lihat hasilnya</summary>
          <div className="mt-3">
            <DocumentText body={body} />
          </div>
        </details>
      ) : null}
      <div className="grid gap-4 sm:grid-cols-2">
        <TextField id="knowledge-from" label="Berlaku mulai" type="date" value={from} onChange={setFrom} error={wrong.effective_from} hint="Baru berlaku setelah disetujui. Bila tanggalnya sudah lewat saat itu, langsung berlaku." />
        <TextField id="knowledge-source" label="Sumber (bila ada)" value={source} onChange={setSource} maxLength={SOURCE_MAX} error={wrong.source} hint="Misalnya “rapat 3 Desember” atau nama aturan aslinya." />
      </div>
      {error && !beside ? <ErrorBanner message={describeKnowledgeError(error)} /> : null}
      {onReload && error instanceof ApiError && error.code === 'VERSION_CONFLICT' ? (
        <button type="button" className={buttonClass.secondary} disabled={busy} onClick={() => void attempt(async () => setNewest(await onReload()), true)}>
          Muat yang terbaru
        </button>
      ) : null}
      {newest ? (
        <div className="space-y-2 rounded-lg border border-white/10 bg-slate-950/40 p-3 text-sm text-slate-300">
          <p>{`Tulisan Anda tetap ada di atas. Yang terbaru sekarang (${standingOf(newest.standing).label.toLowerCase()}):`}</p>
          <DocumentText body={newest.body} />
        </div>
      ) : null}
      <button type="submit" className={buttonClass.primary} disabled={busy || words.title === '' || length === 0 || length > BODY_MAX || from === '' || same}>
        {busy ? 'Menyimpan…' : 'Simpan draf'}
      </button>
    </form>
  );
}
