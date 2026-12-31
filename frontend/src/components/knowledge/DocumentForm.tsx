'use client';

import { useRef, useState, type FormEvent, type ReactNode } from 'react';

import { ApiError } from '@/lib/api';
import { useFocusFirstInvalid } from '@/lib/hooks';
import { formatDate } from '@/lib/clientFormat';
import { describeKnowledgeError, droppedBy, knowledgeFieldError, standingOf } from '@/lib/knowledgeFormat';
import type { KnowledgeText, KnowledgeVersion } from '@/lib/types';

import { TextField } from '../kopi/fields';
import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass } from '../ui';
import { DocumentText } from './DocumentText';

/** The API's limits, in letters. */
const TITLE_MAX = 120;
const BODY_MAX = 20_000;
const SOURCE_MAX = 200;
const FIELDS = ['title', 'body', 'source', 'effective_from'] as const;

/** The page is never loaded again here: that would lose what was typed. */
const TOO_LATE: Record<string, string> = {
  INVALID_KNOWLEDGE_TRANSITION: 'Draf ini baru saja dikirim untuk disetujui, jadi tulisan Anda belum tersimpan. Tulisan Anda masih ada di atas: salin dulu, lalu buka dokumennya dan tarik kembali drafnya.',
  DOCUMENT_RETIRED: 'Dokumen ini baru saja berhenti dipakai, jadi tulisan Anda tidak bisa disimpan di sini. Tulisan Anda masih ada di atas: salin bila masih diperlukan.',
};
const RELOADS = ['VERSION_CONFLICT', 'INVALID_KNOWLEDGE_TRANSITION'];

export interface DocumentWords {
  title: string;
  body: string;
  source: string | null;
  effective_from: string;
}

interface DocumentFormProps {
  start: DocumentWords;
  /** Nothing to save until something differs from `start`. */
  changedOnly?: boolean;
  /** What stands in `children` is complete. */
  ready?: boolean;
  /** The versions of the document: the ones that are approved and still to come may never count. */
  versions?: readonly KnowledgeVersion[];
  onSave: (words: DocumentWords) => Promise<void>;
  /** Reads the newest version after somebody else was first; what was typed stays, and the newest stands below it. */
  onReload?: () => Promise<KnowledgeText | null>;
  children?: ReactNode | ((untouched: boolean) => ReactNode);
}

/** The words of one version. */
export function DocumentForm({ start, changedOnly = false, ready = true, versions = [], onSave, onReload, children }: DocumentFormProps) {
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
  const untouched = FIELDS.every((field) => words[field] === start[field]);
  const same = changedOnly && untouched;
  const dropped = from === '' ? [] : droppedBy(versions, from);
  const code = error instanceof ApiError ? error.code : '';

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
      {typeof children === 'function' ? children(untouched) : children}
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
      {dropped.map((version) => (
        <p key={version.id} className="rounded-lg border border-amber-400/30 bg-amber-400/10 px-3 py-2 text-sm text-amber-100">
          {`Versi ${version.number} sudah disetujui untuk ${formatDate(version.effective_from)}. Bila draf ini disetujui, versi ${version.number} tidak pernah berlaku, karena draf ini berlaku lebih dulu atau pada hari yang sama. Pastikan isinya yang masih diperlukan ada di sini.`}
        </p>
      ))}
      {error && !beside ? <ErrorBanner message={TOO_LATE[code] ?? describeKnowledgeError(error)} /> : null}
      {onReload && RELOADS.includes(code) ? (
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
      <button type="submit" className={buttonClass.primary} disabled={busy || !ready || words.title === '' || length === 0 || length > BODY_MAX || from === '' || same}>
        {busy ? 'Menyimpan…' : 'Simpan draf'}
      </button>
    </form>
  );
}
