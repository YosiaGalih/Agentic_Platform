'use client';

import Link from 'next/link';
import { useState } from 'react';

import { useApiResource } from '@/lib/hooks';
import { canReadStock, PERMISSIONS, stockUnitsWith } from '@/lib/permissions';
import { defaultReportRange } from '@/lib/royaltyFormat';
import { useMe } from '@/lib/session';
import type { MeBusinessUnit, RoyaltyImport, StockReport, StockSubmission } from '@/lib/types';

import { Forbidden, PageHeader, Panel } from '../ui';

const CARD = 'block rounded-xl border border-white/10 bg-slate-950/40 p-4 hover:border-violet-400/40 hover:bg-white/5';

const SUMMARY_LIMIT = 100;

type Page = { items: StockSubmission[]; next_cursor: string | null };

type PageResource = { data?: Page; error?: unknown; loading: boolean };

/** A count over pages of the queue; "100+" when one of them has more. */
function Count({ pages, testId, matching }: { pages: PageResource[]; testId: string; matching?: (entry: StockSubmission) => boolean }) {
  const loaded = pages.every((page) => page.data);
  let text = '—';
  if (loaded) {
    const items = pages.flatMap((page) => page.data?.items ?? []);
    const more = pages.some((page) => page.data?.next_cursor);
    text = `${(matching ? items.filter(matching) : items).length}${more ? '+' : ''}`;
  } else if (pages.some((page) => page.loading)) {
    text = '…';
  }
  return (
    <span className="text-2xl font-semibold text-white" data-testid={testId}>
      {text}
    </span>
  );
}

/**
 * What waits in the readable units' queues: submissions to approve, and clips whose rights were revoked while
 * the marketplace has them (sent, under review or accepted) and must be cancelled or taken down.
 */
function SubmissionSummary() {
  const pending = useApiResource<Page>('/api/v1/stock/submissions', { status: 'READY_FOR_APPROVAL', limit: SUMMARY_LIMIT });
  const submitted = useApiResource<Page>('/api/v1/stock/submissions', { status: 'SUBMITTED', limit: SUMMARY_LIMIT });
  const reviewing = useApiResource<Page>('/api/v1/stock/submissions', { status: 'UNDER_REVIEW', limit: SUMMARY_LIMIT });
  const accepted = useApiResource<Page>('/api/v1/stock/submissions', { status: 'ACCEPTED', limit: SUMMARY_LIMIT });
  return (
    <div className="grid gap-4 md:grid-cols-2">
      <div className="rounded-xl border border-white/10 bg-slate-950/40 p-4">
        <p className="text-sm text-slate-400">Pengajuan menunggu persetujuan</p>
        <Count pages={[pending]} testId="summary-pending" />
      </div>
      <div className="rounded-xl border border-white/10 bg-slate-950/40 p-4">
        <p className="text-sm text-slate-400">Klip yang harus dibatalkan atau diturunkan (hak pakai dicabut)</p>
        <Count pages={[submitted, reviewing, accepted]} testId="summary-takedown" matching={(entry) => entry.needs_takedown} />
      </div>
    </div>
  );
}

type ImportPage = { items: RoyaltyImport[]; next_cursor: string | null };

function Figure({ testId, text }: { testId: string; text: string }) {
  return (
    <span className="text-2xl font-semibold text-white" data-testid={testId}>
      {text}
    </span>
  );
}

/**
 * One unit's royalty work: imports waiting for an approver, and posted lines of the last twelve months that no
 * accepted submission claims yet. The second figure is the report's unmatched group (key null) summed over
 * currencies; there is no unit-wide line list, and the report counts only posted, not voided, imports.
 */
function RoyaltySummary({ unit, named }: { unit: MeBusinessUnit; named: boolean }) {
  const [range] = useState(() => defaultReportRange(new Date()));
  const pending = useApiResource<ImportPage>('/api/v1/stock/royalties/imports', {
    business_unit_id: unit.id,
    status: 'PENDING_APPROVAL',
    limit: SUMMARY_LIMIT,
  });
  const report = useApiResource<StockReport>('/api/v1/stock/reports/performance', {
    business_unit_id: unit.id,
    group_by: 'item',
    from: range.from,
    to: range.to,
  });
  const pendingText = pending.data
    ? `${pending.data.items.length}${pending.data.next_cursor ? '+' : ''}`
    : pending.loading
      ? '…'
      : '—';
  const unmatchedText = report.data
    ? String(report.data.rows.filter((row) => row.key === null).reduce((sum, row) => sum + row.lines, 0))
    : report.loading
      ? '…'
      : '—';
  return (
    <div className="space-y-2">
      {named ? <p className="text-sm font-medium text-slate-200">{unit.name}</p> : null}
      <div className="grid gap-4 md:grid-cols-2">
        <div className="rounded-xl border border-white/10 bg-slate-950/40 p-4">
          <p className="text-sm text-slate-400">Impor royalti menunggu persetujuan posting</p>
          <Figure testId="summary-royalty-pending" text={pendingText} />
        </div>
        <div className="rounded-xl border border-white/10 bg-slate-950/40 p-4">
          <p className="text-sm text-slate-400">Baris royalti terposting yang belum dicocokkan (12 bulan terakhir)</p>
          <Figure testId="summary-unmatched" text={unmatchedText} />
        </div>
      </div>
    </div>
  );
}

/**
 * The Stock Video home (DESIGN section 12): what waits in the submission queue, the catalogue, and for royalty
 * readers the imports to approve and the posted lines still unmatched.
 */
export function StockOverview() {
  const me = useMe();
  const readable = stockUnitsWith(me, PERMISSIONS.stockRead).length > 0;
  const royaltyUnits = stockUnitsWith(me, PERMISSIONS.stockRoyaltiesRead);
  const royalties = royaltyUnits.length > 0;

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
            <Link href="/stock/videos" className={CARD}>
              <p className="font-medium text-white">Video Otomatis</p>
              <p className="mt-1 text-sm text-slate-400">Tulis naskah, AI menggambarnya menjadi video; perbaiki dengan satu kalimat sampai pas.</p>
            </Link>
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
      {royalties ? (
        <Panel title="Royalti" titleId="stock-royalty-heading">
          <div className="space-y-4">
            <div className="grid gap-4 md:grid-cols-2">
              <Link href="/stock/royalties" className={CARD}>
                <p className="font-medium text-white">Impor royalti</p>
                <p className="mt-1 text-sm text-slate-400">Laporan penjualan marketplace: pratinjau, posting dengan persetujuan, void, dan pencocokan baris.</p>
              </Link>
              <Link href="/stock/reports" className={CARD}>
                <p className="font-medium text-white">Laporan performa</p>
                <p className="mt-1 text-sm text-slate-400">Royalti terposting per bulan, marketplace, item atau kategori, dengan ekspor CSV.</p>
              </Link>
            </div>
            {royaltyUnits.map((unit) => (
              <RoyaltySummary key={unit.id} unit={unit} named={royaltyUnits.length > 1} />
            ))}
          </div>
        </Panel>
      ) : null}
    </div>
  );
}
