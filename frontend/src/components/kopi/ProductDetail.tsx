'use client';

import Link from 'next/link';
import { useState } from 'react';

import { useApiResource } from '@/lib/hooks';
import { describeKopiError, formatValue, labelOf, PRODUCT_KIND_LABELS, RECORD_STATUS_LABELS } from '@/lib/kopiFormat';
import { canKopi, PERMISSIONS } from '@/lib/permissions';
import { isUuid, visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { KopiChannel, KopiItem, KopiPrice, KopiProduct, KopiRecipe } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, Forbidden, LoadingState, PageHeader, Panel } from '../ui';
import { useKopiUnit } from './KopiUnit';
import { PriceEditor } from './PriceEditor';
import { ProductForm } from './ProductForm';
import { RecipeCost } from './RecipeCost';
import { RecipeEditor } from './RecipeEditor';

function newest(prices: readonly KopiPrice[]): KopiPrice | null {
  return prices.reduce<KopiPrice | null>((best, price) => (best === null || price.version_number > best.version_number ? price : best), null);
}

function CurrentPrice({ price, channels }: { price: KopiPrice | null; channels: readonly KopiChannel[] }) {
  if (!price) {
    return <EmptyState>Belum ada harga. Produk tanpa harga tidak dapat dijual.</EmptyState>;
  }
  const channelName = (id: string) => visibleText(channels.find((channel) => channel.id === id)?.name ?? 'kanal lain');
  return (
    <dl className="grid gap-2 text-sm sm:grid-cols-2" data-testid="kopi-current-price">
      <div>
        <dt className="text-slate-400">{`Harga dasar (versi ${price.version_number})`}</dt>
        <dd className="text-lg font-semibold tabular-nums text-white">{formatValue(price.base_price)}</dd>
      </div>
      {price.channel_prices.map((entry) => (
        <div key={entry.channel_id}>
          <dt className="text-slate-400">{`Harga ${channelName(entry.channel_id)}`}</dt>
          <dd className="tabular-nums text-slate-100">{formatValue(entry.price)}</dd>
        </div>
      ))}
      {price.option_add_ons.length > 0 ? (
        <div className="sm:col-span-2">
          <dt className="text-slate-400">Tambahan per pilihan</dt>
          <dd className="text-slate-200">{price.option_add_ons.map((entry) => `${visibleText(entry.option_code)} ${formatValue(entry.add_on)}`).join(' · ')}</dd>
        </div>
      ) : null}
    </dl>
  );
}

/**
 * One product: its prices for everyone with kopi.catalog.read, its recipe versions (the active one read-only,
 * the draft editable with kopi.catalog.manage), and the HPP per unit only with kopi.costs.read. A STOK product's
 * recipe is the production recipe of its finished-goods item, edited on that item's page.
 */
export function ProductDetail({ productId }: { productId: string }) {
  const me = useMe();
  const { unitId: anyUnit } = useKopiUnit(PERMISSIONS.kopiCatalogRead);
  const [editing, setEditing] = useState(false);
  const [pricing, setPricing] = useState(false);
  const valid = isUuid(productId);
  const products = useApiResource<{ items: KopiProduct[] }>(anyUnit && valid ? '/api/v1/kopi/products' : null);
  const product = products.data?.items.find((entry) => entry.id === productId) ?? null;
  const unitId = product?.business_unit_id ?? null;
  const recipes = useApiResource<{ items: KopiRecipe[] }>(product?.kind === 'RACIK' ? `/api/v1/kopi/products/${productId}/recipes` : null);
  const prices = useApiResource<{ items: KopiPrice[] }>(product ? `/api/v1/kopi/products/${productId}/prices` : null);
  const channels = useApiResource<{ items: KopiChannel[] }>(unitId ? '/api/v1/kopi/channels' : null, { business_unit_id: unitId ?? undefined, status: 'ACTIVE' });
  const items = useApiResource<{ items: KopiItem[] }>(unitId ? '/api/v1/kopi/items' : null, { business_unit_id: unitId ?? undefined });

  if (!anyUnit) {
    return <Forbidden message="Halaman produk terbuka bagi peran yang dapat melihat katalog KOPI BUKA TUTUP." />;
  }
  if (!valid) {
    return <EmptyState>Produk tidak ditemukan.</EmptyState>;
  }
  if (products.error) {
    return <ErrorBanner message={describeKopiError(products.error)} />;
  }
  if (!products.data) {
    return <LoadingState />;
  }
  if (!product) {
    return <EmptyState>Produk tidak ditemukan.</EmptyState>;
  }
  const manage = canKopi(me, PERMISSIONS.kopiCatalogManage, product.business_unit_id);
  const costs = canKopi(me, PERMISSIONS.kopiCostsRead, product.business_unit_id);
  const versions = [...(recipes.data?.items ?? [])].sort((a, b) => b.version_number - a.version_number);
  const active = versions.find((recipe) => recipe.status === 'ACTIVE') ?? null;
  const draft = versions.find((recipe) => recipe.status === 'DRAFT') ?? null;
  const itemList = items.data?.items ?? [];
  const channelList = channels.data?.items ?? [];
  const current = newest(prices.data?.items ?? []);
  const reloadAll = () => {
    recipes.reload();
    prices.reload();
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title={visibleText(product.name)}
        description={`${visibleText(product.code)} · ${labelOf(PRODUCT_KIND_LABELS, product.kind)}`}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Chip tone={product.status === 'ACTIVE' ? 'success' : 'neutral'}>{labelOf(RECORD_STATUS_LABELS, product.status)}</Chip>
            {manage && !editing ? (
              <button type="button" className={buttonClass.secondary} onClick={() => setEditing(true)}>
                Ubah produk
              </button>
            ) : null}
          </div>
        }
      />
      {editing ? (
        <Panel title="Ubah produk">
          <ProductForm
            businessUnitId={product.business_unit_id}
            product={product}
            onCancel={() => setEditing(false)}
            onSaved={() => {
              setEditing(false);
              products.reload();
            }}
          />
        </Panel>
      ) : null}
      <Panel
        title="Harga"
        actions={
          manage && !pricing ? (
            <button type="button" className={buttonClass.secondary} onClick={() => setPricing(true)}>
              Ubah harga
            </button>
          ) : null
        }
      >
        {prices.error ? <ErrorBanner message={describeKopiError(prices.error)} /> : null}
        {prices.data ? <CurrentPrice price={current} channels={channelList} /> : <LoadingState />}
        {pricing && prices.data && channels.data && (product.kind === 'STOK' || recipes.data) ? (
          <div className="mt-4 border-t border-white/10 pt-4">
            <PriceEditor
              key={`${current?.id ?? 'none'}:${versions.map((recipe) => `${recipe.id}.${recipe.version}`).join(',')}`}
              product={product}
              recipes={versions}
              channels={channelList}
              current={current}
              onPublished={() => {
                setPricing(false);
                prices.reload();
              }}
            />
          </div>
        ) : null}
      </Panel>
      {product.kind === 'STOK' ? (
        <Panel title="Resep">
          <p className="text-sm text-slate-300">
            Produk stok dibuat per batch di menu Produksi. Resep produksinya ada di barang jadinya
            {product.stock_item_id ? (
              <>
                {' '}
                <Link className="text-violet-300 underline" href={`/kopi/items/${product.stock_item_id}`}>
                  (buka barang jadi)
                </Link>
              </>
            ) : null}
            .
          </p>
        </Panel>
      ) : (
        <Panel title="Resep">
          {recipes.error ? <ErrorBanner message={describeKopiError(recipes.error)} /> : null}
          {!recipes.data || !items.data ? <LoadingState /> : null}
          {recipes.data && items.data ? (
            <div className="space-y-6">
              {active ? (
                <RecipeEditor
                  key={`${active.id}:${active.version}`}
                  recipe={active}
                  items={itemList}
                  canManage={manage && draft === null}
                  createPath={`/api/v1/kopi/products/${product.id}/recipes`}
                  onChanged={reloadAll}
                />
              ) : null}
              {draft ? (
                <RecipeEditor
                  key={`${draft.id}:${draft.version}`}
                  recipe={draft}
                  items={itemList}
                  canManage={manage}
                  createPath={`/api/v1/kopi/products/${product.id}/recipes`}
                  onChanged={reloadAll}
                />
              ) : null}
              {!active && !draft ? (
                manage ? (
                  <RecipeEditor recipe={null} items={itemList} canManage createPath={`/api/v1/kopi/products/${product.id}/recipes`} onChanged={reloadAll} />
                ) : (
                  <EmptyState>Belum ada resep aktif.</EmptyState>
                )
              ) : null}
              {versions.some((recipe) => recipe.status === 'RETIRED') ? (
                <p className="text-xs text-slate-500">{`Versi pensiun: ${versions
                  .filter((recipe) => recipe.status === 'RETIRED')
                  .map((recipe) => recipe.version_number)
                  .join(', ')}`}</p>
              ) : null}
            </div>
          ) : null}
        </Panel>
      )}
      {costs && product.kind === 'RACIK' && (active ?? draft) && items.data ? (
        <Panel title="HPP per unit">
          <RecipeCost key={(active ?? draft)?.id} recipeId={(active ?? draft)?.id ?? ''} items={itemList} />
        </Panel>
      ) : null}
    </div>
  );
}
