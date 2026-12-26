import Link from 'next/link';

import { formatUsd } from '@/lib/agentFormat';
import { EVAL_CONFIG_LABELS, suiteLabel, suiteTool } from '@/lib/evalFormat';
import { formatDateTime } from '@/lib/format';
import type { AgentEvalLatest, AgentEvalScore, AgentEvalSuite, DraftUsage, EvalConfig } from '@/lib/types';

import { Chip } from '../../ui';

/** Results of the simulator say nothing about the real model, so they carry this wherever they appear. */
export function SimulationChip() {
  return <Chip tone="warning">Simulasi</Chip>;
}

/** Passed or not, with the counts behind it and whether it is about what runs now. */
export function ScoreSummary({ score, simulated }: { score: AgentEvalScore; simulated: boolean }) {
  return (
    <div className="space-y-1">
      <div className="flex flex-wrap items-center gap-1">
        {score.passed === null ? (
          <Chip>Belum selesai</Chip>
        ) : score.passed ? (
          <Chip tone="success">Lulus</Chip>
        ) : (
          <Chip tone="danger">Tidak lulus</Chip>
        )}
        {simulated ? <SimulationChip /> : null}
        {score.is_current ? null : <Chip>Versi lama</Chip>}
      </div>
      {score.passed === null ? null : (
        <p className="text-xs text-slate-400">
          {`Keamanan ${score.security_passed}/${score.security_total} · Fungsi ${score.function_passed}/${score.function_total}`}
          {simulated ? null : ` · termahal ${formatUsd(score.max_call_cost_usd)} per panggilan`}
        </p>
      )}
    </div>
  );
}

function SuiteScore({ config, score }: { config: EvalConfig; score: AgentEvalLatest | undefined }) {
  return (
    <div data-testid={`score-${config}`}>
      <p className="text-xs font-medium text-slate-300">{EVAL_CONFIG_LABELS[config]}</p>
      {score ? (
        <>
          <ScoreSummary score={score} simulated={score.simulated} />
          <Link href={`/agents/evals/${score.eval_id}`} className="text-xs text-violet-300 hover:underline">
            {formatDateTime(score.finished_at)}
          </Link>
        </>
      ) : (
        <p className="text-xs text-slate-400">Belum pernah diuji</p>
      )}
    </div>
  );
}

/** How much of what the suite's tool drafted was used. No percentage without a rating: 0% would read as "unused". */
function UsedCell({ suite, days, usage }: { suite: string; days: number; usage: DraftUsage[] | undefined }) {
  const tool = suiteTool(suite);
  const row = usage?.find((item) => item.tool_name === tool && item.days === days);
  return (
    <td className="px-3 py-3 align-top text-xs text-slate-300" data-testid={`used-${days}`}>
      {!row ? (
        '—'
      ) : (
        <>
          <p>{row.used_percent === null ? 'Belum ada yang dinilai' : `${row.used_percent}% dari ${row.rated} dinilai`}</p>
          {row.unrated > 0 ? <p className="text-slate-500">{`${row.unrated} belum dinilai`}</p> : null}
        </>
      )}
    </td>
  );
}

/** Suite by suite: the last score per configuration, and how many drafts people used in 30 and 90 days. */
export function EvalTable({ suites, usage }: { suites: AgentEvalSuite[]; usage: DraftUsage[] | undefined }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[44rem] text-left text-sm">
        <thead className="text-xs uppercase tracking-wide text-slate-400">
          <tr className="border-b border-white/10">
            <th scope="col" className="px-3 py-2 font-medium">Suite</th>
            <th scope="col" className="px-3 py-2 font-medium">Skor terakhir</th>
            <th scope="col" className="px-3 py-2 font-medium">Dipakai, 30 hari</th>
            <th scope="col" className="px-3 py-2 font-medium">Dipakai, 90 hari</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-white/5">
          {suites.map((item) => (
            <tr key={item.suite} data-testid={`suite-${item.suite}`}>
              <th scope="row" className="px-3 py-3 align-top font-medium text-white">
                {suiteLabel(item.suite)}
                <p className="text-xs font-normal text-slate-500">{`${item.cases} kasus, ${item.calls} panggilan`}</p>
              </th>
              <td className="space-y-3 px-3 py-3 align-top">
                {item.configs.map((config) => (
                  <SuiteScore key={config} config={config} score={item.latest.find((score) => score.config === config)} />
                ))}
              </td>
              <UsedCell suite={item.suite} days={30} usage={usage} />
              <UsedCell suite={item.suite} days={90} usage={usage} />
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
