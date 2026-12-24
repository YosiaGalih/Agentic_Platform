'use client';

import Link from 'next/link';
import { useMemo, useState, type FormEvent } from 'react';

import { api } from '@/lib/api';
import {
  ASSET_KIND_LABELS,
  ASSET_SOURCE_LABELS,
  formatDuration,
  label,
  RIGHTS_STATUS_LABELS,
  RIGHTS_STATUS_TONES,
  tone,
} from '@/lib/assetFormat';
import { formatDateTime } from '@/lib/format';
import { useApiResource, usePaginatedList } from '@/lib/hooks';
import { visibleText } from '@/lib/safeText';
import { describeStudioError } from '@/lib/studioFormat';
import type { Asset, AssetKind, SelectedAsset } from '@/lib/types';

import { AssetThumbnail } from '../assets/AssetThumbnail';
import { UploadPanel } from '../assets/UploadPanel';
import { buttonClass, Chip, EmptyState, ErrorBanner, Forbidden, inputClass, LoadingState, Panel } from '../ui';
import type { ProjectTabProps } from './ProjectView';

const PICKER_KINDS: readonly AssetKind[] = ['VIDEO', 'IMAGE', 'AUDIO'];

/** Why a selected asset cannot go into a storyboard now (null when it can). */
function unusableReason(asset: Asset, projectId: string): string | null {
  if (asset.archived_at) {
    return 'Diarsip: tidak dapat dipakai di storyboard.';
  }
  if (asset.status !== 'READY') {
    return 'Belum siap dipakai.';
  }
  if (asset.bound_project_id && asset.bound_project_id !== projectId) {
    return 'Materi klien proyek lain.';
  }
  return null;
}

function AssetFacts({ asset }: { asset: Asset }) {
  const duration = asset.latest_version?.duration_seconds;
  return (
    <div className="mt-1 flex flex-wrap gap-1">
      <Chip>{label(ASSET_KIND_LABELS, asset.kind)}</Chip>
      {duration ? <Chip>{formatDuration(duration)}</Chip> : null}
      <Chip tone={asset.source === 'CLIENT_PROVIDED' ? 'violet' : 'neutral'}>{label(ASSET_SOURCE_LABELS, asset.source)}</Chip>
      <Chip tone={tone(RIGHTS_STATUS_TONES, asset.rights_status)}>Hak: {label(RIGHTS_STATUS_LABELS, asset.rights_status)}</Chip>
    </div>
  );
}

function AssetPicker({
  projectId,
  businessUnitId,
  selectedIds,
  onSelected,
}: {
  projectId: string;
  businessUnitId: string;
  selectedIds: ReadonlySet<string>;
  onSelected: () => void;
}) {
  const [kind, setKind] = useState<AssetKind | ''>('');
  const [searchText, setSearchText] = useState('');
  const [query, setQuery] = useState('');
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(undefined);
  const filters = useMemo(
    () => ({ business_unit_id: businessUnitId, status: 'READY', kind: kind || undefined, q: query || undefined, limit: 24 }),
    [businessUnitId, kind, query],
  );
  const list = usePaginatedList<Asset>('/api/v1/assets', filters);
  // The library lists every ready asset of the unit; a project can use the uploads that are not another
  // project's client material (the API refuses the rest).
  const candidates = list.items.filter(
    (asset) =>
      asset.kind !== 'RENDER_OUTPUT' &&
      !selectedIds.has(asset.id) &&
      !asset.archived_at &&
      (!asset.bound_project_id || asset.bound_project_id === projectId),
  );

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setQuery(searchText.trim());
  }

  async function choose(asset: Asset) {
    setBusyId(asset.id);
    setError(undefined);
    try {
      await api.post(`/api/v1/creative-projects/${projectId}/assets`, { asset_id: asset.id });
      onSelected();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusyId(null);
    }
  }

  return (
    <Panel
      title="Pilih dari Asset Library"
      titleId="asset-picker-heading"
      data-testid="asset-picker"
      actions={
        <div className="flex flex-wrap items-center gap-2">
          <label htmlFor="picker-kind" className="sr-only">
            Filter jenis
          </label>
          <select
            id="picker-kind"
            className={`${inputClass} w-36`}
            value={kind}
            onChange={(event) => setKind(event.target.value as AssetKind | '')}
          >
            <option value="">Semua jenis</option>
            {PICKER_KINDS.map((value) => (
              <option key={value} value={value}>
                {ASSET_KIND_LABELS[value]}
              </option>
            ))}
          </select>
          <button type="button" className={buttonClass.secondary} onClick={() => list.reload()}>
            Muat ulang
          </button>
        </div>
      }
    >
      <form className="mb-4 flex gap-2" onSubmit={search} role="search">
        <label htmlFor="picker-search" className="sr-only">
          Cari aset
        </label>
        <input
          id="picker-search"
          type="search"
          className={inputClass}
          placeholder="Cari judul atau tag…"
          value={searchText}
          maxLength={100}
          onChange={(event) => setSearchText(event.target.value)}
        />
        <button type="submit" className={buttonClass.secondary}>
          Cari
        </button>
      </form>
      <p className="mb-3 text-xs text-slate-400">
        Hanya aset unit ini yang sudah lolos pemindaian. Materi yang baru diupload muncul di sini setelah selesai diproses.
      </p>
      {error ? (
        <div className="mb-3">
          <ErrorBanner message={describeStudioError(error)} />
        </div>
      ) : null}
      {list.loading ? (
        <LoadingState label="Memuat aset…" />
      ) : list.error ? (
        <ErrorBanner message={describeStudioError(list.error)} />
      ) : candidates.length === 0 ? (
        <EmptyState>{query ? 'Tidak ada aset yang cocok.' : 'Tidak ada aset lain yang dapat dipilih.'}</EmptyState>
      ) : (
        <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {candidates.map((asset) => (
            <li key={asset.id} className="rounded-xl border border-white/10 bg-slate-950/40 p-3" data-testid="picker-asset">
              <AssetThumbnail asset={asset} />
              <p className="mt-2 truncate text-sm font-medium text-white">{visibleText(asset.title)}</p>
              <AssetFacts asset={asset} />
              <button
                type="button"
                className={`${buttonClass.primary} mt-3 w-full`}
                onClick={() => void choose(asset)}
                disabled={busyId !== null}
                aria-label={`${busyId === asset.id ? 'Memilih' : 'Pilih'} ${visibleText(asset.title)}`}
              >
                {busyId === asset.id ? 'Memilih…' : 'Pilih'}
              </button>
            </li>
          ))}
        </ul>
      )}
      {list.nextCursor ? (
        <div className="mt-4 flex justify-center">
          <button type="button" className={buttonClass.secondary} onClick={() => void list.loadMore()} disabled={list.loadingMore}>
            {list.loadingMore ? 'Memuat…' : 'Muat lagi'}
          </button>
        </div>
      ) : null}
    </Panel>
  );
}

export function AssetsTab({ project, can }: ProjectTabProps) {
  const selection = useApiResource<{ items: SelectedAsset[] }>(
    can.readAssets ? `/api/v1/creative-projects/${project.id}/assets` : null,
    undefined,
    { keepPreviousData: true },
  );
  const [removingId, setRemovingId] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(undefined);
  const items = useMemo(() => selection.data?.items ?? [], [selection.data]);
  const selectedIds = useMemo(() => new Set(items.map((item) => item.asset.id)), [items]);
  const canChange = can.edit && !can.finalized;

  if (!can.readAssets) {
    return <Forbidden message="Melihat aset proyek membutuhkan izin membaca aset di unit bisnis ini." />;
  }

  async function remove(assetId: string) {
    setRemovingId(assetId);
    setError(undefined);
    try {
      await api.delete(`/api/v1/creative-projects/${project.id}/assets/${assetId}`);
      selection.reload();
    } catch (caught) {
      setError(caught);
    } finally {
      setRemovingId(null);
    }
  }

  return (
    <div className="space-y-6">
      <Panel title={`Aset proyek (${items.length})`} titleId="project-assets-heading">
        <p className="mb-4 text-sm text-slate-400">
          Storyboard hanya dapat memakai aset yang dipilih di sini. Hak pakai setiap aset harus dikonfirmasi sebelum hasilnya
          dikirim ke klien.
        </p>
        {error ? (
          <div className="mb-3">
            <ErrorBanner message={describeStudioError(error)} />
          </div>
        ) : null}
        {selection.loading && !selection.data ? (
          <LoadingState label="Memuat aset proyek…" />
        ) : selection.error && !selection.data ? (
          <ErrorBanner message={describeStudioError(selection.error)} />
        ) : items.length === 0 ? (
          <EmptyState>Belum ada aset yang dipilih.</EmptyState>
        ) : (
          <ul className="space-y-2" data-testid="selected-assets">
            {items.map(({ asset, added_by, added_at }) => {
              const reason = unusableReason(asset, project.id);
              return (
                <li
                  key={asset.id}
                  className="flex flex-wrap items-center gap-3 rounded-xl border border-white/10 bg-slate-950/40 p-3"
                  data-testid="selected-asset"
                  data-asset-id={asset.id}
                >
                  <AssetThumbnail asset={asset} className="w-28 shrink-0" />
                  <div className="min-w-0 flex-1">
                    <Link href={`/assets/${asset.id}`} className="block truncate font-medium text-white hover:underline">
                      {visibleText(asset.title)}
                    </Link>
                    <AssetFacts asset={asset} />
                    <p className="mt-1 text-xs text-slate-500">
                      Dipilih {visibleText(added_by.display_name)}, {formatDateTime(added_at)}
                    </p>
                    {reason ? <p className="mt-1 text-xs text-amber-300">{reason}</p> : null}
                  </div>
                  {canChange ? (
                    <button
                      type="button"
                      className={buttonClass.secondary}
                      onClick={() => void remove(asset.id)}
                      disabled={removingId !== null}
                      aria-label={`${removingId === asset.id ? 'Mengeluarkan' : 'Keluarkan'} ${visibleText(asset.title)}`}
                    >
                      {removingId === asset.id ? 'Mengeluarkan…' : 'Keluarkan'}
                    </button>
                  ) : null}
                </li>
              );
            })}
          </ul>
        )}
      </Panel>

      {canChange ? (
        <AssetPicker
          projectId={project.id}
          businessUnitId={project.business_unit_id}
          selectedIds={selectedIds}
          onSelected={selection.reload}
        />
      ) : null}

      {can.upload && !can.finalized ? (
        <UploadPanel
          project={{ id: project.id, businessUnitId: project.business_unit_id }}
          onUploaded={() => undefined}
          onAlreadyCompleted={() => undefined}
        />
      ) : null}
    </div>
  );
}
