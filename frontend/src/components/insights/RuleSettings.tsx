'use client';

import { useId, useState } from 'react';

import { api, ApiError, fieldErrorsByName } from '@/lib/api';
import { fieldErrorText } from '@/lib/fieldErrors';
import { useApiResource } from '@/lib/hooks';
import { describeInsightError, insightUnitLabel, LEVEL_TONES, RULE_INFO, ruleLabel } from '@/lib/insightFormat';
import type { InsightRule } from '@/lib/types';

import { buttonClass, Chip, ErrorBanner, FieldHint, inputClass, LoadingState, Panel } from '../ui';

const RULES_PATH = '/api/v1/insights/rules';

/** One rule: on or off, and its threshold when it takes one. */
function RuleRow({
  rule,
  canManage,
  reloading,
  onChanged,
}: {
  rule: InsightRule;
  canManage: boolean;
  /** The version shown may be the one just replaced, so nothing is saved with it. */
  reloading: boolean;
  onChanged: () => void;
}) {
  // What the Owner typed; null shows what is saved, so a reload brings in a newer value.
  const [draft, setDraft] = useState<{ enabled: boolean; threshold: string } | null>(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [outOfRange, setOutOfRange] = useState(false);
  const inputId = useId();

  const { minimum, maximum } = rule;
  const takesThreshold = minimum !== null && maximum !== null;
  const shown = draft ?? { enabled: rule.enabled, threshold: rule.threshold === null ? '' : String(rule.threshold) };
  const words = RULE_INFO[rule.rule]?.threshold ?? ['Ambang', ''];
  const label = ruleLabel(rule.rule);
  const hint = outOfRange ? `Isi bilangan bulat dari ${minimum} sampai ${maximum}.` : fieldErrorText(fieldErrorsByName(error).threshold);

  function edit(change: Partial<typeof shown>) {
    setDraft({ ...shown, ...change });
    setSaved(false);
    setOutOfRange(false);
    setError(undefined);
  }

  async function save() {
    const threshold = takesThreshold ? Number(shown.threshold) : null;
    if (takesThreshold && (!/^\d{1,3}$/.test(shown.threshold) || Number(shown.threshold) < minimum || Number(shown.threshold) > maximum)) {
      setOutOfRange(true);
      return;
    }
    setBusy(true);
    setSaved(false);
    setError(undefined);
    try {
      await api.put<InsightRule>(RULES_PATH, { rule: rule.rule, enabled: shown.enabled, threshold, version: rule.version });
      setSaved(true);
      onChanged();
    } catch (caught) {
      setError(caught);
      if (caught instanceof ApiError && caught.code === 'VERSION_CONFLICT') {
        setDraft(null);
        onChanged();
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="space-y-2 py-3 text-sm" data-testid="rule" data-rule={rule.rule}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <label className="flex min-w-0 items-center gap-2 font-medium text-white">
          <input type="checkbox" checked={shown.enabled} disabled={!canManage || busy} onChange={(event) => edit({ enabled: event.target.checked })} />
          {label}
          <Chip tone={LEVEL_TONES[rule.level]}>{rule.level}</Chip>
          <span className="text-xs font-normal text-slate-400">{insightUnitLabel(rule.business_unit_code)}</span>
        </label>
        <div className="flex flex-wrap items-center gap-2 text-xs text-slate-300">
          {takesThreshold ? (
            <>
              <label htmlFor={inputId}>{words[0]}</label>
              <div className="w-16">
                <input
                  id={inputId}
                  className={inputClass}
                  inputMode="numeric"
                  autoComplete="off"
                  maxLength={3}
                  value={shown.threshold}
                  disabled={!canManage || busy}
                  onChange={(event) => edit({ threshold: event.target.value })}
                  aria-invalid={hint ? true : undefined}
                  aria-describedby={`${inputId}-bounds${hint ? ` ${inputId}-error` : ''}`}
                />
              </div>
              <span>{words[1]}</span>
              <span id={`${inputId}-bounds`} className="text-slate-500">{`(${minimum}–${maximum}, bawaan ${rule.default})`}</span>
            </>
          ) : null}
          {canManage ? (
            <button type="button" className={buttonClass.secondary} disabled={busy || reloading} aria-label={`Simpan: ${label}`} onClick={() => void save()}>
              {busy ? 'Menyimpan…' : 'Simpan'}
            </button>
          ) : null}
        </div>
      </div>
      <FieldHint id={`${inputId}-error`} error={hint} />
      {saved ? (
        <p role="status" className="text-xs text-emerald-200">
          Tersimpan.
        </p>
      ) : null}
      {error && !hint ? <ErrorBanner message={describeInsightError(error)} /> : null}
    </li>
  );
}

/** Which recommendations appear and from which threshold, for every Owner. Loaded when somebody opens it. */
export function RuleSettings({ canManage, onChanged }: { canManage: boolean; onChanged: () => void }) {
  const [open, setOpen] = useState(false);
  const rules = useApiResource<{ items: InsightRule[] }>(open ? RULES_PATH : null, undefined, { keepPreviousData: true });

  function changed() {
    rules.reload();
    onChanged();
  }

  return (
    <Panel
      title="Aturan rekomendasi"
      titleId="rules-heading"
      actions={
        <button type="button" className={buttonClass.secondary} aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? 'Tutup' : 'Atur aturan'}
        </button>
      }
    >
      <p className="text-xs text-slate-400">Rekomendasi disusun dari catatan aplikasi dengan aturan pasti, tanpa AI. Perubahan aturan berlaku untuk semua Owner dan tercatat.</p>
      {!open ? null : rules.error ? (
        <ErrorBanner message={describeInsightError(rules.error)} />
      ) : !rules.data ? (
        <LoadingState label="Memuat aturan…" />
      ) : (
        <ul className="mt-2 divide-y divide-white/5">
          {rules.data.items.map((rule) => (
            <RuleRow key={rule.rule} rule={rule} canManage={canManage} reloading={rules.loading} onChanged={changed} />
          ))}
        </ul>
      )}
    </Panel>
  );
}
