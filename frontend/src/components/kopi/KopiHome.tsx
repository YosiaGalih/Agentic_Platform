'use client';

import Link from 'next/link';

import { useApiResource } from '@/lib/hooks';
import { canKopi, PERMISSIONS } from '@/lib/permissions';
import { useMe } from '@/lib/session';
import type { KopiStockRow } from '@/lib/types';

import { Forbidden, PageHeader, Panel } from '../ui';
import { useKopiUnit } from './KopiUnit';

const ENTRIES: readonly { href: string; title: string; text: string; anyOf: readonly string[] }[] = [
  { href: '/kopi/products', title: 'Produk & Harga', text: 'Menu, resep dan harga per kanal.', anyOf: [PERMISSIONS.kopiCatalogRead] },
  { href: '/kopi/items', title: 'Bahan & Stok', text: 'Saldo, stok minimum dan kartu stok.', anyOf: [PERMISSIONS.kopiCatalogRead] },
  { href: '/kopi/receipts', title: 'Pembelian', text: 'Catat bahan yang dibeli dan biayanya.', anyOf: [PERMISSIONS.kopiInventoryRecord] },
  { href: '/kopi/production', title: 'Produksi', text: 'Catat batch sirup dan produk botol.', anyOf: [PERMISSIONS.kopiInventoryRecord] },
  { href: '/kopi/stock-counts', title: 'Stock Opname', text: 'Ajukan hitungan fisik; Finance menyetujui.', anyOf: [PERMISSIONS.kopiInventoryRecord, PERMISSIONS.kopiInventoryApprove] },
  { href: '/kopi/waste', title: 'Waste', text: 'Catat bahan yang terbuang beserta alasannya.', anyOf: [PERMISSIONS.kopiInventoryRecord] },
  { href: '/kopi/settings', title: 'Pengaturan Kopi', text: 'Jam ganti hari, kanal, promo, diskon, pemasok.', anyOf: [PERMISSIONS.kopiCatalogManage] },
];

/** The Kopi module's start page: the menus the user's role opens, and how many items need attention. */
export function KopiHome() {
  const me = useMe();
  const { unitId } = useKopiUnit(PERMISSIONS.kopiCatalogRead);
  const stock = useApiResource<{ items: KopiStockRow[] }>(unitId ? '/api/v1/kopi/stock' : null, { business_unit_id: unitId ?? undefined });
  if (!unitId) {
    return <Forbidden message="Modul KOPI BUKA TUTUP terbuka bagi peran yang dapat melihat katalognya." />;
  }
  const rows = stock.data?.items ?? [];
  const negative = rows.filter((row) => row.negative).length;
  const low = rows.filter((row) => row.below_min && !row.negative).length;
  return (
    <div className="space-y-6">
      <PageHeader title="KOPI BUKA TUTUP" description="Katalog, resep, stok dan produksi kedai. Kasir dan keuangan menyusul." />
      {stock.data ? (
        <Panel>
          <p className="text-sm text-slate-200" data-testid="kopi-stock-alerts">
            {negative === 0 && low === 0 ? 'Semua bahan di atas stok minimum.' : `${negative} barang bersaldo negatif · ${low} barang di bawah stok minimum.`}{' '}
            <Link className="text-violet-300 underline" href="/kopi/items">
              Lihat Bahan & Stok
            </Link>
          </p>
        </Panel>
      ) : null}
      <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {ENTRIES.filter((entry) => entry.anyOf.some((permission) => canKopi(me, permission, unitId))).map((entry) => (
          <li key={entry.href}>
            <Link href={entry.href} className="block rounded-xl border border-white/10 bg-slate-950/40 p-4 hover:border-violet-400/40 hover:bg-white/5">
              <p className="font-medium text-white">{entry.title}</p>
              <p className="mt-1 text-sm text-slate-400">{entry.text}</p>
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}
