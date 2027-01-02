import Link from 'next/link';
import type { ReactNode } from 'react';

import { formatUsd } from '@/lib/agentFormat';
import { formatDate, formatMonth, formatRupiah } from '@/lib/clientFormat';
import { formatDateTime } from '@/lib/format';
import { formatChange, formatDays, lastDayOf, runningMonthNote } from '@/lib/insightFormat';
import { formatValue } from '@/lib/kopiFormat';
import { formatMoney } from '@/lib/royaltyFormat';
import type { InsightAiMonth, InsightClientMonth, InsightKopiMonth, InsightOverview, InsightRoyalty, InsightStockMonth } from '@/lib/types';

import { GrossProfitNote } from '../kopi/ReportParts';
import { Chip, Panel } from '../ui';

function Fact({ term, children }: { term: string; children: ReactNode }) {
  return (
    <div className="flex flex-wrap items-baseline justify-between gap-x-3">
      <dt className="text-xs text-slate-400">{term}</dt>
      <dd className="font-semibold tabular-nums text-white">{children}</dd>
    </div>
  );
}

const Facts = ({ children }: { children: ReactNode }) => <dl className="space-y-1">{children}</dl>;
const Note = ({ children }: { children: ReactNode }) => <p className="text-xs text-slate-400">{children}</p>;
const NoData = ({ children }: { children: ReactNode }) => <p className="text-slate-300">{children}</p>;

/** One unit: how it counts, its figures, until when they run, and the report they come from. */
function Column({
  name,
  title,
  basis,
  until,
  report,
  children,
}: {
  name: string;
  title: string;
  basis: string;
  until: string | null;
  report: { href: string; label: string };
  children: ReactNode;
}) {
  return (
    <Panel title={title} titleId={`insight-${name}`} data-testid={`column-${name}`} className="flex flex-col">
      <div className="flex-1 space-y-3 text-sm">
        <Note>{`Dasar: ${basis}`}</Note>
        {children}
      </div>
      <div className="mt-4 space-y-1 border-t border-white/10 pt-3 text-xs">
        {until ? <p className="text-slate-300">{until}</p> : null}
        <Link href={report.href} className="text-violet-300 hover:underline">
          {report.label}
        </Link>
      </div>
    </Panel>
  );
}

/** Net sales against the same dates of the month before: the only percentage on the page that compares months. */
function kopiChange({ previous, change_percent, running }: InsightKopiMonth): string | null {
  if (running) {
    return 'Hari pertama bulan ini masih berjalan, jadi belum dibandingkan.';
  }
  if (!previous) {
    return null;
  }
  const days = formatDays(previous.from, previous.to);
  return change_percent === null
    ? `Belum ada penjualan pada ${days} untuk dibandingkan.`
    : `${formatChange(change_percent)} dibanding ${days} (${formatValue(previous.net)})`;
}

function KopiFigures({ data }: { data: InsightKopiMonth }) {
  const change = kopiChange(data);
  return (
    <>
      {data.summary.order_count === 0 ? (
        <NoData>{`Belum ada data penjualan pada ${formatDays(data.from, data.to)}.`}</NoData>
      ) : (
        <>
          <Facts>
            <Fact term="Penjualan bersih">{formatValue(data.summary.net)}</Fact>
            <Fact term="Potongan platform">{formatValue(data.summary.platform_fee)}</Fact>
            <Fact term="HPP">{formatValue(data.summary.hpp)}</Fact>
            <Fact term="Laba kotor">{formatValue(data.summary.gross_profit)}</Fact>
          </Facts>
          <GrossProfitNote />
        </>
      )}
      {change ? <p className="text-slate-200">{change}</p> : null}
      {data.open_days > 0 ? (
        <p className="flex flex-wrap items-center gap-2 text-xs text-amber-200">
          <Chip tone="warning">Sementara</Chip>
          {`${data.open_days} hari belum ditutup, angkanya masih bisa berubah.`}
        </p>
      ) : null}
    </>
  );
}

function ClientFigures({ data, today }: { data: InsightClientMonth; today: string }) {
  const { current, previous } = data;
  const nothing = [current.cash_in, current.withholding, current.refunds].every((amount) => /^0*$/.test(amount));
  const warning = runningMonthNote(current.month, today);
  return (
    <>
      {nothing ? (
        <NoData>{`Belum ada data uang masuk pada ${formatMonth(current.month)}.`}</NoData>
      ) : (
        <Facts>
          <Fact term="Uang diterima">{formatRupiah(current.cash_in)}</Fact>
          <Fact term="Refund">{formatRupiah(current.refunds)}</Fact>
          <Fact term="Bersih">{formatRupiah(current.net)}</Fact>
          <Fact term="PPh 23 dipotong klien">{formatRupiah(current.withholding)}</Fact>
        </Facts>
      )}
      <p className="text-slate-200">{`${formatMonth(previous.month)}, sebulan penuh: ${formatRupiah(previous.net)}`}</p>
      {warning ? <Note>{warning}</Note> : null}
      <div className="rounded-lg border border-white/10 p-3">
        <Facts>
          <Fact term="Piutang hari ini">{formatRupiah(data.receivables)}</Fact>
        </Facts>
        <Note>
          {data.receivables_as_of.startsWith(current.month)
            ? `Posisi ${formatDate(data.receivables_as_of)}.`
            : `Posisi ${formatDate(data.receivables_as_of)}, bukan ${formatMonth(current.month)}.`}
        </Note>
      </div>
    </>
  );
}

/** Net royalties of one currency; a marketplace that reports no net amount has only the gross one. */
function royaltyText({ currency, net, gross }: InsightRoyalty): string {
  return net === null ? `${currency}: bersih tidak dilaporkan, kotor ${formatMoney(gross, currency)}` : formatMoney(net, currency);
}

function StockFigures({ data, month, today }: { data: InsightStockMonth; month: string; today: string }) {
  const warning = runningMonthNote(month, today);
  return (
    <>
      {data.current.length === 0 ? (
        <NoData>{`Belum ada data royalti untuk ${formatMonth(month)}.`}</NoData>
      ) : (
        <ul className="space-y-1" aria-label="Royalti bersih per mata uang">
          {data.current.map((row) => (
            <li key={row.currency} data-testid="royalty-row" className="flex flex-wrap items-baseline justify-between gap-x-3">
              <span className="font-semibold tabular-nums text-white">{royaltyText(row)}</span>
              <span className="text-xs text-slate-400">{`${row.units} unit`}</span>
            </li>
          ))}
        </ul>
      )}
      <p className="text-slate-200">
        {`${formatMonth(data.previous_month)}, sebulan penuh: ${data.previous.length === 0 ? 'belum ada royalti' : data.previous.map(royaltyText).join(' · ')}`}
      </p>
      {warning ? <Note>{warning}</Note> : null}
    </>
  );
}

function AiFigures({ data }: { data: InsightAiMonth }) {
  return (
    <>
      <Facts>
        <Fact term="Menjalankan agent">{formatUsd(data.runs_usd)}</Fact>
        <Fact term="Evaluasi">{formatUsd(data.evals_usd)}</Fact>
        <Fact term="Video otomatis">{formatUsd(data.videos_usd)}</Fact>
      </Facts>
      {data.drafts_used_percent === null ? (
        <NoData>{`Belum ada draf yang dinilai dalam ${data.drafts_days} hari terakhir.`}</NoData>
      ) : (
        <div>
          <Facts>
            <Fact term="Draf dipakai">{`${data.drafts_used_percent} %`}</Fact>
          </Facts>
          <Note>{`${data.drafts_used} dari ${data.drafts_rated} draf yang dinilai, ${data.drafts_days} hari terakhir, bukan per bulan.`}</Note>
        </div>
      )}
    </>
  );
}

/**
 * The month over the units, side by side and never added up: they count different things. `today` is the calendar
 * date in Jakarta, which decides whether the month still runs.
 */
export function UnitColumns({ data, today }: { data: InsightOverview; today: string }) {
  const { month, kopi, clients, stock, ai } = data;
  const lastDay = lastDayOf(month);
  const none = <NoData>{`Belum ada data untuk ${formatMonth(month)}.`}</NoData>;
  return (
    <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4" data-testid="insight-columns">
      <Column
        name="kopi"
        title="Kopi"
        basis="penjualan menurut tanggal usaha, setelah promo dan diskon"
        until={kopi ? `Data s.d. ${formatDate(kopi.to)}` : null}
        report={{ href: '/kopi/reports', label: 'Buka laporan Kopi' }}
      >
        {kopi ? <KopiFigures data={kopi} /> : none}
      </Column>
      <Column
        name="clients"
        title="Klien"
        basis="uang masuk yang sudah diverifikasi, dikurangi refund"
        until={clients ? `Data s.d. ${formatDate(clients.to)}` : null}
        report={{ href: '/clients/reports', label: 'Buka laporan klien' }}
      >
        {clients ? <ClientFigures data={clients} today={today} /> : none}
      </Column>
      <Column
        name="stock"
        title="Stock Video"
        basis="royalti bersih dari laporan marketplace yang sudah diposting, per mata uang"
        until={
          !stock
            ? null
            : stock.last_posted_at
              ? `Data s.d. impor terakhir, ${formatDateTime(stock.last_posted_at)}`
              : 'Belum ada laporan royalti yang diposting.'
        }
        report={{ href: '/stock/reports', label: 'Buka laporan royalti' }}
      >
        {stock ? <StockFigures data={stock} month={month} today={today} /> : none}
      </Column>
      <Column
        name="ai"
        title="AI"
        basis="biaya model AI untuk semua unit, dalam dolar"
        until={`Data s.d. ${formatDate(lastDay < today ? lastDay : today)}`}
        report={{ href: '/agents', label: 'Buka pemakaian AI' }}
      >
        <AiFigures data={ai} />
      </Column>
    </div>
  );
}
