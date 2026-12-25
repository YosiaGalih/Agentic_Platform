'use client';

import Link from 'next/link';

import { label } from '@/lib/assetFormat';
import { formatDate, formatRupiah, QUOTE_KIND_LABELS, QUOTE_STATUS_LABELS, QUOTE_STATUS_TONES, quoteNumberText } from '@/lib/clientFormat';
import { visibleText } from '@/lib/safeText';
import type { QuoteSummary } from '@/lib/types';

import { Chip } from '../ui';

/** Quotes as rows linking to their page; the status shown is the API's `display_status` (EXPIRED included). */
export function QuoteRows({ quotes, showClient = true }: { quotes: QuoteSummary[]; showClient?: boolean }) {
  return (
    <ul className="space-y-2">
      {quotes.map((quote) => (
        <li key={quote.id} data-testid="quote-row" data-quote-id={quote.id}>
          <Link
            href={`/clients/quotes/${quote.id}`}
            className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/10 bg-slate-950/40 px-4 py-3 hover:border-violet-400/40 hover:bg-white/5"
          >
            <div className="min-w-0">
              <p className="truncate font-medium text-white">
                {quoteNumberText(quote.number)} · v{quote.version_no} · {visibleText(quote.title)}
              </p>
              <p className="mt-1 text-xs text-slate-400">
                {showClient ? `${visibleText(quote.client.display_name)} · ` : ''}
                {label(QUOTE_KIND_LABELS, quote.kind)}
                {quote.project ? ` · proyek ${visibleText(quote.project.code)}` : ''} · berlaku sampai {formatDate(quote.valid_until)}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-medium text-slate-100">{formatRupiah(quote.total)}</span>
              <Chip tone={QUOTE_STATUS_TONES[quote.display_status] ?? 'neutral'}>
                {visibleText(label(QUOTE_STATUS_LABELS, quote.display_status))}
              </Chip>
            </div>
          </Link>
        </li>
      ))}
    </ul>
  );
}
