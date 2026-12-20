'use client';

import { useState } from 'react';

import { api } from '@/lib/api';
import { label } from '@/lib/assetFormat';
import { formatDateTime } from '@/lib/format';
import { useApiResource } from '@/lib/hooks';
import { canManagePlatforms, PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import { describeStockError, PLATFORM_LABELS } from '@/lib/stockFormat';
import type { StockPlatform } from '@/lib/types';

import { StockUnitSelect, useStockUnit } from '../stock/StockUnit';
import { buttonClass, Chip, ErrorBanner, Forbidden, LoadingState, PageHeader, Panel } from '../ui';

function PlatformRow({
  platform,
  businessUnitId,
  canManage,
  onChanged,
}: {
  platform: StockPlatform;
  businessUnitId: string;
  canManage: boolean;
  onChanged: (platform: StockPlatform) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const name = visibleText(label(PLATFORM_LABELS, platform.platform_key));

  async function set(enabled: boolean) {
    setBusy(true);
    setError(undefined);
    try {
      onChanged(
        await api.put<StockPlatform>(`/api/v1/stock/platforms/${encodeURIComponent(platform.platform_key)}`, {
          business_unit_id: businessUnitId,
          enabled,
        }),
      );
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="space-y-2 rounded-xl border border-white/10 bg-slate-950/40 p-4" data-testid="platform-row" data-platform={platform.platform_key}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="font-medium text-white">{name}</p>
          <p className="text-xs text-slate-400">
            Aturan {visibleText(platform.rule_set_version)} · diverifikasi {visibleText(platform.verified_at)}
            {platform.updated_at
              ? ` · diubah ${visibleText(platform.updated_by?.display_name ?? 'sistem')}, ${formatDateTime(platform.updated_at)}`
              : ''}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Chip tone={platform.enabled ? 'success' : 'neutral'}>
            <span data-testid="platform-state">{platform.enabled ? 'Aktif' : 'Nonaktif'}</span>
          </Chip>
          {canManage ? (
            platform.enabled ? (
              <button type="button" className={buttonClass.secondary} onClick={() => void set(false)} disabled={busy}>
                {busy ? 'Menyimpan…' : 'Nonaktifkan'}
              </button>
            ) : (
              <button type="button" className={buttonClass.primary} onClick={() => void set(true)} disabled={busy || !platform.enableable}>
                {busy ? 'Menyimpan…' : 'Aktifkan'}
              </button>
            )
          ) : null}
        </div>
      </div>
      {!platform.enableable ? (
        <p className="text-xs text-amber-200">Daftar kategori resmi marketplace ini belum diverifikasi, jadi belum dapat diaktifkan.</p>
      ) : null}
      {platform.stale ? (
        <p className="text-xs text-amber-200" data-testid="platform-stale">
          Aturan diverifikasi lebih dari 180 hari lalu: periksa lagi halaman resmi marketplace sebelum mengajukan.
        </p>
      ) : null}
      {error ? <ErrorBanner message={describeStockError(error)} /> : null}
    </li>
  );
}

/**
 * Which marketplaces a STOCK_VIDEO unit offers clips to (DESIGN sections 6 and 9). Every marketplace starts
 * disabled; Owner and Administrator (`stock.platforms.manage`) enable or disable it.
 */
export function StockPlatforms() {
  const me = useMe();
  const { units, unitId, setUnitId } = useStockUnit(PERMISSIONS.stockRead);
  const list = useApiResource<{ items: StockPlatform[] }>(unitId ? '/api/v1/stock/platforms' : null, {
    business_unit_id: unitId ?? undefined,
  });
  const [changed, setChanged] = useState<Record<string, StockPlatform>>({});

  if (!unitId) {
    return (
      <>
        <PageHeader title="Marketplace Stock" />
        <Forbidden message="Anda belum memiliki akses Stock Video di unit bisnis mana pun." />
      </>
    );
  }
  const canManage = canManagePlatforms(me, unitId);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Marketplace Stock"
        description="Marketplace yang aktif dapat menerima pengajuan klip dari unit ini. Aturan tiap marketplace ditulis di kode dengan tanggal verifikasi terhadap halaman resminya."
        actions={<StockUnitSelect id="platform-unit" units={units} unitId={unitId} onChange={setUnitId} />}
      />
      <Panel title="Marketplace" titleId="platform-list-heading">
        {list.loading ? (
          <LoadingState label="Memuat marketplace…" />
        ) : !list.data ? (
          <ErrorBanner message={describeStockError(list.error)} />
        ) : (
          <ul className="space-y-3" data-testid="platform-list">
            {list.data.items.map((platform) => (
              <PlatformRow
                key={platform.platform_key}
                platform={changed[`${unitId}:${platform.platform_key}`] ?? platform}
                businessUnitId={unitId}
                canManage={canManage}
                onChanged={(updated) => setChanged((current) => ({ ...current, [`${unitId}:${updated.platform_key}`]: updated }))}
              />
            ))}
          </ul>
        )}
        {!canManage ? <p className="mt-3 text-xs text-slate-400">Hanya Owner dan Administrator yang dapat mengubah marketplace.</p> : null}
      </Panel>
    </div>
  );
}
