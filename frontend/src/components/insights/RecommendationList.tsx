'use client';

import Link from 'next/link';
import { useEffect, useRef, useState, type ReactNode } from 'react';

import { api, ApiError } from '@/lib/api';
import { formatDateTime } from '@/lib/format';
import { describeInsightError, insightUnitLabel, LEVEL_TONES } from '@/lib/insightFormat';
import { internalHref, visibleText } from '@/lib/safeText';
import type { Recommendation, RecommendationList as Recommendations } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, LoadingState, Panel, SuccessBanner } from '../ui';
import { DismissDialog } from './DismissDialog';

export const RECOMMENDATIONS_PATH = '/api/v1/insights/recommendations';
const SHOWN_FIRST = 10;

/** One recommendation: how urgent, which unit, what it is, and the page where a person acts on it. */
export function RecommendationRow({ item, children }: { item: Recommendation; children?: ReactNode }) {
  const href = internalHref(item.link);
  const title = visibleText(item.title);
  return (
    <li className="flex flex-wrap items-start justify-between gap-3 py-3 text-sm" data-testid="recommendation">
      <div className="min-w-0 flex-1 basis-64">
        <p className="flex flex-wrap items-center gap-2">
          <Chip tone={LEVEL_TONES[item.level]}>{item.level}</Chip>
          <span className="text-xs text-slate-400">{insightUnitLabel(item.business_unit_code)}</span>
          {href ? (
            <Link href={href} className="font-medium text-violet-300 hover:underline">
              {title}
            </Link>
          ) : (
            <span className="font-medium text-white">{title}</span>
          )}
        </p>
        <p className="mt-1 break-words text-slate-300">{visibleText(item.detail)}</p>
      </div>
      {children}
    </li>
  );
}

const keyOf = (item: Recommendation) => `${item.rule}:${item.subject_id}`;

/**
 * What needs a person, the most urgent first. Opening one leads to the page where it is done; here it can only be put
 * off for seven days, or dismissed for 90 with a reason. Nothing is carried out from this list.
 */
export function RecommendationList({
  data,
  error,
  loading,
  canManage,
  onChanged,
}: {
  data: Recommendations | undefined;
  error: unknown;
  loading: boolean;
  canManage: boolean;
  onChanged: () => void;
}) {
  const [all, setAll] = useState(false);
  const [busy, setBusy] = useState(false);
  const [dismissing, setDismissing] = useState<Recommendation | null>(null);
  // An object, so the same sentence twice is still a new notice.
  const [notice, setNotice] = useState<{ text: string } | null>(null);
  const [failure, setFailure] = useState<unknown>(undefined);
  const banner = useRef<HTMLDivElement>(null);

  // The row and the button that was pressed are gone: focus goes to what became of them.
  useEffect(() => {
    if (notice) {
      banner.current?.focus();
    }
  }, [notice]);

  async function hide(item: Recommendation, body: { kind: 'SNOOZE' } | { kind: 'DISMISS'; reason: string }) {
    setNotice(null);
    setFailure(undefined);
    try {
      const { until } = await api.post<{ until: string }>(`${RECOMMENDATIONS_PATH}/dismiss`, {
        rule: item.rule,
        subject_id: item.subject_id,
        ...body,
      });
      const verb = body.kind === 'SNOOZE' ? 'ditunda' : 'diabaikan';
      setNotice({ text: `“${visibleText(item.title)}” ${verb} sampai ${formatDateTime(until)}.` });
    } catch (caught) {
      if (!(caught instanceof ApiError && caught.code === 'NOT_FOUND')) {
        throw caught;
      }
      setNotice({ text: describeInsightError(caught) });
    }
    setDismissing(null);
    onChanged();
  }

  async function snooze(item: Recommendation) {
    setBusy(true);
    try {
      await hide(item, { kind: 'SNOOZE' });
    } catch (caught) {
      setFailure(caught);
    } finally {
      setBusy(false);
    }
  }

  const items = data?.items ?? [];
  const shown = all ? items : items.slice(0, SHOWN_FIRST);
  return (
    <Panel title={data ? `Perlu dikerjakan (${items.length})` : 'Perlu dikerjakan'} titleId="recommendations-heading" className="space-y-3">
      {notice ? <SuccessBanner ref={banner} message={notice.text} /> : null}
      {failure ? <ErrorBanner message={describeInsightError(failure)} /> : null}
      {error ? <ErrorBanner message={describeInsightError(error)} /> : null}
      {!data ? (
        loading ? <LoadingState label="Memuat rekomendasi…" /> : null
      ) : items.length === 0 ? (
        <EmptyState>Tidak ada yang perlu dikerjakan saat ini.</EmptyState>
      ) : (
        <>
          <ul className="divide-y divide-white/5">
            {shown.map((item) => {
              const title = visibleText(item.title);
              return (
                <RecommendationRow key={keyOf(item)} item={item}>
                  {canManage ? (
                    <div className="flex shrink-0 gap-1">
                      <button
                        type="button"
                        className={buttonClass.ghost}
                        disabled={busy || loading}
                        aria-label={`Tunda 7 hari: ${title}`}
                        onClick={() => void snooze(item)}
                      >
                        Tunda 7 hari
                      </button>
                      <button
                        type="button"
                        className={buttonClass.ghost}
                        disabled={busy || loading}
                        aria-label={`Abaikan…: ${title}`}
                        onClick={() => setDismissing(item)}
                      >
                        Abaikan…
                      </button>
                    </div>
                  ) : null}
                </RecommendationRow>
              );
            })}
          </ul>
          {shown.length < items.length ? (
            <button type="button" className={buttonClass.secondary} onClick={() => setAll(true)}>
              {`Tampilkan ${items.length - shown.length} lainnya`}
            </button>
          ) : null}
          {data.truncated_unit_codes.map((code) => (
            <p key={code} className="text-xs text-amber-200">
              {`Unit ${insightUnitLabel(code)} punya lebih dari 50 hal; yang ditampilkan 50, yang paling mendesak dari setiap jenis.`}
            </p>
          ))}
        </>
      )}
      {dismissing ? (
        <DismissDialog
          item={dismissing}
          onCancel={() => setDismissing(null)}
          onConfirm={(reason) => hide(dismissing, { kind: 'DISMISS', reason })}
        />
      ) : null}
    </Panel>
  );
}
