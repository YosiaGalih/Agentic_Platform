'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useId, useState } from 'react';

import { useApiResource } from '@/lib/hooks';
import { describeKopiError, labelOf, PRODUCT_KIND_LABELS, RECORD_STATUS_LABELS } from '@/lib/kopiFormat';
import { canKopi, PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { KopiProduct } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, Forbidden, LoadingState, PageHeader, Panel } from '../ui';
import { KopiUnitSelect, useKopiUnit } from './KopiUnit';
import { ProductForm } from './ProductForm';

/** Produk & Harga: the products of the unit in menu order; a product's page holds its recipe and prices. */
export function ProductList() {
  const me = useMe();
  const router = useRouter();
  const { units, unitId, setUnitId } = useKopiUnit(PERMISSIONS.kopiCatalogRead);
  const [creating, setCreating] = useState(false);
  const selectId = useId();
  const products = useApiResource<{ items: KopiProduct[] }>(unitId ? '/api/v1/kopi/products' : null, { business_unit_id: unitId ?? undefined });

  if (!unitId) {
    return <Forbidden message="Menu Produk & Harga terbuka bagi peran yang dapat melihat katalog KOPI BUKA TUTUP." />;
  }
  const mayCreate = canKopi(me, PERMISSIONS.kopiCatalogManage, unitId);
  const rows = [...(products.data?.items ?? [])].sort((a, b) => a.position - b.position || a.code.localeCompare(b.code));
  return (
    <div className="space-y-6">
      <PageHeader
        title="Produk & Harga"
        description="Produk racik dibuat per pesanan dari resepnya; produk stok dibuat per batch di menu Produksi."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <KopiUnitSelect id={selectId} units={units} unitId={unitId} onChange={setUnitId} />
            {mayCreate && !creating ? (
              <button type="button" className={buttonClass.primary} onClick={() => setCreating(true)}>
                Produk baru
              </button>
            ) : null}
          </div>
        }
      />
      {creating ? (
        <Panel title="Produk baru">
          <ProductForm businessUnitId={unitId} onCancel={() => setCreating(false)} onSaved={(product) => router.push(`/kopi/products/${product.id}`)} />
        </Panel>
      ) : null}
      {products.error ? <ErrorBanner message={describeKopiError(products.error)} /> : null}
      {products.loading && !products.data ? <LoadingState /> : null}
      {products.data && rows.length === 0 ? <EmptyState>Belum ada produk.</EmptyState> : null}
      {rows.length > 0 ? (
        <ul className="space-y-2">
          {rows.map((product) => (
            <li key={product.id} data-testid="kopi-product-row" data-product-id={product.id}>
              <Link
                href={`/kopi/products/${product.id}`}
                className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/10 bg-slate-950/40 px-4 py-3 hover:border-violet-400/40 hover:bg-white/5"
              >
                <div className="min-w-0">
                  <p className="truncate font-medium text-white">{visibleText(product.name)}</p>
                  <p className="mt-1 text-xs text-slate-400">{`${visibleText(product.code)} · ${labelOf(PRODUCT_KIND_LABELS, product.kind)}`}</p>
                </div>
                <Chip tone={product.status === 'ACTIVE' ? 'success' : 'neutral'}>{labelOf(RECORD_STATUS_LABELS, product.status)}</Chip>
              </Link>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
