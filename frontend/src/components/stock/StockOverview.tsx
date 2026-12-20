'use client';

import Link from 'next/link';

import { canReadStock, PERMISSIONS, stockUnitsWith } from '@/lib/permissions';
import { useMe } from '@/lib/session';

import { Forbidden, PageHeader, Panel } from '../ui';

const CARD = 'block rounded-xl border border-white/10 bg-slate-950/40 p-4 hover:border-violet-400/40 hover:bg-white/5';

/**
 * The Stock Video home (DESIGN section 12). The queues of submissions waiting for approval, clips to take
 * down and unmatched royalty rows join this page with the submissions and royalties milestones.
 */
export function StockOverview() {
  const me = useMe();
  const readable = stockUnitsWith(me, PERMISSIONS.stockRead).length > 0;
  const royalties = stockUnitsWith(me, PERMISSIONS.stockRoyaltiesRead).length > 0;

  if (!readable && !royalties) {
    return (
      <>
        <PageHeader title="Stock Video Business" />
        <Forbidden message="Anda belum memiliki akses Stock Video di unit bisnis mana pun." />
      </>
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Stock Video Business"
        description="Dari ide ke marketplace: catat ide, jadikan video yang haknya jelas sebagai item, isi fakta konten dan metadata, lalu periksa checklist tiap marketplace sebelum mengajukan."
      />
      {canReadStock(me) ? (
        <Panel title="Katalog" titleId="stock-catalogue-heading">
          <div className="grid gap-4 md:grid-cols-2">
            <Link href="/stock/ideas" className={CARD}>
              <p className="font-medium text-white">Ide</p>
              <p className="mt-1 text-sm text-slate-400">Backlog ide klip, termasuk usulan agent yang menunggu keputusan.</p>
            </Link>
            <Link href="/stock/items" className={CARD}>
              <p className="font-medium text-white">Katalog item</p>
              <p className="mt-1 text-sm text-slate-400">Klip yang siap ditawarkan: fakta konten, metadata, dan checklist per marketplace.</p>
            </Link>
          </div>
        </Panel>
      ) : (
        <p className="text-sm text-slate-400">Akses Anda di Stock Video terbatas pada royalti.</p>
      )}
    </div>
  );
}
