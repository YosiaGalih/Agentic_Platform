'use client';

import Link from 'next/link';
import { useRef, useState, type FormEvent, type ReactNode } from 'react';

import { api, describeApiError, fieldErrorFor } from '@/lib/api';
import {
  ASSET_KIND_LABELS,
  ASSET_SOURCE_LABELS,
  ASSET_STATUS_LABELS,
  ASSET_STATUS_TONES,
  formatBytes,
  formatDuration,
  label,
  reasonMessage,
  tone,
  WARNING_MESSAGES,
} from '@/lib/assetFormat';
import { fieldErrorText } from '@/lib/fieldErrors';
import { formatDateTime } from '@/lib/format';
import { useFocusFirstInvalid, usePolledResource } from '@/lib/hooks';
import { openSignedUrl } from '@/lib/media';
import { businessUnitName, isStockUnit, PERMISSIONS } from '@/lib/permissions';
import { isUuid, visibleText } from '@/lib/safeText';
import { useMe, useSession } from '@/lib/session';
import type { Asset, SignedUrl } from '@/lib/types';

import {
  buttonClass,
  Chip,
  ErrorBanner,
  FieldHint,
  inputClass,
  labelClass,
  LoadingState,
  PageHeader,
  Panel,
  SuccessBanner,
  UntrustedText,
} from '../ui';
import { describeAssetError } from './assetErrors';
import { MakeStockItem } from '../stock/MakeStockItem';
import { MediaPreview } from './MediaPreview';
import { RightsPanel } from './RightsPanel';
import { useAssetForm } from './useAssetForm';

/** How often an asset the media worker is still scanning is refreshed. */
const POLL_MS = 3000;

function Fact({ term, children, testId }: { term: string; children: ReactNode; testId?: string }) {
  return (
    <div>
      <dt className="text-xs uppercase tracking-wide text-slate-400">{term}</dt>
      <dd className="mt-0.5 break-words text-slate-200" data-testid={testId}>
        {children}
      </dd>
    </div>
  );
}

/** The scan outcome and ingest warnings, in words. */
function StatusNotices({ asset }: { asset: Asset }) {
  const version = asset.latest_version;
  return (
    <div className="space-y-2" data-testid="asset-notices">
      {asset.status === 'PROCESSING' ? (
        <p role="status" className="rounded-lg border border-sky-400/30 bg-sky-500/10 px-4 py-3 text-sm text-sky-100">
          File sedang dipindai antivirus dan diperiksa di sandbox. Halaman ini diperbarui otomatis.
        </p>
      ) : null}
      {asset.status === 'QUARANTINED' ? (
        <ErrorBanner
          message={`File dikarantina: ${reasonMessage(version?.reason_code)} File tidak dapat diputar, diunduh atau dipakai.`}
        />
      ) : null}
      {asset.status === 'REJECTED' ? (
        <ErrorBanner message={`File ditolak: ${reasonMessage(version?.reason_code)} Upload ulang file yang benar.`} />
      ) : null}
      {asset.status === 'READY'
        ? (version?.warnings ?? []).map((warning) => (
            <p
              key={warning}
              className="rounded-lg border border-amber-400/30 bg-amber-500/10 px-4 py-3 text-sm text-amber-100"
              data-testid="asset-warning"
            >
              {label(WARNING_MESSAGES, warning)}
            </p>
          ))
        : null}
      {asset.archived_at ? (
        <p className="rounded-lg border border-white/10 bg-white/5 px-4 py-3 text-sm text-slate-300">
          Aset ini diarsipkan pada {formatDateTime(asset.archived_at)} dan tidak tampil di daftar aset.
        </p>
      ) : null}
    </div>
  );
}

function FileFacts({ asset }: { asset: Asset }) {
  const me = useMe();
  const version = asset.latest_version;
  const visual = asset.kind === 'VIDEO' || asset.kind === 'IMAGE' || asset.kind === 'RENDER_OUTPUT';
  const timed = asset.kind !== 'IMAGE';
  return (
    <dl className="grid gap-3 text-sm sm:grid-cols-2" data-testid="asset-facts">
      <Fact term="Jenis">{label(ASSET_KIND_LABELS, asset.kind)}</Fact>
      <Fact term="Asal">{label(ASSET_SOURCE_LABELS, asset.source)}</Fact>
      <Fact term="Unit bisnis">{businessUnitName(me, asset.business_unit_id)}</Fact>
      <Fact term="Nama file asli">{asset.original_filename ? visibleText(asset.original_filename) : '—'}</Fact>
      <Fact term="Format">{version?.mime_type ?? '—'}</Fact>
      <Fact term="Ukuran">{formatBytes(version?.size_bytes)}</Fact>
      {timed ? (
        <Fact term="Durasi" testId="fact-duration">
          {formatDuration(version?.duration_seconds)}
        </Fact>
      ) : null}
      {visual ? (
        <Fact term="Resolusi" testId="fact-resolution">
          {version?.display_width && version.display_height ? `${version.display_width} × ${version.display_height}` : '—'}
        </Fact>
      ) : null}
      {asset.kind === 'VIDEO' ? (
        <Fact term="Audio">{!version || version.has_audio === null ? '—' : version.has_audio ? 'Ada' : 'Tidak ada'}</Fact>
      ) : null}
      <Fact term="Versi file">{version ? `#${version.version_number}` : '—'}</Fact>
      <Fact term="Diunggah">{formatDateTime(asset.created_at)}</Fact>
      <Fact term="Selesai diproses">{formatDateTime(version?.processed_at)}</Fact>
      <div className="sm:col-span-2">
        <dt className="text-xs uppercase tracking-wide text-slate-400">Tag</dt>
        <dd className="mt-1 flex flex-wrap gap-1" data-testid="asset-tags">
          {asset.tags.length === 0 ? '—' : asset.tags.map((tag) => <Chip key={tag}>{visibleText(tag)}</Chip>)}
        </dd>
      </div>
      <div className="sm:col-span-2">
        <dt className="text-xs uppercase tracking-wide text-slate-400">Deskripsi</dt>
        <dd className="mt-1">{asset.description ? <UntrustedText text={asset.description} /> : '—'}</dd>
      </div>
    </dl>
  );
}

/** Asks for a signed original (audited, limited per hour) and lets the browser save it. */
function DownloadOriginal({ asset }: { asset: Asset }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [refused, setRefused] = useState(false);

  async function download() {
    setBusy(true);
    setError(undefined);
    setRefused(false);
    try {
      const signed = await api.post<SignedUrl>(`/api/v1/assets/${asset.id}/original-url`, { purpose: 'DOWNLOAD' });
      setRefused(!openSignedUrl(signed.url));
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mt-4 space-y-2 border-t border-white/10 pt-4">
      <button type="button" className={buttonClass.secondary} onClick={() => void download()} disabled={busy}>
        {busy ? 'Menyiapkan unduhan…' : 'Unduh file asli'}
      </button>
      <p className="text-xs text-slate-500">Setiap unduhan file asli tercatat di audit log dan dibatasi per jam.</p>
      {refused ? <ErrorBanner message="Tautan unduhan tidak valid. Muat ulang halaman lalu coba lagi." /> : null}
      {error ? <ErrorBanner message={describeAssetError(error)} /> : null}
    </div>
  );
}

function parseTags(value: string): string[] {
  return value
    .split(',')
    .map((tag) => tag.trim())
    .filter(Boolean);
}

interface MetadataValues {
  title: string;
  description: string;
  tags: string;
  licenseNote: string;
}

const METADATA_FIELDS = ['title', 'description', 'tags', 'licenseNote'] as const;

function metadataOf(asset: Asset): MetadataValues {
  return {
    title: asset.title,
    description: asset.description ?? '',
    tags: asset.tags.join(', '),
    licenseNote: asset.license_note ?? '',
  };
}

/**
 * The user's edits on top of a newer copy of the asset: the fields the user left alone take the newer
 * values. Null when a field the user changed was meanwhile changed to something else.
 */
function mergeMetadata(base: Asset, values: MetadataValues, newer: Asset): MetadataValues | null {
  const before = metadataOf(base);
  const after = metadataOf(newer);
  const merged = { ...after };
  for (const field of METADATA_FIELDS) {
    if (values[field] === before[field]) {
      continue;
    }
    if (after[field] !== before[field] && after[field] !== values[field]) {
      return null;
    }
    merged[field] = values[field];
  }
  return merged;
}

/** Sends only the fields that changed, with the version the user was looking at. */
function EditAssetForm({ asset, onSaved }: { asset: Asset; onSaved: (asset: Asset) => void }) {
  const form = useAssetForm(asset, metadataOf, mergeMetadata);
  const { base, values, stale } = form;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [unchanged, setUnchanged] = useState(false);
  const formRef = useRef<HTMLFormElement>(null);
  useFocusFirstInvalid(formRef, error);
  // Only confirmed rights are reset by a new license note (docs/phase-2/DESIGN.md §5.5).
  const resetsRights = asset.rights_status === 'CONFIRMED';
  const edit = (field: keyof MetadataValues) => (value: string) => {
    form.setValues((previous) => ({ ...previous, [field]: value }));
    setUnchanged(false);
  };

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (stale) {
      return;
    }
    const before = metadataOf(base);
    const changes: Record<string, unknown> = {};
    if (values.title !== before.title) changes.title = values.title;
    if (values.description !== before.description) {
      changes.description = values.description.trim() ? values.description : null;
    }
    if (values.tags !== before.tags) changes.tags = parseTags(values.tags);
    if (values.licenseNote !== before.licenseNote) {
      changes.license_note = values.licenseNote.trim() ? values.licenseNote : null;
    }
    setError(undefined);
    setUnchanged(Object.keys(changes).length === 0);
    if (Object.keys(changes).length === 0) {
      return;
    }
    setBusy(true);
    try {
      const updated = await api.patch<Asset>(`/api/v1/assets/${base.id}`, {
        expected_version: base.version,
        ...changes,
      });
      form.reset(updated);
      if (updated.version === base.version) {
        setUnchanged(true); // the API found nothing to change, e.g. only spaces or tag spelling differed
      } else {
        onSaved(updated);
      }
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  const errors = {
    title: fieldErrorText(fieldErrorFor(error, 'title')),
    description: fieldErrorText(fieldErrorFor(error, 'description')),
    tags: fieldErrorText(fieldErrorFor(error, 'tags')),
    license_note: fieldErrorText(fieldErrorFor(error, 'license_note')),
  };
  const atField = Object.values(errors).some(Boolean);
  return (
    <form ref={formRef} className="space-y-4" onSubmit={submit} noValidate data-testid="edit-asset">
      {stale ? (
        <div
          role="status"
          className="rounded-lg border border-amber-400/30 bg-amber-500/10 px-4 py-3 text-sm text-amber-100"
          data-testid="edit-asset-stale"
        >
          <p>
            Metadata aset ini baru saja diubah di tempat lain, termasuk kolom yang sedang Anda ubah. Muat versi
            terbaru sebelum menyimpan.
          </p>
          <button type="button" className={`${buttonClass.secondary} mt-2`} onClick={() => form.reset(asset)}>
            Buang perubahan saya dan muat versi terbaru
          </button>
        </div>
      ) : null}
      <div>
        <label htmlFor="asset-title" className={labelClass}>
          Judul
        </label>
        <input
          id="asset-title"
          className={inputClass}
          value={values.title}
          maxLength={200}
          onChange={(event) => edit('title')(event.target.value)}
          aria-invalid={errors.title ? true : undefined}
          aria-describedby={errors.title ? 'asset-title-error' : undefined}
        />
        <FieldHint id="asset-title-error" error={errors.title} />
      </div>
      <div>
        <label htmlFor="asset-description" className={labelClass}>
          Deskripsi
        </label>
        <textarea
          id="asset-description"
          className={`${inputClass} min-h-20`}
          value={values.description}
          maxLength={2000}
          onChange={(event) => edit('description')(event.target.value)}
          aria-invalid={errors.description ? true : undefined}
          aria-describedby={errors.description ? 'asset-description-error' : undefined}
        />
        <FieldHint id="asset-description-error" error={errors.description} />
      </div>
      <div>
        <label htmlFor="asset-tags" className={labelClass}>
          Tag
        </label>
        <input
          id="asset-tags"
          className={inputClass}
          value={values.tags}
          onChange={(event) => edit('tags')(event.target.value)}
          aria-invalid={errors.tags ? true : undefined}
          aria-describedby={errors.tags ? 'asset-tags-error' : 'asset-tags-hint'}
        />
        {errors.tags ? (
          <FieldHint id="asset-tags-error" error={errors.tags} />
        ) : (
          <p id="asset-tags-hint" className="mt-1 text-xs text-slate-500">
            Pisahkan dengan koma; maksimal 10 tag, masing-masing 40 karakter.
          </p>
        )}
      </div>
      <div>
        <label htmlFor="asset-license" className={labelClass}>
          Catatan lisensi
        </label>
        <textarea
          id="asset-license"
          className={`${inputClass} min-h-20`}
          value={values.licenseNote}
          maxLength={1000}
          onChange={(event) => edit('licenseNote')(event.target.value)}
          aria-invalid={errors.license_note ? true : undefined}
          aria-describedby={
            errors.license_note ? 'asset-license-error' : resetsRights ? 'asset-license-hint' : undefined
          }
        />
        {errors.license_note ? (
          <FieldHint id="asset-license-error" error={errors.license_note} />
        ) : resetsRights ? (
          <p id="asset-license-hint" className="mt-1 text-xs text-amber-200">
            Mengubah catatan lisensi mengembalikan hak pakai yang sudah dikonfirmasi menjadi “Belum dikonfirmasi”.
          </p>
        ) : null}
      </div>
      <div className="flex justify-end">
        <button type="submit" className={buttonClass.primary} disabled={busy || stale || !values.title.trim()}>
          {busy ? 'Menyimpan…' : 'Simpan perubahan'}
        </button>
      </div>
      {unchanged ? <p className="text-sm text-slate-400">Tidak ada perubahan untuk disimpan.</p> : null}
      {error && !atField ? <ErrorBanner message={describeAssetError(error)} /> : null}
    </form>
  );
}

function ArchiveForm({ asset, onSaved }: { asset: Asset; onSaved: (asset: Asset) => void }) {
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const formRef = useRef<HTMLFormElement>(null);
  useFocusFirstInvalid(formRef, error);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      onSaved(await api.post<Asset>(`/api/v1/assets/${asset.id}/archive`, { reason }));
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  const reasonError = fieldErrorText(fieldErrorFor(error, 'reason'));
  return (
    <form ref={formRef} className="space-y-3" onSubmit={submit} noValidate data-testid="archive-asset">
      <p className="text-sm text-slate-400">
        Aset yang diarsipkan tidak tampil di daftar aset. Filenya tidak dihapus, tetapi arsip belum dapat dibatalkan
        dari aplikasi.
      </p>
      <div>
        <label htmlFor="archive-reason" className={labelClass}>
          Alasan
        </label>
        <input
          id="archive-reason"
          className={inputClass}
          value={reason}
          maxLength={300}
          onChange={(event) => setReason(event.target.value)}
          aria-invalid={reasonError ? true : undefined}
          aria-describedby={reasonError ? 'archive-reason-error' : undefined}
        />
        <FieldHint id="archive-reason-error" error={reasonError} />
      </div>
      <div className="flex justify-end">
        <button type="submit" className={buttonClass.danger} disabled={busy || !reason.trim()}>
          {busy ? 'Mengarsipkan…' : 'Arsipkan aset'}
        </button>
      </div>
      {error && !reasonError ? <ErrorBanner message={describeApiError(error)} /> : null}
    </form>
  );
}

export function AssetDetailView({ assetId }: { assetId: string }) {
  const me = useMe();
  const { hasInBu } = useSession();
  const valid = isUuid(assetId);
  const resource = usePolledResource<Asset>(valid ? `/api/v1/assets/${assetId}` : null, undefined, POLL_MS, {
    keepPollingWhile: (loaded) => loaded.status === 'PROCESSING',
  });
  const [override, setOverride] = useState<Asset | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  // The newest of: the loaded asset, or the one returned by the last successful change (of this asset: the
  // page stays mounted when the address moves to another asset).
  const latest = override?.id === assetId ? override : null;
  const asset = latest && (!resource.data || latest.version >= resource.data.version) ? latest : resource.data;

  if (!valid) {
    return (
      <>
        <PageHeader title="Detail aset" />
        <ErrorBanner message="Data tidak ditemukan." />
      </>
    );
  }
  if (resource.loading && !asset) {
    return <LoadingState label="Memuat aset…" />;
  }
  if (!asset) {
    return (
      <>
        <PageHeader title="Detail aset" />
        <ErrorBanner message={describeApiError(resource.error)} />
      </>
    );
  }

  const unit = asset.business_unit_id;
  const upload = asset.kind !== 'RENDER_OUTPUT';
  const canDownload = upload && asset.status === 'READY' && hasInBu(PERMISSIONS.assetsDownloadOriginal, unit);
  const canEdit = hasInBu(PERMISSIONS.assetsUpload, unit);
  const canArchive = !asset.archived_at && hasInBu(PERMISSIONS.assetsArchive, unit);
  const changed = (message: string) => (updated: Asset) => {
    setOverride(updated);
    setSaved(message);
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title={visibleText(asset.title)}
        description={
          <>
            {businessUnitName(me, unit)} · diunggah oleh {visibleText(asset.created_by?.display_name ?? 'sistem')},{' '}
            {formatDateTime(asset.created_at)} · versi {asset.version}
          </>
        }
        actions={
          <div className="flex items-center gap-2">
            <Chip tone={tone(ASSET_STATUS_TONES, asset.status)}>
              <span data-testid="asset-status">{label(ASSET_STATUS_LABELS, asset.status)}</span>
            </Chip>
            <Link href="/assets" className={buttonClass.secondary}>
              Semua aset
            </Link>
          </div>
        }
      />

      <StatusNotices asset={asset} />
      {saved ? <SuccessBanner message={saved} /> : null}

      <div className="grid gap-4 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <Panel title="Pratinjau" titleId="asset-preview-heading">
          <MediaPreview
            key={`${asset.id}:${asset.latest_version?.id ?? 'none'}:${asset.status}`}
            asset={asset}
            canPlayOriginal={upload && hasInBu(PERMISSIONS.assetsDownloadOriginal, unit)}
          />
          {canDownload ? <DownloadOriginal asset={asset} /> : null}
          {asset.kind === 'VIDEO' &&
          asset.status === 'READY' &&
          !asset.archived_at &&
          asset.latest_version?.scan_status === 'CLEAN' &&
          isStockUnit(me, unit) ? (
            // A clean, active video of a STOCK_VIDEO unit can become a stock item (docs/phase-3/DESIGN.md §12).
            <div className="mt-4">
              <MakeStockItem assetVersionId={asset.latest_version.id} businessUnitId={unit} />
            </div>
          ) : null}
        </Panel>
        <Panel title="Detail file" titleId="asset-facts-heading">
          <FileFacts asset={asset} />
        </Panel>
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        <RightsPanel asset={asset} onSaved={changed('Keputusan hak pakai tersimpan.')} />
        {canEdit ? (
          <Panel title="Ubah metadata" titleId="asset-edit-heading">
            <EditAssetForm key={asset.id} asset={asset} onSaved={changed('Perubahan tersimpan.')} />
          </Panel>
        ) : null}
      </div>

      {canArchive ? (
        <Panel title="Arsipkan aset" titleId="asset-archive-heading">
          <ArchiveForm asset={asset} onSaved={changed('Aset diarsipkan.')} />
        </Panel>
      ) : null}
    </div>
  );
}
