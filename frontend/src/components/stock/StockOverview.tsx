'use client';

import Link from 'next/link';

import { useApiResource } from '@/lib/hooks';
import { canReadStock, PERMISSIONS, stockUnitsWith } from '@/lib/permissions';
import { useMe } from '@/lib/session';
import type { StockSubmission } from '@/lib/types';

import { Forbidden, PageHeader, Panel } from '../ui';

const CARD = 'block rounded-xl border border-white/10 bg-slate-950/40 p-4 hover:border-violet-400/40 hover:bg-white/5';

const SUMMARY_LIMIT = 100;

type Page = { items: StockSubmission[]; next_cursor: string | null };

/** A count from one page of the queue; "100+" when more remain. */
function Count({ page, testId, matching }: { page: { data?: Page; error?: unknown; loading: boolean }; testId: string; matching?: (entry: StockSubmission) => boolean }) {
  const text = page.data
    ? `${(matching ? page.data.items.filter(matching) : page.data.items).length}${page.data.next_cursor ? '+' : ''}`
    : page.loading
      ? '…'
      : '—';
  return (
    <span className="text-2xl font-semibold text-white" data-testid={testId}>
      {text}
    </span>
  );
}

/** What waits in the readable units' queues: submissions to approve and accepted clips to take down. */
function SubmissionSummary() {
  const pending = useApiResource<Page>('/api/v1/stock/submissions', { status: 'READY_FOR_APPROVAL', limit: SUMMARY_LIMIT });
  const accepted = useApiResource<Page>('/api/v1/stock/submissions', { status: 'ACCEPTED', limit: SUMMARY_LIMIT });
  return (
    <div className="grid gap-4 md:grid-cols-2">
      <div className="rounded-xl border border-white/10 bg-slate-950/40 p-4">
        <p className="text-sm text-slate-400">Pengajuan menunggu persetujuan</p>
        <Count page={pending} testId="summary-pending" />
      </div>
      <div className="rounded-xl border border-white/10 bg-slate-950/40 p-4">
        <p className="text-sm text-slate-400">Klip yang harus diturunkan (hak pakai dicabut)</p>
        <Count page={accepted} testId="summary-takedown" matching={(entry) => entry.needs_takedown} />
      </div>
    </div>
  );
}

/**
 * The Stock Video home (DESIGN section 12): what waits in the submission queue, and the catalogue. Unmatched
 * royalty rows join this page with the royalties milestone.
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
            <Link href="/stock/submissions" className={CARD}>
              <p className="font-medium text-white">Pengajuan</p>
              <p className="mt-1 text-sm text-slate-400">Antrean persetujuan, paket file dan CSV, serta status di tiap marketplace.</p>
            </Link>
          </div>
        </Panel>
      ) : null}
      {canReadStock(me) ? (
        <Panel title="Perlu perhatian" titleId="stock-attention-heading">
          <SubmissionSummary />
        </Panel>
      ) : (
        <p className="text-sm text-slate-400">Akses Anda di Stock Video terbatas pada royalti.</p>
      )}
    </div>
  );
}
