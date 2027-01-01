'use client';

import Link from 'next/link';
import { useState } from 'react';

import { describeApiError } from '@/lib/api';
import { useBusinessUnit } from '@/lib/businessUnit';
import { formatDateTime, formatFullDate, greetingFor, TASK_STATUS_LABELS, TASK_STATUS_TONES } from '@/lib/format';
import { useApiResource, usePolledResource } from '@/lib/hooks';
import { openPaths } from '@/lib/nav';
import { businessUnitName, PERMISSIONS, publishingUnitsWith } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe, useSession } from '@/lib/session';
import {
  TASK_STATUSES,
  type ClientCards,
  type OfficeOverview,
  type OfficeOverviewUnit,
  type Page,
  type Task,
} from '@/lib/types';

import {
  buttonClass,
  Chip,
  EmptyState,
  ErrorBanner,
  Forbidden,
  LoadingState,
  Panel,
  UpdatedStamp,
} from '../ui';
import { TopRecommendations } from '../insights/TopRecommendations';
import { KopiCardList } from '../kopi/KopiCards';
import { MarketingCardList } from '../marketing/MarketingCards';
import { SystemAlarm } from '../system/SystemAlarm';
import { ActivityFeed } from './ActivityFeed';
import { OfficeFloor } from './OfficeFloor';

const OVERVIEW_POLL_MS = 10_000;
const NEW_POST = '/marketing/posts/new';

/** Shortcuts of the blueprint (docs/END_TO_END_DESIGN.md) */
const QUICK_ACTIONS: ReadonlyArray<{ label: string; href: string }> = [
  { label: 'Buat Motion Graphic', href: '/stock/videos' },
  { label: 'Buat Video Promosi Produk', href: '/studio' },
  { label: 'Buat Client Project', href: '/clients/projects' },
  { label: 'Siapkan Stock Submission', href: '/stock/items' },
  { label: 'Buat Draft Konten Sosial', href: NEW_POST },
  { label: 'Lihat Pesanan', href: '/kopi/orders' },
  { label: 'Lihat Keuangan', href: '/finance' },
];

// Each count is null when the viewer may not see it (the API decides); a null count is not shown.
const CLIENT_CARDS: ReadonlyArray<{ key: keyof ClientCards; label: string; href: string }> = [
  { key: 'quotes_pending_approval', label: 'Penawaran menunggu persetujuan', href: '/clients/quotes' },
  { key: 'payments_pending_verification', label: 'Pembayaran menunggu verifikasi', href: '/clients/payments' },
  { key: 'refunds_pending_approval', label: 'Refund menunggu persetujuan', href: '/clients/refunds' },
  { key: 'withholding_refs_missing', label: 'Bukti potong PPh 23 belum dicatat', href: '/clients/payments' },
  { key: 'receivables_overdue', label: 'Invoice lewat jatuh tempo', href: '/clients/reports' },
  { key: 'milestones_overdue', label: 'Milestone lewat tenggat', href: '/clients/projects' },
];

function ClientCardList({ unit }: { unit: OfficeOverviewUnit }) {
  const cards = unit.client_cards;
  if (!cards) return null;
  const shown = CLIENT_CARDS.filter((card) => cards[card.key] !== null && cards[card.key] !== undefined);
  if (shown.length === 0) return null;
  return (
    <ul className="mt-4 grid gap-2 sm:grid-cols-2" aria-label={`Layanan klien ${unit.name}`}>
      {shown.map((card) => (
        <li key={card.key}>
          <Link
            href={card.href}
            data-testid="client-card"
            className="flex items-center justify-between gap-3 rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-slate-200 hover:bg-white/10 focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-400"
          >
            <span>{card.label}</span>
            <span className="text-lg font-semibold text-white">{cards[card.key]}</span>
          </Link>
        </li>
      ))}
    </ul>
  );
}

function unitHasTasks(unit: OfficeOverviewUnit): boolean {
  return TASK_STATUSES.some((status) => (unit.task_counts[status] ?? 0) > 0);
}

function UnitCard({ unit }: { unit: OfficeOverviewUnit }) {
  const headingId = `unit-${unit.id}`;
  return (
    <Panel title={unit.name} titleId={headingId} data-testid="unit-card">
      {unitHasTasks(unit) ? (
        <>
          <p className="text-sm text-slate-300">
            <span className="text-3xl font-semibold text-white" data-testid="kpi-count">
              {unit.open_task_count}
            </span>{' '}
            task terbuka
          </p>
          <ul className="mt-4 flex flex-wrap gap-2" aria-label={`Status task ${unit.name}`}>
            {TASK_STATUSES.filter((status) => (unit.task_counts[status] ?? 0) > 0).map((status) => (
              <li key={status}>
                <Chip tone={TASK_STATUS_TONES[status]}>
                  {TASK_STATUS_LABELS[status]}: <span data-testid="kpi-count">{unit.task_counts[status]}</span>
                </Chip>
              </li>
            ))}
          </ul>
        </>
      ) : (
        <EmptyState>Belum ada task di unit ini.</EmptyState>
      )}
      <ClientCardList unit={unit} />
      <KopiCardList name={unit.name} cards={unit.kopi_cards} />
      <MarketingCardList unitId={unit.id} name={unit.name} cards={unit.marketing_cards} />
    </Panel>
  );
}

function AgentPanel({
  overview,
  updatedAt,
  error,
  canOpenApprovals,
}: {
  overview: OfficeOverview | undefined;
  updatedAt: number | undefined;
  error: unknown;
  canOpenApprovals: boolean;
}) {
  const agents = overview?.agents;
  return (
    <Panel title="AI Agents Office" titleId="orchestrator-heading" data-testid="agent-panel">
      {!agents ? (
        <EmptyState>Status agent belum tersedia.</EmptyState>
      ) : (
        <div className="space-y-4">
          {!agents.enabled ? (
            <div role="status" className="rounded-lg border border-amber-400/30 bg-amber-500/10 px-4 py-3 text-sm text-amber-100">
              <p className="flex flex-wrap items-center gap-2">
                <Chip tone="warning">Dijeda</Chip> Kill switch aktif: semua run agent dihentikan sementara.
              </p>
              {agents.paused_reason ? (
                <p className="mt-1 text-amber-100/80">Alasan: {visibleText(agents.paused_reason)}</p>
              ) : null}
            </div>
          ) : null}
          <OfficeFloor agents={agents} canOpenApprovals={canOpenApprovals} />
          <UpdatedStamp updatedAt={updatedAt} error={error} />
        </div>
      )}
    </Panel>
  );
}

export function OfficeDashboard() {
  const me = useMe();
  const { hasAnyBu, hasGlobal, hasInBu } = useSession();
  const { selected } = useBusinessUnit();
  const [now] = useState(() => new Date());

  const scopedQuery = selected === 'all' ? {} : { business_unit_id: selected };
  const canOverview =
    selected === 'all'
      ? hasAnyBu(PERMISSIONS.officeOverviewRead)
      : hasInBu(PERMISSIONS.officeOverviewRead, selected);
  const canReadTasks =
    selected === 'all' ? hasAnyBu(PERMISSIONS.tasksRead) : hasInBu(PERMISSIONS.tasksRead, selected);
  const canCreateTasks = hasAnyBu(PERMISSIONS.tasksCreate);
  const canReadRuns =
    selected === 'all' ? hasAnyBu(PERMISSIONS.agentRunsRead) : hasInBu(PERMISSIONS.agentRunsRead, selected);
  const canOpenApprovals = hasAnyBu(PERMISSIONS.approvalsRead);
  const open = openPaths(me);
  const shortcuts = QUICK_ACTIONS.filter((action) => (action.href === NEW_POST ? publishingUnitsWith(me, 'edit').length > 0 : open.has(action.href)));

  const overview = usePolledResource<OfficeOverview>(
    canOverview ? '/api/v1/office/overview' : null,
    scopedQuery,
    OVERVIEW_POLL_MS,
  );
  const recentTasks = useApiResource<Page<Task>>(canReadTasks ? '/api/v1/tasks' : null, { ...scopedQuery, limit: 5 });

  return (
    <div className="space-y-6">
      <header>
        <p className="text-sm text-slate-400">{formatFullDate(now)}</p>
        <h1 className="mt-1 text-2xl font-semibold tracking-tight text-white">
          {greetingFor(now)}, {me.user.display_name}
        </h1>
        <p className="mt-1 text-sm text-slate-400">Ringkasan kantor berdasarkan data nyata dari unit bisnis yang dapat Anda akses.</p>
      </header>

      {hasGlobal(PERMISSIONS.systemHealthRead) ? <SystemAlarm /> : null}
      {hasGlobal(PERMISSIONS.insightsRead) ? <TopRecommendations /> : null}

      {!canOverview ? (
        <Forbidden message="Anda belum memiliki akses ringkasan kantor untuk unit bisnis ini. Hubungi Owner bila Anda memerlukan akses." />
      ) : overview.loading ? (
        <LoadingState label="Memuat ringkasan kantor…" />
      ) : !overview.data ? (
        <ErrorBanner message={describeApiError(overview.error)} />
      ) : overview.data.business_units.length > 0 ? (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {overview.data.business_units.map((unit) => (
            <UnitCard key={unit.id} unit={unit} />
          ))}
        </div>
      ) : (
        <EmptyState>Belum ada unit bisnis yang dapat ditampilkan.</EmptyState>
      )}

      {canOverview && overview.data ? (
        <AgentPanel
          overview={overview.data}
          updatedAt={overview.updatedAt}
          error={overview.error}
          canOpenApprovals={canOpenApprovals}
        />
      ) : null}

      <div className="grid gap-4 xl:grid-cols-2">
        <div>
          <Panel title="Aktivitas agent" titleId="activity-heading">
            {canReadRuns ? (
              <ActivityFeed businessUnitId={selected === 'all' ? undefined : selected} />
            ) : (
              <EmptyState>Anda tidak memiliki akses untuk melihat aktivitas agent di unit ini.</EmptyState>
            )}
          </Panel>
        </div>
        <div>
          <Panel
            title="Task terbaru"
            titleId="recent-tasks-heading"
            actions={
              canReadTasks ? (
                <Link href="/tasks" className={buttonClass.ghost}>
                  Lihat semua
                </Link>
              ) : null
            }
          >
            {!canReadTasks ? (
              <EmptyState>Anda tidak memiliki akses untuk melihat task di unit ini.</EmptyState>
            ) : recentTasks.loading ? (
              <LoadingState label="Memuat task…" />
            ) : recentTasks.error ? (
              <ErrorBanner message={describeApiError(recentTasks.error)} />
            ) : recentTasks.data && recentTasks.data.items.length > 0 ? (
              <ul className="divide-y divide-white/5">
                {recentTasks.data.items.map((task) => (
                  <li key={task.id} className="flex flex-wrap items-center justify-between gap-2 py-3">
                    <div className="min-w-0">
                      <Link
                        href={`/tasks/${task.id}`}
                        className="block truncate text-sm font-medium text-white underline-offset-2 hover:underline"
                      >
                        {task.title}
                      </Link>
                      <p className="text-xs text-slate-400">
                        {businessUnitName(me, task.business_unit_id)} · {formatDateTime(task.created_at)}
                      </p>
                    </div>
                    <Chip tone={TASK_STATUS_TONES[task.status]}>{TASK_STATUS_LABELS[task.status]}</Chip>
                  </li>
                ))}
              </ul>
            ) : (
              <EmptyState>Belum ada task.</EmptyState>
            )}
          </Panel>
        </div>
      </div>

      <Panel title="Aksi cepat" titleId="quick-actions-heading">
        {canCreateTasks || shortcuts.length > 0 ? (
          <ul className="flex flex-wrap gap-2" aria-labelledby="quick-actions-heading">
            {canCreateTasks ? (
              <li>
                <Link href="/tasks#buat-task" className={buttonClass.primary}>
                  Buat Task Draft
                </Link>
              </li>
            ) : null}
            {shortcuts.map((action) => (
              <li key={action.href}>
                <Link href={action.href} className={buttonClass.secondary}>
                  {action.label}
                </Link>
              </li>
            ))}
          </ul>
        ) : (
          <EmptyState>Belum ada yang bisa Anda buat dari sini. Hubungi Owner bila Anda memerlukan akses.</EmptyState>
        )}
        <p className="mt-3 text-xs text-slate-500">
          Untuk menjalankan AI Orchestrator, buka sebuah task. Yang keluar dari aplikasi tetap menunggu persetujuan orang.
        </p>
      </Panel>
    </div>
  );
}
