'use client';

import { useRef, useState } from 'react';

import { api } from '@/lib/api';
import { describePostError, missingPieces, postFieldError, textProblem } from '@/lib/marketingFormat';
import { blocksOf, blockText } from '@/lib/publicationFormat';
import { visibleText } from '@/lib/safeText';
import type { Post, PublicationDetail } from '@/lib/types';

import { buttonClass, ErrorBanner, Panel } from '../ui';

const FIELDS = ['platform', 'account_name', 'planned_at', 'caption', 'files', 'people_confirmed'];

/** Everything that stands in the way of sending it, in words; the API asks for the same again. */
function obstacles(post: Post): string[] {
  const missing = missingPieces(post);
  return [
    ...(missing.length > 0 ? [`Masih kurang: ${missing.join(', ')}.`] : []),
    ...(post.text_problem === null ? [] : [textProblem(post.text_problem)]),
    ...post.files.flatMap((file) => [
      ...(file.outdated ? [`${visibleText(file.title)}: filenya sudah diganti di Aset. Pilih lagi supaya yang terbaru ikut.`] : []),
      ...file.blocks.map((block) => `${visibleText(file.title)}: ${blockText(block)}`),
    ]),
  ];
}

/**
 * Asks for the approval of a draft as it stands. From then on nothing of it can change but its hour. One Idempotency-Key per
 * version of the post, so a retry finds the request that was already made.
 */
export function SendPost({ post, onSent }: { post: Post; onSent: (publication: PublicationDetail) => void }) {
  const [promised, setPromised] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const request = useRef<{ version: number; key: string } | null>(null);
  const stops = obstacles(post);

  async function send() {
    if (request.current?.version !== post.version) {
      request.current = { version: post.version, key: crypto.randomUUID() };
    }
    setBusy(true);
    setError(undefined);
    try {
      onSent(
        await api.post<PublicationDetail>(
          `/api/v1/marketing/posts/${post.id}/request`,
          { expected_version: post.version, people_confirmed: promised },
          { idempotencyKey: request.current.key },
        ),
      );
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  const said = [describePostError(error), ...blocksOf(error).map(blockText), ...FIELDS.map((name) => postFieldError(error, name)).filter(Boolean)];
  return (
    <Panel title="Kirim untuk disetujui" titleId="send-post-heading" data-testid="send-post">
      {stops.length > 0 ? (
        <div className="space-y-2 text-sm text-amber-100">
          <p>Belum bisa dikirim:</p>
          <ul className="list-disc space-y-1 pl-5">
            {stops.map((stop) => (
              <li key={stop}>{stop}</li>
            ))}
          </ul>
        </div>
      ) : (
        <div className="space-y-4">
          <p className="text-sm text-slate-300">
            Orang lain membaca dan menyetujuinya, lalu Anda yang mengunggah. Setelah dikirim, isinya tidak bisa diubah; harga di teks dikunci sesuai daftar
            harga hari ini.
          </p>
          <label className="flex items-start gap-3 text-sm text-slate-100">
            <input type="checkbox" className="mt-1 h-4 w-4" checked={promised} onChange={(event) => setPromised(event.target.checked)} />
            <span>Tidak ada wajah atau data pelanggan di dalamnya, atau orangnya sudah mengizinkan.</span>
          </label>
          {error ? <ErrorBanner message={said.join(' ')} /> : null}
          <button type="button" className={buttonClass.primary} onClick={() => void send()} disabled={busy || !promised}>
            {busy ? 'Mengirim…' : 'Minta persetujuan'}
          </button>
        </div>
      )}
    </Panel>
  );
}
