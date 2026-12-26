'use client';

import Link from 'next/link';
import { useState } from 'react';

import { api } from '@/lib/api';
import { formatUsd } from '@/lib/agentFormat';
import {
  automationInfo,
  commandsFor,
  describeAutomationError,
  evaluationNote,
  firingReason,
  isBlocked,
  isLiveStage,
  stageLabel,
  stageTone,
  type AutomationCommand,
} from '@/lib/automationFormat';
import { formatDateTime } from '@/lib/format';
import { insightUnitLabel } from '@/lib/insightFormat';
import { visibleText } from '@/lib/safeText';
import type { AgentEngine, Automation } from '@/lib/types';

import { buttonClass, Chip, ErrorBanner, Panel } from '../../ui';
import { SimulationChip } from '../evals/EvalTable';
import { FiringList } from './FiringList';

const COMMAND_LABELS: Record<AutomationCommand, string> = {
  'start-trial': 'Mulai uji coba…',
  activate: 'Aktifkan…',
  renew: 'Perpanjang izin…',
};

function commandLabel(automation: Automation, command: AutomationCommand): string {
  return command === 'start-trial' && automation.stage === 'SUSPENDED' ? 'Mulai uji coba lagi…' : COMMAND_LABELS[command];
}

function nextTime(automation: Automation): string {
  if (automation.next_at) {
    return formatDateTime(automation.next_at);
  }
  // The daily summary has no time of its own.
  return automation.key === 'kopi_daily_summary' ? 'Setelah tutup hari Kopi berikutnya' : '—';
}

function Evidence({ automation }: { automation: Automation }) {
  const { evidence } = automation;
  if (!evidence) {
    return null;
  }
  return (
    <div className="rounded-lg border border-white/10 bg-white/5 p-3 text-sm" data-testid="automation-evidence">
      {evidence.enough ? (
        <p className="text-emerald-200">Syarat sudah terpenuhi: otomatisasi ini boleh diaktifkan.</p>
      ) : (
        <>
          <p className="text-slate-300">Belum bisa diaktifkan:</p>
          <ul className="list-disc pl-5 text-slate-300">
            {evidence.missing.map((missing) => (
              <li key={missing}>{missing}</li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

/** One automation: where it stands, what it still needs, what it did, and the buttons of this user. */
export function AutomationCard({
  automation,
  engine,
  canActivate,
  canStop,
  onChoose,
  onStopped,
}: {
  automation: Automation;
  engine: AgentEngine | null;
  canActivate: boolean;
  canStop: boolean;
  onChoose: (command: AutomationCommand) => void;
  onStopped: (notice: string) => void;
}) {
  const [stopping, setStopping] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const info = automationInfo(automation.key);
  const live = isLiveStage(automation.stage);
  const note = evaluationNote(automation, engine);

  async function stop() {
    setStopping(true);
    setError(undefined);
    try {
      await api.post<Automation>(`/api/v1/automations/${encodeURIComponent(automation.key)}/stop`);
      onStopped(`“${automation.name}” dimatikan.`);
    } catch (caught) {
      setError(caught);
    } finally {
      setStopping(false);
    }
  }

  return (
    <Panel
      title={automation.name}
      titleId={`automation-${automation.key}-heading`}
      data-testid={`automation-${automation.key}`}
      actions={
        <div className="flex flex-wrap items-center gap-2">
          {automation.uses_ai && engine?.simulated ? <SimulationChip /> : null}
          <span className="inline-flex" data-testid="automation-stage">
            <Chip tone={stageTone(automation.stage)}>{stageLabel(automation.stage)}</Chip>
          </span>
        </div>
      }
    >
      <div className="space-y-4 text-sm text-slate-300">
        {info ? <p>{info.what}</p> : null}
        {automation.stage === 'SUSPENDED' ? (
          <p className="rounded-lg border border-rose-400/30 bg-rose-500/10 p-3 text-rose-100" data-testid="automation-suspension">
            {`Berhenti sendiri: ${firingReason(automation.suspension_reason)}`}
          </p>
        ) : null}
        <dl className="grid gap-x-6 gap-y-1 sm:grid-cols-[auto_1fr]">
          <dt className="text-slate-400">Unit</dt>
          <dd>{info?.about ?? insightUnitLabel(automation.unit_code)}</dd>
          <dt className="text-slate-400">Jadwal</dt>
          <dd>{info?.schedule ?? '—'}</dd>
          {live ? (
            <>
              <dt className="text-slate-400">Menyala berikutnya</dt>
              <dd data-testid="automation-next">{nextTime(automation)}</dd>
            </>
          ) : null}
          {automation.daily_cost_usd === null ? (
            <>
              <dt className="text-slate-400">Biaya</dt>
              <dd>Tanpa AI, tanpa biaya</dd>
            </>
          ) : (
            <>
              <dt className="text-slate-400">Biaya hari ini</dt>
              <dd>{`${formatUsd(automation.spent_today_usd)} dari batas ${formatUsd(automation.daily_cost_usd)} per hari`}</dd>
            </>
          )}
          {automation.stage !== 'OFF' && automation.activated_by ? (
            <>
              <dt className="text-slate-400">Izin</dt>
              <dd>{`Dinyalakan oleh ${visibleText(automation.activated_by.display_name)}, berlaku sampai ${formatDateTime(automation.valid_until)}`}</dd>
            </>
          ) : null}
        </dl>
        <Evidence automation={automation} />
        {note ? (
          <p className="text-amber-100" data-testid="automation-evaluation">
            {note}{' '}
            <Link href="/agents/evals" className="underline underline-offset-2">
              Evaluasi AI
            </Link>
          </p>
        ) : null}
        {error ? <ErrorBanner message={describeAutomationError(error)} /> : null}
        {canActivate || (canStop && automation.stage !== 'OFF') ? (
          <div className="flex flex-wrap gap-3">
            {canActivate
              ? commandsFor(automation).map((command, index) => (
                  <button
                    key={command}
                    type="button"
                    className={index === 0 ? buttonClass.primary : buttonClass.secondary}
                    disabled={stopping || isBlocked(automation, command)}
                    onClick={() => onChoose(command)}
                  >
                    {commandLabel(automation, command)}
                  </button>
                ))
              : null}
            {canStop && automation.stage !== 'OFF' ? (
              <button type="button" className={buttonClass.danger} onClick={() => void stop()} disabled={stopping}>
                {stopping ? 'Mematikan…' : 'Matikan'}
              </button>
            ) : null}
          </div>
        ) : null}
        <div>
          <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-400">Hasil terakhir</h3>
          <FiringList automationKey={automation.key} latest={automation.latest} />
        </div>
      </div>
    </Panel>
  );
}
