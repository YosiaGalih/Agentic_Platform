'use client';

import { useRef, useState, type FormEvent } from 'react';

import { api } from '@/lib/api';
import { formatDate, jakartaToday, parseRupiahInput } from '@/lib/clientFormat';
import { useFocusFirstInvalid } from '@/lib/hooks';
import { describePostError, NUMBERS, numbersText, postFieldError } from '@/lib/marketingFormat';
import { visibleText } from '@/lib/safeText';
import type { Post, PostNumbers as Values } from '@/lib/types';

import { TextField } from '../kopi/fields';
import { buttonClass, ErrorBanner, Panel } from '../ui';
import { Numbers } from './Numbers';

type Typed = Record<keyof Values, string>;
const NOTHING: Typed = { views: '', likes: '', comments: '', shares: '', clicks: '' };

function NumbersForm({ post, onSaved, onCancel }: { post: Post; onSaved: (post: Post) => void; onCancel: () => void }) {
  const [day, setDay] = useState(() => jakartaToday());
  const [typed, setTyped] = useState(NOTHING);
  const [refused, setRefused] = useState<readonly (keyof Values)[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const form = useRef<HTMLFormElement>(null);
  useFocusFirstInvalid(form, refused.length > 0 ? refused : error);
  const wrong = (name: keyof Values) => (refused.includes(name) ? 'Isi angka bulat, misalnya 1.200. Kosongkan bila tidak tahu.' : postFieldError(error, name));
  const shown = postFieldError(error, 'read_on') ?? NUMBERS.map(({ name }) => postFieldError(error, name)).find(Boolean);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const unread = NUMBERS.map(({ name }) => name).filter((name) => parseRupiahInput(typed[name]) === null);
    setRefused(unread);
    if (unread.length > 0) {
      return;
    }
    const numbers = Object.fromEntries(NUMBERS.map(({ name }) => [name, typed[name].trim() === '' ? null : Number(parseRupiahInput(typed[name]))]));
    setBusy(true);
    setError(undefined);
    try {
      onSaved(await api.post<Post>(`/api/v1/marketing/posts/${post.id}/metrics`, { read_on: day, ...numbers }));
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <form ref={form} className="space-y-3 rounded-xl border border-white/10 bg-slate-950/40 p-4" onSubmit={(event) => void submit(event)} noValidate>
      <p className="text-sm text-slate-300">Salin angkanya dari aplikasi platformnya. Yang tidak Anda ketahui, biarkan kosong.</p>
      <div className="grid gap-3 sm:grid-cols-3">
        <TextField id="numbers-day" label="Dibaca tanggal" type="date" value={day} onChange={setDay} error={postFieldError(error, 'read_on')} />
        {NUMBERS.map(({ name, label }) => (
          <TextField key={name} id={`numbers-${name}`} label={label} value={typed[name]} onChange={(value) => setTyped((old) => ({ ...old, [name]: value }))} inputMode="numeric" error={wrong(name)} />
        ))}
      </div>
      {error && !shown ? <ErrorBanner message={describePostError(error)} /> : null}
      <div className="flex flex-wrap gap-2">
        <button type="submit" className={buttonClass.primary} disabled={busy || day === '' || Object.values(typed).every((value) => value.trim() === '')}>
          {busy ? 'Menyimpan…' : 'Simpan angkanya'}
        </button>
        <button type="button" className={buttonClass.secondary} disabled={busy} onClick={onCancel}>
          Batal
        </button>
      </div>
    </form>
  );
}

/**
 * How a post did, typed in by a person: the application reads no platform (docs/phase-8/DESIGN.md section 4). Readings are
 * added, never changed; the newest one counts.
 */
export function PostNumbers({ post, writable, onSaved }: { post: Post; writable: boolean; onSaved: (post: Post) => void }) {
  const [open, setOpen] = useState(false);
  const [newest, ...older] = post.metrics;
  return (
    <Panel title="Hasilnya" titleId="post-numbers-heading">
      <div className="space-y-4" data-testid="post-numbers">
        {newest ? (
          <>
            <Numbers numbers={newest} />
            <p className="text-xs text-slate-500">{`Dibaca ${formatDate(newest.read_on)} oleh ${visibleText(newest.recorded_by.display_name)}.`}</p>
          </>
        ) : (
          <p className="text-sm text-slate-400">Angkanya belum dicatat.</p>
        )}
        {older.length > 0 ? (
          <ul className="space-y-1 text-xs text-slate-400" aria-label="Pembacaan sebelumnya">
            {older.map((reading) => (
              <li key={`${reading.read_on}:${reading.recorded_at}`} data-testid="older-reading">{`${formatDate(reading.read_on)}: ${numbersText(reading)}`}</li>
            ))}
          </ul>
        ) : null}
        {writable && !open ? (
          <button type="button" className={buttonClass.secondary} onClick={() => setOpen(true)}>
            Catat angka…
          </button>
        ) : null}
        {writable && open ? (
          <NumbersForm
            post={post}
            onCancel={() => setOpen(false)}
            onSaved={(saved) => {
              setOpen(false);
              onSaved(saved);
            }}
          />
        ) : null}
      </div>
    </Panel>
  );
}
