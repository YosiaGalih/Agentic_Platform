import { qaMessage } from '@/lib/studioFormat';
import type { QaReport } from '@/lib/types';
import { visibleText } from '@/lib/safeText';

function secondsFromMs(ms: number | null | undefined): string {
  return ms === null || ms === undefined ? '—' : `${(ms / 1000).toLocaleString('id-ID', { maximumFractionDigits: 2 })} detik`;
}

/** A fraction such as "30/1" as frames per second. */
function fps(rate: string | null | undefined): string {
  const match = rate ? /^(\d+)\/(\d+)$/.exec(rate) : null;
  if (!match) {
    return rate ? visibleText(rate) : '—';
  }
  const value = Number(match[1]) / Number(match[2] || 1);
  return Number.isFinite(value) ? `${value.toLocaleString('id-ID', { maximumFractionDigits: 2 })} fps` : '—';
}

/**
 * The QA report of a render (docs/phase-2/DESIGN.md §8): failures and warnings are fixed codes shown in
 * words; measures are numbers. The worker checks the report again, but its strings are still shown only as
 * text.
 */
export function QaReportView({ report }: { report: QaReport }) {
  const failures = report.failures ?? [];
  const warnings = report.warnings ?? [];
  const format = report.format;
  const analysis = report.analysis;
  return (
    <div className="space-y-3 text-sm" data-testid="qa-report">
      {failures.length > 0 ? (
        <div>
          <p className="font-medium text-rose-200">Tidak lulus QA:</p>
          <ul className="mt-1 list-disc space-y-1 pl-5 text-rose-100" data-testid="qa-failures">
            {failures.map((code, index) => (
              <li key={`${code}-${index}`}>{qaMessage(code)}</li>
            ))}
          </ul>
        </div>
      ) : (
        <p className="text-emerald-200">Lulus semua pemeriksaan QA.</p>
      )}
      {warnings.length > 0 ? (
        <div>
          <p className="font-medium text-amber-200">Peringatan:</p>
          <ul className="mt-1 list-disc space-y-1 pl-5 text-amber-100" data-testid="qa-warnings">
            {warnings.map((code, index) => (
              <li key={`${code}-${index}`}>{qaMessage(code)}</li>
            ))}
          </ul>
        </div>
      ) : null}
      <dl className="grid gap-x-6 gap-y-1 text-xs text-slate-300 sm:grid-cols-2">
        <div className="flex justify-between gap-2">
          <dt className="text-slate-400">Durasi</dt>
          <dd>
            {secondsFromMs(report.duration_ms)} (rencana {secondsFromMs(report.expected_duration_ms)})
          </dd>
        </div>
        {format ? (
          <>
            <div className="flex justify-between gap-2">
              <dt className="text-slate-400">Resolusi</dt>
              <dd>{format.width && format.height ? `${format.width} × ${format.height}` : '—'}</dd>
            </div>
            <div className="flex justify-between gap-2">
              <dt className="text-slate-400">Frame rate</dt>
              <dd>{fps(format.frame_rate)}</dd>
            </div>
            <div className="flex justify-between gap-2">
              <dt className="text-slate-400">Video / audio</dt>
              <dd>
                {visibleText(format.video_codec ?? '—')} / {visibleText(format.audio_codec ?? 'tanpa audio')}
              </dd>
            </div>
          </>
        ) : null}
        {analysis ? (
          <>
            <div className="flex justify-between gap-2">
              <dt className="text-slate-400">Gambar hitam</dt>
              <dd>{secondsFromMs(analysis.black_ms)}</dd>
            </div>
            <div className="flex justify-between gap-2">
              <dt className="text-slate-400">Gambar diam</dt>
              <dd>
                {secondsFromMs(analysis.frozen_ms)} (shot diam {secondsFromMs(report.still_ms)})
              </dd>
            </div>
            <div className="flex justify-between gap-2">
              <dt className="text-slate-400">Kenyaringan</dt>
              <dd>{analysis.loudness_lufs.toLocaleString('id-ID', { maximumFractionDigits: 1 })} LUFS</dd>
            </div>
          </>
        ) : null}
      </dl>
    </div>
  );
}
