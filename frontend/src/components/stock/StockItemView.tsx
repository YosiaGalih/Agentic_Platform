'use client';

import Link from 'next/link';
import { useState } from 'react';

import { api } from '@/lib/api';
import { label } from '@/lib/assetFormat';
import { formatDateTime } from '@/lib/format';
import { useApiResource, usePaginatedList } from '@/lib/hooks';
import { businessUnitName, canEditStock, hasInBu, PERMISSIONS } from '@/lib/permissions';
import { isUuid, visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import { describeStockError, ITEM_STATUS_LABELS, ORIGIN_LABELS } from '@/lib/stockFormat';
import type { Asset, StockItemDetail, StockMetadataVersion } from '@/lib/types';

import { MediaPreview } from '../assets/MediaPreview';
import { buttonClass, Chip, ErrorBanner, LoadingState, PageHeader, Panel, SuccessBanner } from '../ui';
import { Checklist } from './Checklist';
import { ContentFactsForm } from './ContentFactsForm';
import { ItemFacts, RightsGate } from './ItemFacts';
import { ItemRoyalties } from './ItemRoyalties';
import { ItemSubmissions } from './ItemSubmissions';
import { ItemTask } from './ItemTask';
import { MetadataEditor } from './MetadataEditor';
import { MetadataVersions } from './MetadataVersions';
import { Timeline } from './Timeline';

const VERSION_QUERY = { limit: 50 };

/** A render plays from its project; everything else from the Asset Library, for those who may read assets there. */
function Preview({ item }: { item: StockItemDetail }) {
  const me = useMe();
  const unit = item.business_unit_id;
  const canReadAsset = item.origin !== 'RENDER' && hasInBu(me, PERMISSIONS.assetsRead, unit);
  const asset = useApiResource<Asset>(canReadAsset ? `/api/v1/assets/${item.asset_id}` : null);
  if (item.origin === 'RENDER') {
    return item.project_id ? (
      <Link href={`/studio/${item.project_id}`} className={buttonClass.secondary}>
        Putar di Creative Studio
      </Link>
    ) : null;
  }
  if (!canReadAsset) {
    return <p className="text-sm text-slate-400">Pratinjau membutuhkan izin membaca aset di unit bisnis ini.</p>;
  }
  if (asset.loading) {
    return <LoadingState label="Memuat pratinjau…" />;
  }
  if (!asset.data) {
    return <ErrorBanner message={describeStockError(asset.error)} />;
  }
  return (
    <div className="space-y-2">
      <MediaPreview asset={asset.data} canPlayOriginal={hasInBu(me, PERMISSIONS.assetsDownloadOriginal, unit)} />
      <Link href={`/assets/${item.asset_id}`} className={buttonClass.ghost}>
        Buka di Asset Library
      </Link>
    </div>
  );
}

function ArchiveItem({ item, onArchived }: { item: StockItemDetail; onArchived: (item: StockItemDetail) => void }) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);

  async function archive() {
    setBusy(true);
    setError(undefined);
    try {
      onArchived(await api.post<StockItemDetail>(`/api/v1/stock/items/${item.id}/archive`, { expected_version: item.version }));
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <div className="space-y-3">
      <p className="text-sm text-slate-300">
        Item yang diarsipkan tidak dapat diubah lagi dan tidak dapat diajukan ke marketplace. File asetnya tetap di Asset Library.
      </p>
      {confirming ? (
        <div className="flex flex-wrap gap-2">
          <button type="button" className={buttonClass.danger} onClick={() => void archive()} disabled={busy}>
            {busy ? 'Mengarsipkan…' : 'Ya, arsipkan item'}
          </button>
          <button type="button" className={buttonClass.secondary} onClick={() => setConfirming(false)} disabled={busy}>
            Batal
          </button>
        </div>
      ) : (
        <button type="button" className={buttonClass.secondary} onClick={() => setConfirming(true)}>
          Arsipkan item
        </button>
      )}
      {error ? <ErrorBanner message={describeStockError(error)} /> : null}
    </div>
  );
}

export function StockItemView({ itemId }: { itemId: string }) {
  const me = useMe();
  const valid = isUuid(itemId);
  const resource = useApiResource<StockItemDetail>(valid ? `/api/v1/stock/items/${itemId}` : null, undefined, {
    keepPreviousData: true,
  });
  const versions = usePaginatedList<StockMetadataVersion>(valid ? `/api/v1/stock/items/${itemId}/metadata-versions` : null, VERSION_QUERY);
  const [override, setOverride] = useState<StockItemDetail | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const latest = override?.id === itemId ? override : null;
  const item = latest && (!resource.data || latest.version >= resource.data.version) ? latest : resource.data;

  if (!valid) {
    return (
      <>
        <PageHeader title="Item stock" />
        <ErrorBanner message="Data tidak ditemukan." />
      </>
    );
  }
  if (resource.loading && !item) {
    return <LoadingState label="Memuat item…" />;
  }
  if (!item) {
    return (
      <>
        <PageHeader title="Item stock" />
        <ErrorBanner message={describeStockError(resource.error)} />
      </>
    );
  }

  const active = item.status === 'ACTIVE';
  const canEdit = active && canEditStock(me, item.business_unit_id);
  const current = versions.items.find((version) => version.current) ?? null;
  const changed = (message: string) => (updated: StockItemDetail) => {
    setOverride(updated);
    setSaved(message);
  };
  // A metadata version does not change the item's version: reload the item (and drop the kept copy) to read
  // its new current version and timeline.
  const metadataSaved = (message: string) => () => {
    setSaved(message);
    setOverride(null);
    versions.reload();
    resource.reload();
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title={`${visibleText(item.asset_title)} · v${item.asset_version_number}`}
        description={
          <>
            {businessUnitName(me, item.business_unit_id)} · {visibleText(label(ORIGIN_LABELS, item.origin))} · dibuat{' '}
            {visibleText(item.created_by.display_name)}, {formatDateTime(item.created_at)}
          </>
        }
        actions={
          <div className="flex items-center gap-2">
            <Chip tone={active ? 'info' : 'neutral'}>
              <span data-testid="item-status">{visibleText(label(ITEM_STATUS_LABELS, item.status))}</span>
            </Chip>
            {item.content.ai_generated ? <Chip tone="violet">AI</Chip> : null}
            <Link href="/stock/items" className={buttonClass.secondary}>
              Semua item
            </Link>
          </div>
        }
      />
      {saved ? <SuccessBanner message={saved} /> : null}
      {item.archived_at ? (
        <p className="rounded-lg border border-white/10 bg-white/5 px-4 py-3 text-sm text-slate-300">
          Diarsipkan {visibleText(item.archived_by?.display_name ?? 'sistem')}, {formatDateTime(item.archived_at)}.
        </p>
      ) : null}

      <RightsGate blocks={item.rights_blocks} />

      <div className="grid gap-4 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <Panel title="Pratinjau" titleId="item-preview-heading">
          <Preview item={item} />
        </Panel>
        <Panel title="Fakta teknis" titleId="item-technical-heading">
          <ItemFacts item={item} />
        </Panel>
      </div>

      <Panel title="Fakta konten" titleId="item-content-heading">
        <ContentFactsForm key={`${item.id}:${item.version}`} item={item} canEdit={canEdit} onSaved={changed('Fakta konten tersimpan.')} />
      </Panel>

      <div className="grid gap-4 xl:grid-cols-2">
        <Panel title="Metadata" titleId="item-metadata-heading">
          {canEdit ? (
            versions.loading ? (
              <LoadingState label="Memuat metadata…" />
            ) : (
              <MetadataEditor key={current?.id ?? 'new'} itemId={item.id} base={current} onSaved={metadataSaved('Versi metadata tersimpan.')} />
            )
          ) : (
            <p className="text-sm text-slate-400">
              {active ? 'Anda hanya dapat membaca metadata item ini.' : 'Item yang diarsipkan tidak dapat diubah.'}
            </p>
          )}
        </Panel>
        <Panel title="Checklist marketplace" titleId="item-checklist-heading">
          <Checklist key={`${item.id}:${item.updated_at}:${item.current_metadata_version_id ?? ''}`} itemId={item.id} />
        </Panel>
      </div>

      <Panel title="Pengajuan marketplace" titleId="item-submissions-heading">
        <ItemSubmissions item={item} canRequest={canEdit} onRequested={() => resource.reload()} />
      </Panel>

      {item.royalties !== null ? (
        <Panel title="Royalti" titleId="item-royalties-heading">
          <ItemRoyalties royalties={item.royalties} />
        </Panel>
      ) : null}

      <Panel title="Riwayat versi metadata" titleId="item-versions-heading">
        {versions.loading ? (
          <LoadingState label="Memuat versi…" />
        ) : versions.error ? (
          <ErrorBanner message={describeStockError(versions.error)} />
        ) : (
          <MetadataVersions versions={versions.items} canAdopt={canEdit} onAdopted={metadataSaved('Draf agent disimpan sebagai versi Anda.')} />
        )}
      </Panel>

      <Panel title="Task" titleId="item-task-heading">
        <ItemTask key={`${item.id}:${item.version}`} item={item} canEdit={canEdit} onSaved={changed('Task item tersimpan.')} />
      </Panel>

      <div className="grid gap-4 xl:grid-cols-2">
        <Panel title="Timeline" titleId="item-timeline-heading">
          <Timeline entries={item.timeline} />
        </Panel>
        {canEdit ? (
          <Panel title="Arsipkan item" titleId="item-archive-heading">
            <ArchiveItem item={item} onArchived={changed('Item diarsipkan.')} />
          </Panel>
        ) : null}
      </div>
    </div>
  );
}
