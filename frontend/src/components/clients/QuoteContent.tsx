'use client';

import { label } from '@/lib/assetFormat';
import { formatDate, formatRupiah, LINE_UNIT_LABELS } from '@/lib/clientFormat';
import { visibleText } from '@/lib/safeText';
import type { QuoteVersion } from '@/lib/types';

function Text({ term, value }: { term: string; value: string | null }) {
  if (!value) {
    return null;
  }
  return (
    <div>
      <p className="text-xs font-medium uppercase tracking-wide text-slate-400">{term}</p>
      <p className="whitespace-pre-wrap break-words text-sm text-slate-100">{visibleText(value)}</p>
    </div>
  );
}

/**
 * What a quote version says, as stored: the lines with the prices copied from the rate card, the dates and the
 * free texts (untrusted, shown through `visibleText`). The PDF prints the same version.
 */
export function QuoteContent({ version }: { version: QuoteVersion }) {
  return (
    <div className="space-y-3">
      <div className="overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead className="text-xs uppercase tracking-wide text-slate-400">
            <tr>
              <th scope="col" className="py-1 pr-3">Item</th>
              <th scope="col" className="py-1 pr-3 text-right">Jumlah</th>
              <th scope="col" className="py-1 pr-3 text-right">Harga</th>
              <th scope="col" className="py-1 pr-3 text-right">Subtotal</th>
              <th scope="col" className="py-1">Revisi/video</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-white/5 text-slate-200">
            {version.lines.map((line) => (
              <tr key={line.position}>
                <td className="py-1 pr-3">
                  {visibleText(line.item_name)}
                  <span className="ml-1 font-mono text-xs text-slate-500">{visibleText(line.item_code)}</span>
                  {line.target_video ? <span className="ml-1 text-xs text-slate-400">{`untuk ${visibleText(line.target_video.code)}`}</span> : null}
                </td>
                <td className="py-1 pr-3 text-right tabular-nums">{line.quantity}</td>
                <td className="py-1 pr-3 text-right tabular-nums">
                  {formatRupiah(line.unit_price)} <span className="text-xs text-slate-500">{visibleText(label(LINE_UNIT_LABELS, line.unit))}</span>
                </td>
                <td className="py-1 pr-3 text-right tabular-nums">{formatRupiah(line.line_total)}</td>
                <td className="py-1">{line.revision_allowance === null ? '—' : `${line.revision_allowance}×`}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-sm text-slate-300">
        {`Tenggat pengiriman ${formatDate(version.delivery_due)} · berlaku sampai ${formatDate(version.valid_until)} · rate card versi ${version.rate_card_version_number}`}
      </p>
      <Text term="Lingkup pekerjaan" value={version.scope} />
      <Text term="Tidak termasuk" value={version.exclusions} />
      <Text term="Catatan untuk klien" value={version.client_note} />
    </div>
  );
}
