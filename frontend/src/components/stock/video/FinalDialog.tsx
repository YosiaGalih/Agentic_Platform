'use client';

import Link from 'next/link';
import { useId, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';

import { api, fieldErrorsByName } from '@/lib/api';
import { formatDuration } from '@/lib/assetFormat';
import { useFocusTrap } from '@/lib/focus';
import { useApiResource } from '@/lib/hooks';
import { hasInBu, PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { Asset, Page, StockVideo, StockVideoVersion } from '@/lib/types';
import { describeVideoError, pageIsBehind, videoFieldErrorText } from '@/lib/videoFormat';

import { ModalOverlay } from '../../ModalOverlay';
import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass } from '../../ui';

type PromiseName = 'watched' | 'nobody_elses' | 'knows_ai' | 'no_writing';

const PROMISES: readonly { name: PromiseName; text: string; stockOnly?: true }[] = [
  { name: 'watched', text: 'Saya sudah menonton versi ini sampai selesai.' },
  { name: 'nobody_elses', text: 'Tidak ada merek, tokoh, atau wajah milik orang lain di dalamnya.' },
  { name: 'knows_ai', text: 'Saya tahu ini konten buatan AI dan harus diberi tanda AI saat diunggah.' },
  { name: 'no_writing', text: 'Tidak ada tulisan atau logo di dalamnya.', stockOnly: true },
];

/** The newest sounds of the library: more than anybody picks from in a list. */
const SOUNDS = 100;
const SHORTEST_SECONDS = 1;

/** What the API accepts as music (`app.domains.video.music`); it decides again. */
function usable(sound: Asset): boolean {
  return (
    sound.rights_status === 'CONFIRMED' &&
    sound.bound_project_id === null &&
    sound.latest_version?.scan_status === 'CLEAN' &&
    (sound.latest_version.duration_seconds ?? 0) >= SHORTEST_SECONDS
  );
}

function MusicField({ unitId, value, onChange, error }: { unitId: string; value: string; onChange: (id: string) => void; error?: string }) {
  const me = useMe();
  const id = useId();
  const mayRead = hasInBu(me, PERMISSIONS.assetsRead, unitId);
  const sounds = useApiResource<Page<Asset>>(mayRead ? '/api/v1/assets' : null, {
    business_unit_id: unitId,
    kind: 'AUDIO',
    status: 'READY',
    limit: SOUNDS,
  });
  const all = sounds.data?.items ?? [];
  const choices = all.filter(usable);
  const waiting = all.filter((sound) => sound.rights_status !== 'CONFIRMED').length;

  return (
    <div>
      <label htmlFor={id} className={labelClass}>
        Musik (opsional)
      </label>
      <select
        id={id}
        className={inputClass}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        disabled={sounds.loading}
        aria-invalid={error ? true : undefined}
        aria-describedby={`${id}-hint`}
      >
        <option value="">{sounds.loading ? 'Memuat musik…' : 'Tanpa musik'}</option>
        {choices.map((sound) => (
          <option key={sound.id} value={sound.id}>
            {visibleText(sound.title)} ({formatDuration(sound.latest_version?.duration_seconds ?? 0)})
          </option>
        ))}
      </select>
      <FieldHint id={`${id}-hint`} error={error} />
      <p className="mt-1 text-xs text-slate-400">
        Musik diulang atau dipotong supaya pas dengan videonya, lalu mengecil di akhir.{' '}
        {waiting > 0 ? `${waiting} musik lain belum bisa dipilih karena hak pakainya belum dikonfirmasi. ` : ''}
        {mayRead ? (
          <Link href="/assets" className="underline underline-offset-2 hover:text-white">
            Unggah musik atau konfirmasi haknya di Aset
          </Link>
        ) : (
          'Memilih musik membutuhkan izin membaca aset.'
        )}
      </p>
      {sounds.error ? <ErrorBanner message={describeVideoError(sounds.error)} /> : null}
    </div>
  );
}

/**
 * "Jadikan final": what the person says about the version they watched, and the music under it. The API refuses
 * it again without every promise; the media worker makes the file.
 */
export function FinalDialog({
  video,
  version,
  onCancel,
  onStarted,
  onBehind,
}: {
  video: StockVideo;
  version: StockVideoVersion;
  onCancel: () => void;
  onStarted: () => void;
  /** The refusal says that the page shows an older state. */
  onBehind: () => void;
}) {
  const [promised, setPromised] = useState<Partial<Record<PromiseName, boolean>>>({});
  const [music, setMusic] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const titleId = useId();
  const panel = useRef<HTMLDivElement>(null);
  useFocusTrap(panel);
  const stock = video.purpose === 'STOCK';
  const promises = PROMISES.filter((promise) => stock || !promise.stockOnly);
  const fields = fieldErrorsByName(error);

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === 'Escape' && !busy) {
      event.stopPropagation();
      onCancel();
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      await api.post<StockVideo>(`/api/v1/stock/video-versions/${version.id}/finalize`, {
        ...Object.fromEntries(promises.map(({ name }) => [name, promised[name] === true])),
        music_asset_id: music || null,
      });
      onStarted();
    } catch (caught) {
      setError(caught);
      setBusy(false);
      if (pageIsBehind(caught)) {
        onBehind();
      }
    }
  }

  return (
    <ModalOverlay onKeyDown={onKeyDown}>
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className="max-h-[90vh] w-full max-w-lg space-y-4 overflow-y-auto rounded-xl border border-white/10 bg-slate-900 p-6 shadow-2xl"
        data-testid="final-dialog"
      >
        <h2 id={titleId} className="text-lg font-semibold text-white">
          Jadikan versi {version.number} final
        </h2>
        <p className="text-sm text-slate-300">
          File finalnya disimpan di Aset dan bisa diunduh. Gratis, tanpa AI. Kalau nanti masih mau diperbaiki, videonya bisa dibuka lagi.
        </p>
        {version.simulated ? (
          <p className="rounded-lg border border-violet-400/30 bg-violet-500/10 px-3 py-2 text-sm text-violet-100">
            Ini video simulasi: bisa diunduh untuk mencoba alurnya, tetapi tidak bisa dijual atau dipublikasikan.
          </p>
        ) : null}
        <form onSubmit={(event) => void submit(event)} className="space-y-4" noValidate>
          <fieldset className="space-y-2">
            <legend className="text-sm font-medium text-white">Saya menyatakan bahwa:</legend>
            {promises.map(({ name, text }) => (
              <label key={name} className="flex items-start gap-2 text-sm text-slate-200">
                <input
                  type="checkbox"
                  className="mt-1"
                  checked={promised[name] === true}
                  onChange={(event) => setPromised((current) => ({ ...current, [name]: event.target.checked }))}
                />
                <span>{text}</span>
              </label>
            ))}
          </fieldset>
          {stock ? (
            <p className="text-xs text-slate-400">Klip untuk marketplace selalu tanpa suara.</p>
          ) : (
            <MusicField
              unitId={video.business_unit_id}
              value={music}
              onChange={setMusic}
              error={videoFieldErrorText(fields.music_asset_id)}
            />
          )}
          {error && !fields.music_asset_id ? <ErrorBanner message={describeVideoError(error)} /> : null}
          <div className="flex flex-wrap justify-end gap-2">
            <button type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
              Batal
            </button>
            <button type="submit" className={buttonClass.primary} disabled={busy || !promises.every(({ name }) => promised[name] === true)}>
              {busy ? 'Mengirim…' : 'Jadikan final'}
            </button>
          </div>
        </form>
      </div>
    </ModalOverlay>
  );
}
