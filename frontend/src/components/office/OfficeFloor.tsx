'use client';

import Link from 'next/link';
import { useState } from 'react';

import {
  isBusyRosterState,
  rosterStateHint,
  rosterStateLabel,
  rosterStateTone,
  runStatusLabel,
} from '@/lib/agentFormat';
import { formatDateTime } from '@/lib/format';
import { openPaths } from '@/lib/nav';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { AgentsOverview, RosterEntry, WorkerStatus } from '@/lib/types';

import { buttonClass, Chip } from '../ui';

/** Department zones of the office: the way to each module. */
const ZONES: ReadonlyArray<{ key: string; label: string; href: string }> = [
  { key: 'creative', label: 'Creative Studio', href: '/studio' },
  { key: 'stock', label: 'Stock Video', href: '/stock' },
  { key: 'client', label: 'Client Projects', href: '/clients' },
  { key: 'marketing', label: 'Marketing & Sosial', href: '/marketing' },
  { key: 'kopi', label: 'KOPI BUKA TUTUP', href: '/kopi' },
  { key: 'finance', label: 'Sales & Finance', href: '/kopi/day-close' },
];

const VIEW_STORAGE_KEY = 'kbt.officeView';
type View = 'floor' | 'list';

function readView(): View {
  try {
    return window.localStorage.getItem(VIEW_STORAGE_KEY) === 'list' ? 'list' : 'floor';
  } catch {
    return 'floor';
  }
}

function initials(name: string): string {
  return (
    name
      .split(/\s+/)
      .filter(Boolean)
      .slice(0, 2)
      .map((part) => part[0]?.toUpperCase() ?? '')
      .join('') || 'AI'
  );
}

function RosterFacts({ entry }: { entry: RosterEntry }) {
  return (
    <dl className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 text-xs text-slate-400">
      <dt>Run aktif</dt>
      <dd className="text-right text-slate-200" data-testid="active-runs">
        {entry.active_runs}
      </dd>
      <dt>Menunggu approval</dt>
      <dd className="text-right text-slate-200">{entry.waiting_approval_runs}</dd>
      <dt>Run terakhir</dt>
      <dd className="text-right text-slate-200">
        {entry.last_run_status ? `${runStatusLabel(entry.last_run_status)} · ${formatDateTime(entry.last_run_at)}` : 'Belum ada'}
      </dd>
    </dl>
  );
}

function Desk({ entry }: { entry: RosterEntry }) {
  const busy = isBusyRosterState(entry.state);
  return (
    <article
      className="rounded-xl border border-violet-400/30 bg-violet-500/10 p-4"
      data-testid="roster-entry"
      data-state={entry.state}
      aria-label={`Meja ${entry.name}: ${rosterStateLabel(entry.state)}`}
    >
      <div className="flex items-center gap-3">
        <span className="relative inline-flex h-11 w-11 items-center justify-center rounded-full bg-violet-600 text-sm font-semibold text-white">
          {busy ? (
            <span
              aria-hidden="true"
              className="absolute inset-0 rounded-full bg-violet-400/40 motion-safe:animate-ping"
              data-testid="busy-indicator"
            />
          ) : null}
          <span className="relative">{initials(entry.name)}</span>
        </span>
        <div className="min-w-0">
          <h3 className="truncate text-sm font-semibold text-white">{entry.name}</h3>
          <Chip tone={rosterStateTone(entry.state)}>
            <span data-testid="roster-state">{rosterStateLabel(entry.state)}</span>
          </Chip>
        </div>
      </div>
      <p className="mt-2 text-xs text-slate-300">{rosterStateHint(entry.state)}</p>
      <RosterFacts entry={entry} />
    </article>
  );
}

function WorkerFacts({ worker }: { worker: WorkerStatus }) {
  return (
    <p className="text-xs text-slate-300" data-testid="worker-status">
      {worker.alive ? <Chip tone="success">Worker aktif</Chip> : <Chip tone="danger">Worker tidak terlihat</Chip>}{' '}
      {worker.last_seen_at ? `Terakhir terlihat ${formatDateTime(worker.last_seen_at)}` : 'Belum pernah terlihat'}
      {worker.provider ? ` · provider ${visibleText(worker.provider)}` : ''}
    </p>
  );
}

function PendingApprovals({ count, canOpen }: { count: number; canOpen: boolean }) {
  const text = count === 0 ? 'Tidak ada approval tertunda' : `${count} approval tertunda`;
  return canOpen && count > 0 ? (
    <Link href="/approvals" className="text-sm font-medium text-amber-200 underline underline-offset-4" data-testid="pending-count">
      {text}
    </Link>
  ) : (
    <p className="text-sm text-slate-300" data-testid="pending-count">
      {text}
    </p>
  );
}

function ZoneDoor({ zone, open }: { zone: (typeof ZONES)[number]; open: boolean }) {
  return open ? (
    <Link href={zone.href} className="block text-slate-200 underline-offset-4 hover:text-white hover:underline">
      {zone.label}
    </Link>
  ) : (
    <span className="flex flex-wrap items-center justify-between gap-2">
      <span>{zone.label}</span> <span>Bukan bagian Anda</span>
    </span>
  );
}

/**
 * The 2D office: department zones (doors to the modules), the desks of the real agents with the
 * state the API derives from stored runs, the approval room and the worker. Animation is limited to a
 * busy desk and disabled by `prefers-reduced-motion`; "Tampilan daftar" shows the same facts as a list.
 */
export function OfficeFloor({ agents, canOpenApprovals }: { agents: AgentsOverview; canOpenApprovals: boolean }) {
  const open = openPaths(useMe());
  const [view, setView] = useState<View>(() => (typeof window === 'undefined' ? 'floor' : readView()));

  function toggle() {
    const next: View = view === 'floor' ? 'list' : 'floor';
    setView(next);
    try {
      window.localStorage.setItem(VIEW_STORAGE_KEY, next);
    } catch {
      // The choice still applies for this visit.
    }
  }

  const toggleButton = (
    <button type="button" className={buttonClass.ghost} onClick={toggle} aria-pressed={view === 'list'}>
      {view === 'floor' ? 'Tampilan daftar' : 'Tampilan kantor'}
    </button>
  );

  if (view === 'list') {
    return (
      <div className="space-y-3" data-testid="office-list">
        <div className="flex justify-end">{toggleButton}</div>
        <ul className="divide-y divide-white/5">
          {agents.roster.map((entry) => (
            <li key={entry.key} className="py-2" data-testid="roster-entry" data-state={entry.state}>
              <p className="text-sm font-medium text-white">
                {entry.name}: <span data-testid="roster-state">{rosterStateLabel(entry.state)}</span>
              </p>
              <p className="text-xs text-slate-400">{rosterStateHint(entry.state)}</p>
              <RosterFacts entry={entry} />
            </li>
          ))}
          <li className="py-2">
            <PendingApprovals count={agents.pending_approvals} canOpen={canOpenApprovals} />
          </li>
          <li className="py-2">
            <WorkerFacts worker={agents.worker} />
          </li>
          {ZONES.map((zone) => (
            <li key={zone.key} className="py-2 text-sm text-slate-400">
              <ZoneDoor zone={zone} open={open.has(zone.href)} />
            </li>
          ))}
        </ul>
      </div>
    );
  }

  return (
    <div className="space-y-3" data-testid="office-floor">
      <div className="flex justify-end">{toggleButton}</div>
      <div className="grid gap-3 md:grid-cols-3">
        <div className="grid gap-3 md:col-span-2 sm:grid-cols-2">
          {agents.roster.map((entry) => (
            <Desk key={entry.key} entry={entry} />
          ))}
          <section className="rounded-xl border border-amber-400/20 bg-amber-500/5 p-4" aria-label="Ruang approval">
            <h3 className="text-sm font-semibold text-white">Ruang Approval</h3>
            <div className="mt-2">
              <PendingApprovals count={agents.pending_approvals} canOpen={canOpenApprovals} />
            </div>
          </section>
          <section className="rounded-xl border border-white/10 bg-slate-950/40 p-4 sm:col-span-2" aria-label="Ruang server">
            <h3 className="text-sm font-semibold text-white">Ruang Server (worker)</h3>
            <div className="mt-2">
              <WorkerFacts worker={agents.worker} />
            </div>
          </section>
        </div>
        <ul className="grid gap-2" aria-label="Zona departemen">
          {ZONES.map((zone) => (
            <li key={zone.key} className="rounded-lg border border-dashed border-white/10 px-3 py-2 text-xs text-slate-500">
              <ZoneDoor zone={zone} open={open.has(zone.href)} />
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
