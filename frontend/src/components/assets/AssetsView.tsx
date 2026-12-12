'use client';

import Link from 'next/link';
import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react';

import { ApiError, apiFetch, describeApiError, type QueryValue } from '@/lib/api';
import {
  ASSET_KIND_LABELS,
  ASSET_STATUS_LABELS,
  ASSET_STATUS_TONES,
  label,
  RIGHTS_STATUS_LABELS,
  RIGHTS_STATUS_TONES,
  tone,
} from '@/lib/assetFormat';
import { useBusinessUnit } from '@/lib/businessUnit';
import { formatDateTime } from '@/lib/format';
import { usePaginatedList } from '@/lib/hooks';
import { businessUnitName, PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe, useSession } from '@/lib/session';
import { ASSET_STATUSES, type Asset, type AssetKind, type AssetStatus, type Me, type Page } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, Forbidden, inputClass, LoadingState, PageHeader, Panel } from '../ui';
import { AssetThumbnail } from './AssetThumbnail';
import { UploadPanel } from './UploadPanel';

const POLL_MS = 3000;
/** After failed refreshes the delay doubles up to this, so a struggling API is not hammered. */
const MAX_POLL_MS = 30_000;
/** Assets that left the "processing" list are fetched one by one, at most this many per refresh. */
const MAX_SINGLE_FETCHES = 5;
const KIND_FILTERS: readonly AssetKind[] = ['VIDEO', 'IMAGE', 'AUDIO', 'RENDER_OUTPUT'];

/** Fresh copies by id; null means the asset is no longer visible to the user (404). */
type FreshAssets = ReadonlyMap<string, Asset | null>;

/**
 * Refreshes the listed assets the media worker is still scanning until each is READY, QUARANTINED or
 * REJECTED: while the tab is visible, one request for the assets still processing under the same filters
 * every few seconds (the next one only after the previous answered), plus single requests for the few
 * that left that list since the last refresh. Failures back off up to 30 seconds.
 */
function useProcessingRefresh(
  assets: readonly Asset[],
  filters: Readonly<Record<string, QueryValue>>,
  apply: (fresh: FreshAssets) => void,
) {
  const ids = assets
    .filter((asset) => asset.status === 'PROCESSING')
    .map((asset) => asset.id)
    .join(',');

  useEffect(() => {
    if (!ids) {
      return;
    }
    const wanted = ids.split(',');
    const controller = new AbortController();
    const { signal } = controller;
    let delay = POLL_MS;
    let timer: number | undefined;

    async function refresh(): Promise<void> {
      const page = await apiFetch<Page<Asset>>('/api/v1/assets', {
        query: { ...filters, status: 'PROCESSING', limit: 100 },
        signal,
      });
      const fresh = new Map<string, Asset | null>();
      for (const asset of page.items) {
        if (wanted.includes(asset.id)) {
          fresh.set(asset.id, asset);
        }
      }
      const left = wanted.filter((id) => !fresh.has(id)).slice(0, MAX_SINGLE_FETCHES);
      await Promise.all(
        left.map(async (id) => {
          try {
            fresh.set(id, await apiFetch<Asset>(`/api/v1/assets/${id}`, { signal }));
          } catch (error) {
            if (!(error instanceof ApiError && error.status === 404)) {
              throw error;
            }
            fresh.set(id, null);
          }
        }),
      );
      apply(fresh);
    }

    function schedule() {
      timer = window.setTimeout(() => {
        if (document.visibilityState !== 'visible') {
          schedule();
          return;
        }
        refresh()
          .then(() => {
            delay = POLL_MS;
          })
          .catch(() => {
            delay = Math.min(delay * 2, MAX_POLL_MS);
          })
          .finally(() => {
            if (!signal.aborted) {
              schedule();
            }
          });
      }, delay);
    }

    schedule();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [ids, filters, apply]);
}

function AssetCard({ asset, me }: { asset: Asset; me: Me }) {
  return (
    <li data-testid="asset-card" data-asset-id={asset.id}>
      <Link
        href={`/assets/${asset.id}`}
        className="block h-full rounded-xl border border-white/10 bg-slate-950/40 p-3 hover:border-violet-400/40 hover:bg-white/5"
      >
        <AssetThumbnail asset={asset} />
        <p className="mt-3 truncate font-medium text-white" data-testid="asset-title">
          {visibleText(asset.title)}
        </p>
        <div className="mt-2 flex flex-wrap gap-1">
          <Chip tone={tone(ASSET_STATUS_TONES, asset.status)}>
            <span data-testid="asset-status">{label(ASSET_STATUS_LABELS, asset.status)}</span>
          </Chip>
          <Chip>{label(ASSET_KIND_LABELS, asset.kind)}</Chip>
          {asset.kind === 'RENDER_OUTPUT' ? null : (
            <Chip tone={tone(RIGHTS_STATUS_TONES, asset.rights_status)}>
              Hak: {label(RIGHTS_STATUS_LABELS, asset.rights_status)}
            </Chip>
          )}
          {asset.archived_at ? <Chip>Diarsipkan</Chip> : null}
        </div>
        <p className="mt-2 text-xs text-slate-400">
          {businessUnitName(me, asset.business_unit_id)} · {formatDateTime(asset.created_at)}
        </p>
      </Link>
    </li>
  );
}

export function AssetsView() {
  const me = useMe();
  const { busWith, hasAnyBu } = useSession();
  const { selected } = useBusinessUnit();
  const readableUnits = busWith(PERMISSIONS.assetsRead);
  const [unitFilter, setUnitFilter] = useState('');
  const [kindFilter, setKindFilter] = useState<AssetKind | ''>('');
  const [statusFilter, setStatusFilter] = useState<AssetStatus | ''>('');
  const [searchText, setSearchText] = useState('');
  const [query, setQuery] = useState('');
  const [includeArchived, setIncludeArchived] = useState(false);

  // The topbar selection is the default filter; the local filter can narrow it further.
  const effectiveUnit = unitFilter || (selected !== 'all' ? selected : '');
  const unitAllowed = !effectiveUnit || readableUnits.some((unit) => unit.id === effectiveUnit);
  const canRead = hasAnyBu(PERMISSIONS.assetsRead);

  const filters = useMemo(
    () => ({
      business_unit_id: effectiveUnit || undefined,
      kind: kindFilter || undefined,
      status: statusFilter || undefined,
      q: query || undefined,
      include_archived: includeArchived || undefined,
      limit: 24,
    }),
    [effectiveUnit, kindFilter, statusFilter, query, includeArchived],
  );
  const list = usePaginatedList<Asset>(canRead && unitAllowed ? '/api/v1/assets' : null, filters);
  const { update, prepend, reload } = list;
  const apply = useCallback(
    (fresh: FreshAssets) => update((item) => (fresh.has(item.id) ? (fresh.get(item.id) ?? null) : item)),
    [update],
  );
  useProcessingRefresh(list.items, filters, apply);

  if (!canRead) {
    return (
      <>
        <PageHeader title="Asset Library" />
        <Forbidden message="Anda belum memiliki akses untuk melihat aset di unit bisnis mana pun." />
      </>
    );
  }

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setQuery(searchText.trim());
  }

  function uploaded(asset: Asset) {
    if (query) {
      reload(); // only the API knows whether the new asset matches the search text
      return;
    }
    // A new upload is PROCESSING: show it right away if it matches the active filters.
    const matches =
      (!effectiveUnit || asset.business_unit_id === effectiveUnit) &&
      (!kindFilter || asset.kind === kindFilter) &&
      (!statusFilter || asset.status === statusFilter);
    if (matches) {
      prepend(asset, (loaded) => loaded.id === asset.id);
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Asset Library"
        description="Video, gambar dan audio per unit bisnis. Setiap file dipindai antivirus dan diperiksa di sandbox sebelum siap dipakai; hak pakainya dikonfirmasi oleh pemegang izin approval kreatif."
      />

      {hasAnyBu(PERMISSIONS.assetsUpload) ? <UploadPanel onUploaded={uploaded} onAlreadyCompleted={reload} /> : null}

      <Panel
        title="Daftar aset"
        titleId="asset-list-heading"
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <label htmlFor="asset-filter-bu" className="sr-only">
              Filter unit bisnis
            </label>
            <select
              id="asset-filter-bu"
              className={`${inputClass} w-48`}
              value={unitFilter}
              onChange={(event) => setUnitFilter(event.target.value)}
            >
              <option value="">{selected !== 'all' ? 'Unit terpilih' : 'Semua unit'}</option>
              {readableUnits.map((unit) => (
                <option key={unit.id} value={unit.id}>
                  {unit.name}
                </option>
              ))}
            </select>
            <label htmlFor="asset-filter-kind" className="sr-only">
              Filter jenis
            </label>
            <select
              id="asset-filter-kind"
              className={`${inputClass} w-36`}
              value={kindFilter}
              onChange={(event) => setKindFilter(event.target.value as AssetKind | '')}
            >
              <option value="">Semua jenis</option>
              {KIND_FILTERS.map((kind) => (
                <option key={kind} value={kind}>
                  {ASSET_KIND_LABELS[kind]}
                </option>
              ))}
            </select>
            <label htmlFor="asset-filter-status" className="sr-only">
              Filter status
            </label>
            <select
              id="asset-filter-status"
              className={`${inputClass} w-36`}
              value={statusFilter}
              onChange={(event) => setStatusFilter(event.target.value as AssetStatus | '')}
            >
              <option value="">Semua status</option>
              {ASSET_STATUSES.map((status) => (
                <option key={status} value={status}>
                  {ASSET_STATUS_LABELS[status]}
                </option>
              ))}
            </select>
            <label className="flex items-center gap-2 text-xs text-slate-300">
              <input
                type="checkbox"
                checked={includeArchived}
                onChange={(event) => setIncludeArchived(event.target.checked)}
              />
              Tampilkan arsip
            </label>
          </div>
        }
      >
        <form className="mb-4 flex gap-2" onSubmit={search} role="search">
          <label htmlFor="asset-search" className="sr-only">
            Cari judul atau tag
          </label>
          <input
            id="asset-search"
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

        {!unitAllowed ? (
          <Forbidden message="Anda tidak memiliki akses untuk melihat aset di unit bisnis ini." />
        ) : list.loading ? (
          <LoadingState label="Memuat aset…" />
        ) : list.error ? (
          <ErrorBanner message={describeApiError(list.error)} />
        ) : list.items.length === 0 ? (
          <EmptyState>{query ? 'Tidak ada aset yang cocok dengan pencarian.' : 'Belum ada aset.'}</EmptyState>
        ) : (
          <>
            <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4" data-testid="asset-grid">
              {list.items.map((asset) => (
                <AssetCard key={asset.id} asset={asset} me={me} />
              ))}
            </ul>
            {list.loadMoreError ? (
              <div className="mt-3">
                <ErrorBanner message={describeApiError(list.loadMoreError)} />
              </div>
            ) : null}
            {list.nextCursor ? (
              <div className="mt-4 flex justify-center">
                <button
                  type="button"
                  className={buttonClass.secondary}
                  onClick={() => void list.loadMore()}
                  disabled={list.loadingMore}
                >
                  {list.loadingMore ? 'Memuat…' : 'Muat lagi'}
                </button>
              </div>
            ) : null}
          </>
        )}
      </Panel>
    </div>
  );
}
