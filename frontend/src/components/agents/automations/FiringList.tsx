'use client';

import Link from 'next/link';
import { useState } from 'react';

import { formatUsd } from '@/lib/agentFormat';
import { describeAutomationError, firingLabel, firingReason, firingTone, periodLabel } from '@/lib/automationFormat';
import { formatDateTime } from '@/lib/format';
import { usePaginatedList } from '@/lib/hooks';
import type { AutomationFiring } from '@/lib/types';

import { LoadMore } from '../../clients/LoadMore';
import { buttonClass, Chip, ErrorBanner, LoadingState } from '../../ui';

/** How many the card holds (backend `LATEST`): fewer than this, and there is no older one to ask for. */
const LATEST = 10;
const FIRST_PAGE = { limit: 20 };

function details(firing: AutomationFiring): string {
  return [
    formatDateTime(firing.finished_at ?? firing.created_at),
    firing.recommendation_count === null ? null : `${firing.recommendation_count} rekomendasi`,
    firing.cost_usd === null ? null : formatUsd(firing.cost_usd),
  ]
    .filter((part) => part !== null)
    .join(' · ');
}

function FiringRow({ firing }: { firing: AutomationFiring }) {
  const reason = firing.status === 'SUCCEEDED' ? '' : firingReason(firing.reason_code);
  return (
    <li className="flex flex-wrap items-start justify-between gap-2 py-2 text-sm" data-testid="firing-row">
      <div className="min-w-0">
        <p className="text-slate-200">{periodLabel(firing.period_key)}</p>
        <p className="text-xs text-slate-400">{details(firing)}</p>
        {reason ? <p className="text-xs text-slate-400">{reason}</p> : null}
        {firing.task_id || firing.run_id ? (
          <p className="flex gap-3 text-xs">
            {firing.task_id ? (
              <Link href={`/tasks/${firing.task_id}`} className="text-violet-300 hover:underline">
                Buka tugas
              </Link>
            ) : null}
            {firing.run_id ? (
              <Link href={`/agents/runs/${firing.run_id}`} className="text-violet-300 hover:underline">
                Buka run
              </Link>
            ) : null}
          </p>
        ) : null}
      </div>
      <div className="flex flex-wrap gap-1">
        {firing.stage === 'TRIAL' ? <Chip>Uji coba</Chip> : null}
        <Chip tone={firingTone(firing.status)}>{firingLabel(firing.status)}</Chip>
      </div>
    </li>
  );
}

function Rows({ firings }: { firings: AutomationFiring[] }) {
  return (
    <ul className="divide-y divide-white/5">
      {firings.map((firing) => (
        <FiringRow key={firing.id} firing={firing} />
      ))}
    </ul>
  );
}

function WholeHistory({ automationKey }: { automationKey: string }) {
  const history = usePaginatedList<AutomationFiring>(`/api/v1/automations/${encodeURIComponent(automationKey)}/firings`, FIRST_PAGE);
  if (history.error) {
    return <ErrorBanner message={describeAutomationError(history.error)} />;
  }
  if (history.loading) {
    return <LoadingState label="Memuat riwayat…" />;
  }
  return (
    <>
      <Rows firings={history.items} />
      <LoadMore list={history} />
    </>
  );
}

/** The last results of an automation, and on demand all of them. */
export function FiringList({ automationKey, latest }: { automationKey: string; latest: AutomationFiring[] }) {
  const [whole, setWhole] = useState(false);
  if (latest.length === 0) {
    return <p className="text-sm text-slate-400">Belum pernah menyala.</p>;
  }
  if (whole) {
    return <WholeHistory automationKey={automationKey} />;
  }
  return (
    <>
      <Rows firings={latest} />
      {latest.length >= LATEST ? (
        <button type="button" className={buttonClass.ghost} onClick={() => setWhole(true)}>
          Riwayat lengkap
        </button>
      ) : null}
    </>
  );
}
