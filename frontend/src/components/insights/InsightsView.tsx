'use client';

import { useId, useState } from 'react';

import { formatMonth, jakartaToday, monthsBefore } from '@/lib/clientFormat';
import { useApiResource } from '@/lib/hooks';
import { describeInsightError } from '@/lib/insightFormat';
import { PERMISSIONS } from '@/lib/permissions';
import { useSession } from '@/lib/session';
import type { InsightOverview, RecommendationList as Recommendations } from '@/lib/types';

import { ErrorBanner, Forbidden, inputClass, labelClass, LoadingState, PageHeader } from '../ui';
import { RecommendationList, RECOMMENDATIONS_PATH } from './RecommendationList';
import { RuleSettings } from './RuleSettings';
import { UnitColumns } from './UnitColumns';

const TITLE = 'Ringkasan & Rekomendasi';
/** How far back the month selector goes, the running month included. */
const MONTHS = 24;

/**
 * `/insights` (docs/phase-6/DESIGN.md section 5.3): what needs a person across the units, and the month of each unit
 * beside the others. Only the Owner holds `insights.read`; the API refuses everybody else.
 */
export function InsightsView() {
  const { hasGlobal } = useSession();
  const canRead = hasGlobal(PERMISSIONS.insightsRead);
  const canManage = hasGlobal(PERMISSIONS.insightsManage);
  const [today] = useState(() => jakartaToday());
  // Empty until the Owner picks one: the API then answers for the month that runs on its own clock.
  const [month, setMonth] = useState('');
  const monthId = useId();
  const recommendations = useApiResource<Recommendations>(canRead ? RECOMMENDATIONS_PATH : null, undefined, { keepPreviousData: true });
  const overview = useApiResource<InsightOverview>(canRead ? '/api/v1/insights/overview' : null, { month: month || undefined });

  if (!canRead) {
    return (
      <>
        <PageHeader title={TITLE} />
        <Forbidden message="Halaman ini berisi angka ketiga unit dan hanya terbuka bagi Owner." />
      </>
    );
  }
  const months = Array.from({ length: MONTHS }, (_, back) => monthsBefore(today.slice(0, 7), back));
  return (
    <div className="space-y-6">
      <PageHeader
        title={TITLE}
        description="Hal yang perlu dikerjakan, lalu angka ketiga unit berdampingan. Angkanya tidak dijumlahkan karena tiap unit menghitung hal yang berbeda."
      />
      <RecommendationList
        data={recommendations.data}
        error={recommendations.error}
        loading={recommendations.loading}
        canManage={canManage}
        onChanged={recommendations.reload}
      />
      <div className="max-w-48">
        <label htmlFor={monthId} className={labelClass}>
          Bulan
        </label>
        <select id={monthId} className={inputClass} value={month || months[0]} onChange={(event) => setMonth(event.target.value)}>
          {months.map((value) => (
            <option key={value} value={value}>
              {formatMonth(value)}
            </option>
          ))}
        </select>
      </div>
      {overview.error ? <ErrorBanner message={describeInsightError(overview.error)} /> : null}
      {overview.data ? <UnitColumns data={overview.data} today={today} /> : overview.loading ? <LoadingState label="Memuat ringkasan…" /> : null}
      <RuleSettings canManage={canManage} onChanged={recommendations.reload} />
    </div>
  );
}
