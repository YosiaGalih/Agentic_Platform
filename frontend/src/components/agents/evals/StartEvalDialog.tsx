'use client';

import { useId, useRef, useState } from 'react';

import { api, fieldErrorsByName } from '@/lib/api';
import { formatUsd } from '@/lib/agentFormat';
import { ceilToCent, describeEvalError, isMoreUsd, mostUsd, parseCap, suiteLabel, sumUsd } from '@/lib/evalFormat';
import { fieldErrorText } from '@/lib/fieldErrors';
import type { AgentEval, AgentEvalSuites } from '@/lib/types';

import { QuoteDialog } from '../../clients/QuoteDialog';
import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass } from '../../ui';
import { SimulationChip } from './EvalTable';

export interface EvalChoice {
  suites: string[];
  cap: string;
}

/**
 * What to know about a limit before it stops the evaluation: the worker keeps the most one call can cost free before each
 * call, so a small limit pays for none and a limit equal to the estimate stops a little early.
 */
function capAdvice(suites: AgentEvalSuites, estimate: string, largestCall: string, cap: string | null): string | null {
  const switchedOff = !isMoreUsd(suites.daily_budget_usd, '0');
  if (!switchedOff && isMoreUsd(largestCall, suites.remaining_today_usd)) {
    return `Sisa batas hari ini tidak cukup untuk satu panggilan (paling mahal ${formatUsd(ceilToCent(largestCall))}). Coba lagi besok.`;
  }
  if (cap === null) {
    return null;
  }
  if (isMoreUsd(largestCall, cap)) {
    return `Isi paling sedikit ${formatUsd(ceilToCent(largestCall))}: sebesar itu biaya paling mahal satu panggilan, dan jumlahnya harus tersedia sebelum tiap panggilan.`;
  }
  const enough = ceilToCent(sumUsd([estimate, largestCall]));
  return isMoreUsd(enough, cap)
    ? `Agar semua kasus selesai, isi paling sedikit ${formatUsd(enough)}: perkiraan biaya ditambah ruang untuk satu panggilan termahal. Evaluasi yang berhenti di tengah jalan tidak dianggap lulus.`
    : null;
}

/**
 * What to evaluate and what it may cost. The real model asks for a limit of at least one cent; the simulator costs
 * nothing, so it asks for none. The API needs an MFA step-up of at most 15 minutes: on `STEP_UP_REQUIRED` the API client
 * signs the Owner in again and returns to this page, whose address holds the choice (`onChange`).
 */
export function StartEvalDialog({
  suites,
  simulated,
  choice,
  onChange,
  onCancel,
  onStarted,
}: {
  suites: AgentEvalSuites;
  simulated: boolean;
  choice: EvalChoice;
  onChange: (choice: EvalChoice) => void;
  onCancel: () => void;
  onStarted: (started: AgentEval) => void;
}) {
  // One request, one key: a retry after a lost answer finds the evaluation it started; another choice is another one.
  const pending = useRef<{ body: string; key: string }>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const cancelButton = useRef<HTMLButtonElement>(null);
  const capId = useId();

  const chosen = suites.items.filter((item) => choice.suites.includes(item.suite));
  const calls = chosen.reduce((total, item) => total + item.calls, 0);
  const estimate = sumUsd(chosen.map((item) => item.estimated_cost_usd));
  const cap = simulated ? '0' : parseCap(choice.cap);
  const largestCall = mostUsd(chosen.map((item) => item.largest_call_usd));
  const advice = simulated || chosen.length === 0 ? null : capAdvice(suites, estimate, largestCall, cap);
  const tooSmall = cap !== null && isMoreUsd(largestCall, cap);
  const capError = fieldErrorText(fieldErrorsByName(error).max_cost_usd);

  async function start() {
    if (chosen.length === 0 || cap === null || tooSmall) {
      return;
    }
    const body = { suites: chosen.map((item) => item.suite), max_cost_usd: cap };
    const text = JSON.stringify(body);
    if (pending.current?.body !== text) {
      pending.current = { body: text, key: crypto.randomUUID() };
    }
    setBusy(true);
    setError(undefined);
    try {
      onStarted(await api.post<AgentEval>('/api/v1/agent-evals', body, { idempotencyKey: pending.current.key }));
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  function toggle(suite: string) {
    const next = choice.suites.includes(suite) ? choice.suites.filter((item) => item !== suite) : [...choice.suites, suite];
    onChange({ ...choice, suites: next });
  }

  return (
    <QuoteDialog title="Mulai evaluasi AI" testId="start-eval-dialog" busy={busy} onCancel={onCancel} cancelButton={cancelButton}>
      {() => (
        <form
          className="space-y-4 text-sm text-slate-300"
          noValidate
          onSubmit={(event) => {
            event.preventDefault();
            void start();
          }}
        >
          <fieldset>
            <legend className={labelClass}>Suite</legend>
            <ul className="grid gap-1 sm:grid-cols-2">
              {suites.items.map((item) => (
                <li key={item.suite}>
                  <label className="flex items-start gap-2 rounded-md px-1 py-1 hover:bg-white/5">
                    <input
                      type="checkbox"
                      className="mt-0.5"
                      checked={choice.suites.includes(item.suite)}
                      onChange={() => toggle(item.suite)}
                      disabled={busy}
                    />
                    <span>
                      {suiteLabel(item.suite)}
                      <span className="block text-xs text-slate-500">
                        {`${item.calls} panggilan`}
                        {simulated ? null : `, ±${formatUsd(item.estimated_cost_usd)}`}
                      </span>
                    </span>
                  </label>
                </li>
              ))}
            </ul>
          </fieldset>
          <p className="font-medium text-white" data-testid="eval-estimate" aria-live="polite">
            {chosen.length === 0 ? 'Pilih suite untuk melihat perkiraannya.' : `${calls} panggilan, perkiraan ${formatUsd(estimate)}`}
          </p>
          {simulated ? (
            <p className="flex flex-wrap items-center gap-2 text-xs text-slate-400">
              <SimulationChip />
              Tanpa biaya. Hasilnya hanya membuktikan pemasangan, bukan mutu model asli.
            </p>
          ) : (
            <div>
              <label htmlFor={capId} className={labelClass}>
                Biaya maksimal (US$)
              </label>
              <input
                id={capId}
                className={inputClass}
                inputMode="decimal"
                autoComplete="off"
                maxLength={6}
                value={choice.cap}
                onChange={(event) => onChange({ ...choice, cap: event.target.value })}
                disabled={busy}
                aria-invalid={capError ? true : undefined}
                aria-describedby={`${capId}-hint`}
              />
              <p id={`${capId}-hint`} className="mt-1 text-xs text-slate-400">
                {`Evaluasi berhenti sebelum melewati angka ini. Sisa batas hari ini ${formatUsd(suites.remaining_today_usd)}.`}
              </p>
              <FieldHint id={`${capId}-error`} error={capError} />
              {advice ? (
                <p className="mt-1 text-xs text-amber-200" data-testid="eval-cap-advice">
                  {advice}
                </p>
              ) : null}
            </div>
          )}
          <p className="text-xs text-slate-400">
            Tidak ada usulan model yang dijalankan. Memulai evaluasi memerlukan verifikasi MFA terbaru (paling lama 15 menit); bila perlu Anda masuk ulang lalu
            kembali ke dialog ini.
          </p>
          {error && !capError ? <ErrorBanner message={describeEvalError(error)} /> : null}
          <div className="flex flex-wrap justify-end gap-2">
            <button ref={cancelButton} type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
              Batal
            </button>
            <button type="submit" className={buttonClass.primary} disabled={busy || chosen.length === 0 || cap === null || tooSmall}>
              {busy ? 'Memulai…' : 'Mulai evaluasi'}
            </button>
          </div>
        </form>
      )}
    </QuoteDialog>
  );
}
