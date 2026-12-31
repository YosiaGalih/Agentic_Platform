'use client';

import { useState, type FormEvent } from 'react';

import { api, describeApiError, fieldErrorsByName } from '@/lib/api';
import { formatCount, formatUsd, riskLabel, riskTone, toolLabel } from '@/lib/agentFormat';
import { useBusinessUnit } from '@/lib/businessUnit';
import { isMoreUsd } from '@/lib/evalFormat';
import { fieldErrorText } from '@/lib/fieldErrors';
import { formatDateTime } from '@/lib/format';
import { useApiResource } from '@/lib/hooks';
import { PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useSession } from '@/lib/session';
import type { AgentControls, AgentEvalSuites, AgentInfo, AgentUsage } from '@/lib/types';

import {
  buttonClass,
  Chip,
  EmptyState,
  ErrorBanner,
  FieldHint,
  Forbidden,
  inputClass,
  labelClass,
  LoadingState,
  PageHeader,
  Panel,
  SuccessBanner,
} from '../ui';
import { RunsList } from './RunsList';

/** A single-line reason plus one action button; used by the kill switch and by enable/disable. */
function ReasonAction({
  id,
  label,
  busyLabel,
  danger,
  onSubmit,
}: {
  id: string;
  label: string;
  busyLabel: string;
  danger?: boolean;
  onSubmit: (reason: string | null) => Promise<void>;
}) {
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      await onSubmit(reason.trim() ? reason.trim() : null);
      setReason('');
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  const reasonError = fieldErrorText(fieldErrorsByName(error).reason);
  return (
    <form className="flex flex-wrap items-end gap-2" onSubmit={submit} noValidate>
      <div className="min-w-56 flex-1">
        <label htmlFor={id} className={labelClass}>
          Alasan (opsional)
        </label>
        <input
          id={id}
          className={inputClass}
          value={reason}
          maxLength={300}
          onChange={(event) => setReason(event.target.value)}
          aria-describedby={reasonError ? `${id}-error` : undefined}
        />
        <FieldHint id={`${id}-error`} error={reasonError} />
      </div>
      <button type="submit" className={danger ? buttonClass.danger : buttonClass.primary} disabled={busy}>
        {busy ? busyLabel : label}
      </button>
      {error && !reasonError ? (
        <div className="w-full">
          <ErrorBanner message={describeApiError(error)} />
        </div>
      ) : null}
    </form>
  );
}

function KillSwitchPanel({ canManage }: { canManage: boolean }) {
  const controls = useApiResource<AgentControls>('/api/v1/agent-controls', undefined, { keepPreviousData: true });
  const [notice, setNotice] = useState<string | null>(null);

  async function change(paused: boolean, reason: string | null) {
    await api.post<AgentControls>(`/api/v1/agent-controls/${paused ? 'pause' : 'resume'}`, { reason });
    setNotice(paused ? 'Semua run agent dijeda.' : 'Run agent diizinkan kembali.');
    controls.reload();
  }

  return (
    <Panel title="Kill switch" titleId="kill-switch-heading" data-testid="kill-switch">
      {controls.loading && !controls.data ? (
        <LoadingState />
      ) : !controls.data ? (
        <ErrorBanner message={describeApiError(controls.error)} />
      ) : (
        <div className="space-y-3 text-sm text-slate-300">
          <p className="flex flex-wrap items-center gap-2">
            {controls.data.all_runs_paused ? (
              <Chip tone="warning">Semua run dijeda</Chip>
            ) : (
              <Chip tone="success">Run agent diizinkan</Chip>
            )}
            <span className="text-xs text-slate-400">
              Diubah {formatDateTime(controls.data.updated_at)}
              {controls.data.updated_by_name ? ` oleh ${controls.data.updated_by_name}` : ''}
            </span>
          </p>
          {controls.data.reason ? <p className="text-slate-400">Alasan: {visibleText(controls.data.reason)}</p> : null}
          {notice ? <SuccessBanner message={notice} /> : null}
          {canManage ? (
            controls.data.all_runs_paused ? (
              <>
                <p className="text-xs text-slate-400">Menjalankan kembali memerlukan verifikasi MFA terbaru.</p>
                <ReasonAction
                  id="resume-reason"
                  label="Izinkan run kembali"
                  busyLabel="Memproses…"
                  onSubmit={(reason) => change(false, reason)}
                />
              </>
            ) : (
              <>
                <p className="text-xs text-slate-400">
                  Menjeda menghentikan setiap run aktif pada langkah berikutnya. Tidak memerlukan MFA ulang.
                </p>
                <ReasonAction
                  id="pause-reason"
                  label="Jeda semua run"
                  busyLabel="Menjeda…"
                  danger
                  onSubmit={(reason) => change(true, reason)}
                />
              </>
            )
          ) : null}
        </div>
      )}
    </Panel>
  );
}

function AgentCard({ agent, canManage, onChanged }: { agent: AgentInfo; canManage: boolean; onChanged: () => void }) {
  async function setEnabled(enabled: boolean, reason: string | null) {
    await api.post<AgentInfo>(`/api/v1/agents/${encodeURIComponent(agent.key)}/${enabled ? 'enable' : 'disable'}`, {
      reason,
    });
    onChanged();
  }

  return (
    <Panel
      title={agent.name}
      titleId={`agent-${agent.key}`}
      data-testid="agent-card"
      actions={agent.is_enabled ? <Chip tone="success">Aktif</Chip> : <Chip tone="neutral">Nonaktif</Chip>}
    >
      <div className="space-y-4 text-sm text-slate-300">
        <p>{agent.description}</p>
        <dl className="grid gap-x-6 gap-y-1 sm:grid-cols-2">
          <dt className="text-slate-400">Model</dt>
          <dd>
            {agent.model_alias} → <span className="font-mono">{agent.model_id}</span>
          </dd>
          <dt className="text-slate-400">Versi agent / prompt</dt>
          <dd>
            v{agent.version} / <span className="font-mono">{agent.prompt_version}</span>
          </dd>
          <dt className="text-slate-400">Batas per run</dt>
          <dd>
            {agent.max_turns} panggilan model, {agent.max_tool_calls} usulan tool, {agent.max_runtime_seconds} detik
          </dd>
        </dl>
        <div>
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-400">Tool yang diizinkan</h3>
          <ul className="divide-y divide-white/5">
            {agent.tools.map((tool) => (
              <li key={tool.name} className="flex flex-wrap items-start justify-between gap-2 py-2" data-testid="agent-tool">
                <div className="min-w-0">
                  <p className="font-medium text-white">
                    {toolLabel(tool.name)} <span className="font-mono text-xs text-slate-400">{tool.name}</span>
                  </p>
                  <p className="text-xs text-slate-400">{tool.description}</p>
                  <p className="text-xs text-slate-500">Izin: {tool.permission}</p>
                </div>
                <div className="flex flex-wrap gap-1">
                  <Chip tone={riskTone(tool.risk_level)}>{riskLabel(tool.risk_level)}</Chip>
                  {tool.requires_approval ? <Chip tone="warning">Perlu approval</Chip> : <Chip>Otomatis</Chip>}
                </div>
              </li>
            ))}
          </ul>
        </div>
        <div>
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-400">Dilarang</h3>
          <ul className="list-disc space-y-1 pl-5 text-xs text-slate-400">
            {agent.prohibited_actions.map((action) => (
              <li key={action}>{action}</li>
            ))}
          </ul>
        </div>
        {canManage ? (
          agent.is_enabled ? (
            <ReasonAction
              id={`disable-${agent.key}`}
              label="Nonaktifkan agent"
              busyLabel="Menonaktifkan…"
              danger
              onSubmit={(reason) => setEnabled(false, reason)}
            />
          ) : (
            <ReasonAction
              id={`enable-${agent.key}`}
              label="Aktifkan agent (perlu MFA terbaru)"
              busyLabel="Mengaktifkan…"
              onSubmit={(reason) => setEnabled(true, reason)}
            />
          )
        ) : null}
      </div>
    </Panel>
  );
}

/** Evaluations are paid from a limit of their own, so what they spent is never part of the figures of the runs. */
function EvalSpend() {
  const suites = useApiResource<AgentEvalSuites>('/api/v1/agent-evals/suites', undefined, { keepPreviousData: true });
  if (suites.error) {
    return <ErrorBanner message={describeApiError(suites.error)} />;
  }
  if (!suites.data) {
    return null;
  }
  return (
    <p className="text-xs text-slate-400" data-testid="eval-spend">
      {isMoreUsd(suites.data.daily_budget_usd, '0') || isMoreUsd(suites.data.spent_today_usd, '0')
        ? `Evaluasi AI punya batas sendiri dan tidak termasuk angka di atas: hari ini ${formatUsd(suites.data.spent_today_usd)} dari ${formatUsd(suites.data.daily_budget_usd)}.`
        : 'Evaluasi dengan model asli sedang dimatikan, jadi tidak ada biaya evaluasi.'}
    </p>
  );
}

function UsagePanel({ withEvals }: { withEvals: boolean }) {
  const usage = useApiResource<AgentUsage>('/api/v1/agent-usage', undefined, { keepPreviousData: true });
  return (
    <Panel
      title="Pemakaian & budget AI hari ini"
      titleId="usage-heading"
      data-testid="usage-panel"
      actions={
        <button type="button" className={buttonClass.ghost} onClick={usage.reload}>
          Muat ulang
        </button>
      }
    >
      {usage.loading && !usage.data ? (
        <LoadingState />
      ) : !usage.data ? (
        <ErrorBanner message={describeApiError(usage.error)} />
      ) : (
        <div className="space-y-3 text-sm text-slate-300">
          <dl className="grid gap-3 sm:grid-cols-4">
            <div>
              <dt className="text-xs text-slate-400">Budget harian</dt>
              <dd className="font-mono text-lg text-white">{formatUsd(usage.data.daily_budget_usd)}</dd>
            </div>
            <div>
              <dt className="text-xs text-slate-400">Terpakai</dt>
              <dd className="font-mono text-lg text-white" data-testid="spent-today">
                {formatUsd(usage.data.spent_today_usd)}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-slate-400">Sisa</dt>
              <dd className="font-mono text-lg text-white">{formatUsd(usage.data.remaining_today_usd)}</dd>
            </div>
            <div>
              <dt className="text-xs text-slate-400">Batas per run</dt>
              <dd className="font-mono text-lg text-white">{formatUsd(usage.data.run_budget_usd)}</dd>
            </div>
          </dl>
          <p className="text-xs text-slate-500">
            Periode {formatDateTime(usage.data.day_start)} – {formatDateTime(usage.data.day_end)} (WIB). Biaya dihitung
            backend dari token yang dilaporkan provider, bukan oleh model.
          </p>
          {usage.data.by_business_unit.length > 0 ? (
            <ul className="divide-y divide-white/5">
              {usage.data.by_business_unit.map((unitSpend) => (
                <li key={unitSpend.business_unit_id} className="flex justify-between py-1 text-xs">
                  <span>{unitSpend.code}</span>
                  <span className="font-mono">
                    {formatUsd(unitSpend.spent_usd)} · {formatCount(unitSpend.model_calls)} panggilan
                  </span>
                </li>
              ))}
            </ul>
          ) : null}
          <p className="text-xs text-slate-400" data-testid="video-spend">
            {`Video otomatis punya batas sendiri dan tidak termasuk angka di atas: hari ini ${formatUsd(usage.data.videos_spent_today_usd)} dari ${formatUsd(usage.data.videos_daily_budget_usd)}.`}
          </p>
          {withEvals ? <EvalSpend /> : null}
        </div>
      )}
    </Panel>
  );
}

export function AgentsView() {
  const { hasAnyBu, hasGlobal, hasInBu } = useSession();
  const { selected } = useBusinessUnit();
  const canRead = hasAnyBu(PERMISSIONS.agentsRead);
  const canManage = hasGlobal(PERMISSIONS.agentsManage);
  const canReadUsage = hasGlobal(PERMISSIONS.agentUsageRead);
  const canReadRuns =
    selected === 'all' ? hasAnyBu(PERMISSIONS.agentRunsRead) : hasInBu(PERMISSIONS.agentRunsRead, selected);
  const agents = useApiResource<{ items: AgentInfo[] }>(canRead ? '/api/v1/agents' : null, undefined, {
    keepPreviousData: true,
  });

  if (!canRead) {
    return (
      <>
        <PageHeader title="AI Agents Office" />
        <Forbidden message="Anda belum memiliki akses untuk melihat AI agents." />
      </>
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="AI Agents Office"
        description="Agent hanya mengusulkan; backend memvalidasi setiap usulan, dan tindakan berisiko menunggu persetujuan manusia."
      />
      <div className="grid gap-4 xl:grid-cols-2">
        <KillSwitchPanel canManage={canManage} />
        {canReadUsage ? <UsagePanel withEvals={hasGlobal(PERMISSIONS.agentEvalsRead)} /> : null}
      </div>
      {agents.loading && !agents.data ? (
        <LoadingState label="Memuat agent…" />
      ) : !agents.data ? (
        <ErrorBanner message={describeApiError(agents.error)} />
      ) : agents.data.items.length === 0 ? (
        <EmptyState>Belum ada agent terdaftar.</EmptyState>
      ) : (
        agents.data.items.map((agent) => (
          <AgentCard key={agent.key} agent={agent} canManage={canManage} onChanged={agents.reload} />
        ))
      )}
      <Panel title="Run agent" titleId="runs-heading">
        {canReadRuns ? (
          <RunsList businessUnitId={selected === 'all' ? undefined : selected} />
        ) : (
          <EmptyState>Anda tidak memiliki akses untuk melihat run agent di unit ini.</EmptyState>
        )}
      </Panel>
    </div>
  );
}
