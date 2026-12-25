'use client';

import { useSearchParams } from 'next/navigation';
import { useState } from 'react';

import { commandsFor, describeAutomationError, isAutomationCommand, isBlocked, type AutomationCommand } from '@/lib/automationFormat';
import { formatDateTime } from '@/lib/format';
import { usePolledResource } from '@/lib/hooks';
import { PERMISSIONS } from '@/lib/permissions';
import { useSession } from '@/lib/session';
import type { Automation, AutomationList } from '@/lib/types';

import { ErrorBanner, Forbidden, LoadingState, PageHeader, SuccessBanner } from '../../ui';
import { AutomationCard } from './AutomationCard';
import { StageDialog } from './StageDialog';

const TITLE = 'Otomatisasi';
/** The scheduler looks every 30 seconds, so nothing changes by itself more often than this. */
const REFRESH_MS = 30_000;

interface Choice {
  command: AutomationCommand;
  key: string;
}

/** Keeps the open dialog in the address, for a reload or the return from an MFA step-up. */
function rememberChoice(choice: Choice | null) {
  const url = new URL(window.location.href);
  url.searchParams.delete('do');
  url.searchParams.delete('key');
  if (choice) {
    url.searchParams.set('do', choice.command);
    url.searchParams.set('key', choice.key);
  }
  window.history.replaceState(null, '', `${url.pathname}${url.search}${url.hash}`);
}

/** The automation a choice is about, while the choice is one its card would offer. */
function chosen(choice: Choice, items: Automation[]): Automation | undefined {
  const automation = items.find((item) => item.key === choice.key);
  return automation && commandsFor(automation).includes(choice.command) && !isBlocked(automation, choice.command) ? automation : undefined;
}

function SchedulerWarning({ scheduler }: { scheduler: AutomationList['scheduler'] }) {
  if (scheduler.alive) {
    return null;
  }
  return (
    <div role="alert" className="rounded-lg border border-amber-400/30 bg-amber-500/10 p-3 text-sm text-amber-100" data-testid="scheduler-warning">
      {`Penjadwal tidak aktif${scheduler.last_seen_at ? `, terakhir terlihat ${formatDateTime(scheduler.last_seen_at)}` : ''}. Selama itu tidak ada otomatisasi yang menyala. Mematikan otomatisasi tetap bisa.`}
    </div>
  );
}

/**
 * `/agents/automations` (docs/phase-6/DESIGN.md section 5.4): what runs by itself, with whose consent, and what it did.
 * The Owner switches on and renews, the Owner and an Administrator switch off, an Auditor reads.
 */
export function AutomationsView() {
  const { hasGlobal } = useSession();
  const searchParams = useSearchParams();
  const canRead = hasGlobal(PERMISSIONS.automationsRead);
  const canActivate = hasGlobal(PERMISSIONS.automationsActivate);
  const canStop = hasGlobal(PERMISSIONS.automationsStop);
  const [choice, setChoice] = useState<Choice | null>(() => {
    const command = searchParams.get('do');
    const key = searchParams.get('key');
    return isAutomationCommand(command) && key ? { command, key } : null;
  });
  const [notice, setNotice] = useState<string | null>(null);
  const [changed, setChanged] = useState<string | null>(null);
  // The page stands still under an open dialog: what the Owner reads there is what they consent to.
  const list = usePolledResource<AutomationList>(canRead ? '/api/v1/automations' : null, undefined, REFRESH_MS, {
    keepPollingWhile: () => choice === null,
  });

  if (!canRead) {
    return (
      <>
        <PageHeader title={TITLE} />
        <Forbidden message="Anda tidak memiliki akses ke otomatisasi." />
      </>
    );
  }

  const target = canActivate && choice && list.data ? chosen(choice, list.data.items) : undefined;
  if (choice && list.data && !target) {
    setChoice(null); // from an old address: not possible now, and not to open by itself later
  }

  function choose(next: Choice | null) {
    setChoice(next);
    rememberChoice(next);
    setNotice(null);
    setChanged(null);
  }

  function reloadWith(message: { notice?: string; changed?: string }) {
    choose(null);
    setNotice(message.notice ?? null);
    setChanged(message.changed ?? null);
    list.reload();
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title={TITLE}
        description="Pekerjaan yang berjalan sendiri. Setiap otomatisasi mulai dari uji coba, izinnya habis setelah 90 hari, dan berhenti sendiri bila hasilnya buruk."
        actions={canActivate ? undefined : <p className="text-xs text-slate-400">Hanya Owner yang dapat menyalakan otomatisasi.</p>}
      />
      {notice ? <SuccessBanner message={notice} /> : null}
      {changed ? <ErrorBanner message={changed} /> : null}
      {list.error ? <ErrorBanner message={describeAutomationError(list.error)} /> : null}
      {list.data ? (
        <>
          <SchedulerWarning scheduler={list.data.scheduler} />
          {list.data.items.map((automation) => (
            <AutomationCard
              key={automation.key}
              automation={automation}
              engine={list.data?.engine ?? null}
              canActivate={canActivate}
              canStop={canStop}
              onChoose={(command) => choose({ command, key: automation.key })}
              onStopped={(message) => reloadWith({ notice: message })}
            />
          ))}
        </>
      ) : list.loading ? (
        <LoadingState label="Memuat otomatisasi…" />
      ) : null}
      {choice && target ? (
        <StageDialog
          automation={target}
          command={choice.command}
          onCancel={() => choose(null)}
          onDone={(message) => reloadWith({ notice: message })}
          onChanged={(message) => reloadWith({ changed: message })}
        />
      ) : null}
    </div>
  );
}
