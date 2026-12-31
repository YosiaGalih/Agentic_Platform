'use client';

import { useMemo, useState, type SyntheticEvent } from 'react';

import { ASSET_KIND_LABELS, label, RIGHTS_STATUS_LABELS, RIGHTS_STATUS_TONES, tone } from '@/lib/assetFormat';
import { useApiResource, usePaginatedList } from '@/lib/hooks';
import { describePostError } from '@/lib/marketingFormat';
import { visibleText } from '@/lib/safeText';
import type { Asset } from '@/lib/types';

import { AssetThumbnail } from '../assets/AssetThumbnail';
import { buttonClass, Chip, EmptyState, ErrorBanner, FieldHint, inputClass, LoadingState } from '../ui';

export const FILES_MAX = 10;

/** A file of the library chosen for a post. */
export interface ChosenFile {
  assetId: string;
  title: string;
  photo: boolean;
}

const KINDS = ['IMAGE', 'VIDEO', 'RENDER_OUTPUT'] as const;
const KIND_LABELS: Record<(typeof KINDS)[number], string> = { IMAGE: 'Foto', VIDEO: ASSET_KIND_LABELS.VIDEO, RENDER_OUTPUT: ASSET_KIND_LABELS.RENDER_OUTPUT };

/** The library's own small picture of a file. */
export function FileThumbnail({ assetId, className }: { assetId: string; className?: string }) {
  const asset = useApiResource<Asset>(`/api/v1/assets/${assetId}`, undefined, { keepPreviousData: true });
  if (!asset.data) {
    return <div aria-hidden className={`aspect-video rounded-lg bg-slate-950/70 ${className ?? ''}`} />;
  }
  return <AssetThumbnail asset={asset.data} className={className} />;
}

function Library({ unitId, chosen, onChoose }: { unitId: string; chosen: readonly ChosenFile[]; onChoose: (asset: Asset) => void }) {
  const [kind, setKind] = useState<(typeof KINDS)[number]>('IMAGE');
  const [typed, setTyped] = useState('');
  const [search, setSearch] = useState('');
  const query = useMemo(() => ({ business_unit_id: unitId, status: 'READY', kind, q: search || undefined, limit: 24 }), [unitId, kind, search]);
  const list = usePaginatedList<Asset>('/api/v1/assets', query);
  const free = list.items.filter((asset) => asset.archived_at === null && !chosen.some((file) => file.assetId === asset.id));

  // Not a form of its own: it stands inside the form of the post.
  function find(event: SyntheticEvent) {
    event.preventDefault();
    setSearch(typed.trim());
  }

  return (
    <div className="space-y-3 rounded-xl border border-white/10 bg-slate-950/40 p-4" data-testid="post-library">
      <div className="flex flex-wrap gap-2">
        <label htmlFor="post-library-kind" className="sr-only">
          Jenis file
        </label>
        <div className="w-full sm:w-40">
          <select id="post-library-kind" className={inputClass} value={kind} onChange={(event) => setKind(event.target.value as (typeof KINDS)[number])}>
            {KINDS.map((key) => (
              <option key={key} value={key}>
                {KIND_LABELS[key]}
              </option>
            ))}
          </select>
        </div>
        <label htmlFor="post-library-search" className="sr-only">
          Cari di Aset
        </label>
        <div className="min-w-0 flex-1">
          <input
            id="post-library-search"
            type="search"
            className={inputClass}
            placeholder="Cari judul atau tag…"
            value={typed}
            maxLength={100}
            onChange={(event) => setTyped(event.target.value)}
            onKeyDown={(event) => (event.key === 'Enter' ? find(event) : undefined)}
          />
        </div>
        <button type="button" className={buttonClass.secondary} onClick={find}>
          Cari
        </button>
      </div>
      {list.loading ? (
        <LoadingState label="Memuat aset…" />
      ) : list.error ? (
        <ErrorBanner message={describePostError(list.error)} />
      ) : free.length === 0 ? (
        <EmptyState>{search ? 'Tidak ada yang cocok.' : 'Tidak ada lagi yang bisa dipilih. File baru diunggah di halaman Aset.'}</EmptyState>
      ) : (
        <ul className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4">
          {free.map((asset) => (
            <li key={asset.id} className="space-y-2 rounded-lg border border-white/10 p-2">
              <AssetThumbnail asset={asset} />
              <p className="break-words text-sm text-white">{visibleText(asset.title)}</p>
              <Chip tone={tone(RIGHTS_STATUS_TONES, asset.rights_status)}>Hak: {label(RIGHTS_STATUS_LABELS, asset.rights_status)}</Chip>
              <button type="button" className={`${buttonClass.secondary} w-full`} aria-label={`Pilih ${visibleText(asset.title)}`} onClick={() => onChoose(asset)}>
                Pilih
              </button>
            </li>
          ))}
        </ul>
      )}
      {list.nextCursor ? (
        <button type="button" className={buttonClass.secondary} onClick={() => void list.loadMore()} disabled={list.loadingMore}>
          {list.loadingMore ? 'Memuat…' : 'Muat lagi'}
        </button>
      ) : null}
    </div>
  );
}

/**
 * One video, or 1 to 10 photos in the order they are shown. Choosing the other kind starts over, so the two are never
 * mixed; the API judges every file again.
 */
export function FilePicker({
  unitId,
  files,
  onChange,
  error,
}: {
  unitId: string;
  files: readonly ChosenFile[];
  onChange: (files: ChosenFile[]) => void;
  error?: string;
}) {
  const [open, setOpen] = useState(false);
  const full = files.length >= FILES_MAX;

  function choose(asset: Asset) {
    const file: ChosenFile = { assetId: asset.id, title: asset.title, photo: asset.kind === 'IMAGE' };
    const photos = file.photo ? files.filter((one) => one.photo) : [];
    onChange([...photos, file]);
    if (!file.photo) {
      setOpen(false);
    }
  }

  function forward(index: number) {
    const next = [...files];
    const [moved] = next.splice(index, 1);
    if (moved) {
      next.splice(index - 1, 0, moved);
      onChange(next);
    }
  }

  return (
    <fieldset className="space-y-3" aria-describedby={error ? 'post-files-help post-files-error' : 'post-files-help'}>
      <legend className="text-xs font-medium uppercase tracking-wide text-slate-400">Video atau foto</legend>
      <p id="post-files-help" className="text-xs text-slate-500">
        Satu video, atau 1 sampai {FILES_MAX} foto. Yang pertama jadi sampulnya.
      </p>
      <FieldHint id="post-files-error" error={error} />
      {files.length > 0 ? (
        <ul aria-label="File yang dipilih" className="space-y-2">
          {files.map((file, index) => (
            <li key={file.assetId} className="flex flex-wrap items-center gap-3 rounded-lg border border-white/10 bg-slate-950/40 p-2">
              <FileThumbnail assetId={file.assetId} className="w-24 shrink-0" />
              <span className="min-w-0 flex-1 break-words text-sm text-white">
                {files.length > 1 ? `${index + 1}. ` : ''}
                {visibleText(file.title)}
              </span>
              <span className="flex gap-1">
                {index > 0 ? (
                  <button type="button" className={buttonClass.ghost} aria-label={`Majukan ${visibleText(file.title)}`} onClick={() => forward(index)}>
                    Majukan
                  </button>
                ) : null}
                <button
                  type="button"
                  className={buttonClass.ghost}
                  aria-label={`Keluarkan ${visibleText(file.title)}`}
                  onClick={() => onChange(files.filter((one) => one.assetId !== file.assetId))}
                >
                  Keluarkan
                </button>
              </span>
            </li>
          ))}
        </ul>
      ) : null}
      {open && !full ? <Library unitId={unitId} chosen={files} onChoose={choose} /> : null}
      <button type="button" className={buttonClass.secondary} aria-expanded={open && !full} disabled={full} onClick={() => setOpen(!open)}>
        {full ? 'Sudah 10 foto' : open ? 'Tutup daftar aset' : 'Pilih dari Aset…'}
      </button>
    </fieldset>
  );
}
