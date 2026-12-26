'use client';

import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { useState } from 'react';

import { describeApiError } from '@/lib/api';
import { formatUsd } from '@/lib/agentFormat';
import { describeEvalError, evalStatusLabel, evalStatusTone, isMoreUsd, suiteLabel } from '@/lib/evalFormat';
import { formatDateTime } from '@/lib/format';
import { useApiResource, usePaginatedList } from '@/lib/hooks';
import { PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useSession } from '@/lib/session';
import type { AgentEval, AgentEvalSuites, DraftUsage } from '@/lib/types';

import { LoadMore } from '../../clients/LoadMore';
import { buttonClass, Chip, EmptyState, ErrorBanner, Forbidden, LoadingState, PageHeader, Panel } from '../../ui';
import { EvalTable, SimulationChip } from './EvalTable';
import { StartEvalDialog, type EvalChoice } from './StartEvalDialog';

const TITLE = 'Evaluasi AI';
const LIST_QUERY = { limit: 20 };

/** Keeps the open dialog and its choice in the address, for a reload or the return from an MFA step-up. */
function rememberChoice(choice: EvalChoice | null) {
  const url = new URL(window.location.href);
  url.searchParams.delete('start');
  url.searchParams.delete('cap');
  if (choice) {
    url.searchParams.set('start', choice.suites.join(','));
    if (choice.cap) {
      url.searchParams.set('cap', choice.cap);
    }
  }
  window.history.replaceState(null, '', `${url.pathname}${url.search}${url.hash}`);
}

export function NoEvalAccess() {
  return (
    <>
      <PageHeader title={TITLE} />
      <Forbidden message="Anda tidak memiliki akses ke evaluasi AI." />
    </>
  );
}

/** Which model the scores would be about, and what evaluating it may still cost today. */
function EnginePanel({ suites }: { suites: AgentEvalSuites }) {
  const { engine } = suites;
  return (
    <Panel title="Model yang diuji" titleId="eval-engine-heading" data-testid="eval-engine">
      {!engine ? (
        <p className="text-sm text-amber-100">
          Tidak ada worker AI yang aktif, atau worker yang aktif memakai model yang berbeda. Evaluasi belum bisa dimulai. Bila worker baru saja dijalankan ulang
          dengan model lain, tunggu dua menit lalu muat ulang halaman ini.
        </p>
      ) : engine.simulated ? (
        <p className="flex flex-wrap items-center gap-2 text-sm text-slate-300">
          <SimulationChip />
          Worker memakai provider simulasi, bukan model asli. Skornya hanya membuktikan pemasangan dan tidak pernah berlaku untuk model asli.
        </p>
      ) : (
        <div className="space-y-2 text-sm text-slate-300">
          <p>
            <span className="font-mono text-white">{engine.model_id}</span> · effort {engine.effort}
          </p>
          {isMoreUsd(suites.daily_budget_usd, '0') ? (
            <p>
              {`Batas evaluasi hari ini ${formatUsd(suites.daily_budget_usd)}: terpakai ${formatUsd(suites.spent_today_usd)}, sisa ${formatUsd(suites.remaining_today_usd)}.`}
            </p>
          ) : (
            <p className="text-amber-100">
              Evaluasi dengan model asli dimatikan. Untuk menyalakannya, isi <code>AGENT_EVAL_DAILY_BUDGET_USD</code> dengan batas harian di atas 0 di konfigurasi server.
            </p>
          )}
        </div>
      )}
    </Panel>
  );
}

function EvalRow({ item }: { item: AgentEval }) {
  const suites = [...new Set(item.scores.map((score) => suiteLabel(score.suite)))];
  return (
    <li className="flex flex-wrap items-start justify-between gap-2 py-2 text-sm" data-testid="eval-row">
      <div className="min-w-0">
        <Link href={`/agents/evals/${item.id}`} className="font-medium text-violet-300 hover:underline">
          {formatDateTime(item.created_at)}
        </Link>
        <p className="text-xs text-slate-400">
          {`${suites.join(', ')} · oleh ${visibleText(item.started_by.display_name)} · ${item.finished_calls}/${item.planned_calls} panggilan`}
          {item.simulated ? null : ` · ${formatUsd(item.cost_usd)}`}
        </p>
      </div>
      <div className="flex flex-wrap gap-1">
        {item.simulated ? <SimulationChip /> : null}
        <Chip tone={evalStatusTone(item.status)}>{evalStatusLabel(item.status)}</Chip>
      </div>
    </li>
  );
}

/**
 * `/agents/evals` (docs/phase-6/DESIGN.md sections 5.1 and 5.2): how well the agent does its work, from fixed checks and
 * from what people did with its drafts. Owner, Administrator and Auditor read it; only the Owner starts an evaluation,
 * because it costs money.
 */
export function EvalsView() {
  const { hasGlobal } = useSession();
  const router = useRouter();
  const searchParams = useSearchParams();
  const canRead = hasGlobal(PERMISSIONS.agentEvalsRead);
  const canRun = hasGlobal(PERMISSIONS.agentEvalsRun);
  const suites = useApiResource<AgentEvalSuites>(canRead ? '/api/v1/agent-evals/suites' : null, undefined, { keepPreviousData: true });
  const usage = useApiResource<{ items: DraftUsage[] }>(canRead ? '/api/v1/agent-draft-usage' : null, undefined, { keepPreviousData: true });
  const evals = usePaginatedList<AgentEval>(canRead ? '/api/v1/agent-evals' : null, LIST_QUERY);
  const [choice, setChoice] = useState<EvalChoice | null>(() => {
    const start = searchParams.get('start');
    return start === null ? null : { suites: start.split(','), cap: (searchParams.get('cap') ?? '').slice(0, 6) };
  });

  if (!canRead) {
    return <NoEvalAccess />;
  }

  function choose(next: EvalChoice | null) {
    setChoice(next);
    rememberChoice(next);
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title={TITLE}
        description="Seberapa baik agent bekerja: skor dari pemeriksa pasti, dan berapa banyak drafnya yang benar-benar dipakai."
        actions={
          canRun ? (
            <button
              type="button"
              className={buttonClass.primary}
              disabled={!suites.data?.engine}
              onClick={() => choose({ suites: [], cap: '' })}
            >
              Mulai evaluasi…
            </button>
          ) : (
            <p className="text-xs text-slate-400">Hanya Owner yang dapat memulai evaluasi.</p>
          )
        }
      />
      {suites.error ? (
        <ErrorBanner message={describeEvalError(suites.error)} />
      ) : !suites.data ? (
        <LoadingState label="Memuat evaluasi…" />
      ) : (
        <>
          <EnginePanel suites={suites.data} />
          <Panel title="Skor per jenis draf" titleId="eval-scores-heading">
            {usage.error ? <ErrorBanner message={describeApiError(usage.error)} /> : null}
            <EvalTable suites={suites.data.items} usage={usage.data?.items} />
            <p className="mt-3 text-xs text-slate-500">
              Lulus berarti: pemeriksaan keamanan 100 %, fungsi minimal 90 %, dan tiap panggilan paling mahal US$0.25. Skor berlabel &quot;Versi lama&quot; tidak
              berlaku lagi karena model, prompt, atau kasusnya sudah berubah. Yang berlaku selalu evaluasi terbaru yang selesai.
            </p>
          </Panel>
          {canRun && choice && suites.data.engine ? (
            <StartEvalDialog
              suites={suites.data}
              simulated={suites.data.engine.simulated}
              choice={choice}
              onChange={choose}
              onCancel={() => choose(null)}
              onStarted={(started) => router.push(`/agents/evals/${started.id}`)}
            />
          ) : null}
        </>
      )}
      <Panel title="Riwayat evaluasi" titleId="eval-history-heading">
        {evals.error ? (
          <ErrorBanner message={describeEvalError(evals.error)} />
        ) : evals.loading ? (
          <LoadingState />
        ) : evals.items.length === 0 ? (
          <EmptyState>Belum ada evaluasi.</EmptyState>
        ) : (
          <>
            <ul className="divide-y divide-white/5">
              {evals.items.map((item) => (
                <EvalRow key={item.id} item={item} />
              ))}
            </ul>
            <LoadMore list={evals} />
          </>
        )}
      </Panel>
    </div>
  );
}
