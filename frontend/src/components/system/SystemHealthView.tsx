'use client';

import { describeApiError } from '@/lib/api';
import { formatDateTime } from '@/lib/format';
import { usePolledResource } from '@/lib/hooks';
import { hasGlobal, PERMISSIONS } from '@/lib/permissions';
import { useMe } from '@/lib/session';
import { HEALTH_PATH, HEALTH_POLL_MS, healthSentence, LEVEL_CHIPS, SYSTEM_GROUPS } from '@/lib/systemFormat';
import type { SystemCheck, SystemHealth } from '@/lib/types';

import { buttonClass, Chip, ErrorBanner, Forbidden, LoadingState, PageHeader, Panel } from '../ui';

function Check({ check }: { check: SystemCheck }) {
  const chip = LEVEL_CHIPS[check.level];
  return (
    <li className="py-3 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-medium text-white">{check.title}</h3>
        <Chip tone={chip.tone}>{chip.label}</Chip>
      </div>
      <p className="mt-1 text-sm text-slate-300">{check.summary}</p>
      {check.action ? (
        <p className="mt-1 text-sm text-slate-400">
          <span className="font-medium text-slate-200">Yang perlu dilakukan: </span>
          {check.action}
        </p>
      ) : null}
    </li>
  );
}

function Health() {
  const { data, error, reload } = usePolledResource<SystemHealth>(HEALTH_PATH, undefined, HEALTH_POLL_MS);
  if (!data) {
    return error ? <ErrorBanner message={describeApiError(error)} /> : <LoadingState label="Memeriksa…" />;
  }
  const at = formatDateTime(data.checked_at);
  return (
    <div className="space-y-4">
      {error ? <ErrorBanner message={`${describeApiError(error)} Yang tampil di bawah adalah keadaan pada ${at}.`} /> : null}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div role="status">
          {error ? null : <p className="font-medium text-white">{healthSentence(data)}</p>}
          <p className="text-sm text-slate-400">Diperiksa {at}</p>
        </div>
        <button type="button" className={buttonClass.secondary} onClick={reload}>
          Periksa lagi
        </button>
      </div>
      <div className="grid items-start gap-4 xl:grid-cols-2">
        {SYSTEM_GROUPS.map((group) => {
          const checks = data.checks.filter((check) => check.group === group.key);
          return checks.length > 0 ? (
            <Panel key={group.key} title={group.label} titleId={`system-${group.key.toLowerCase()}`}>
              <ul className="divide-y divide-white/10">
                {checks.map((check) => (
                  <Check key={check.key} check={check} />
                ))}
              </ul>
            </Panel>
          ) : null;
        })}
      </div>
    </div>
  );
}

/** What runs, what waits and when the last backup was made (docs/phase-10/DESIGN.md section 5). Nothing is changed here. */
export function SystemHealthView() {
  const me = useMe();
  return (
    <div className="space-y-6">
      <PageHeader
        title="Kesehatan Sistem"
        description="Apa yang menyala, apa yang menunggu, dan kapan cadangan terakhir dibuat. Diperiksa sendiri tiap menit selama halaman ini terbuka."
      />
      {hasGlobal(me, PERMISSIONS.systemHealthRead) ? <Health /> : <Forbidden />}
    </div>
  );
}
