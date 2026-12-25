'use client';

import { useId, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';

import { api } from '@/lib/api';
import { label, tone } from '@/lib/assetFormat';
import { useFocusTrap } from '@/lib/focus';
import { useApiResource } from '@/lib/hooks';
import { visibleText } from '@/lib/safeText';
import {
  attestationText,
  CHECK_RESULT_LABELS,
  CHECK_RESULT_TONES,
  checkMessage,
  CHECKLIST_DISCLAIMER,
  describeStockError,
  platformLabel,
} from '@/lib/stockFormat';
import type { StockChecklist, StockItemDetail, StockPlatformKey, StockSubmissionDetail } from '@/lib/types';

import { buttonClass, Chip, ErrorBanner, LoadingState } from '../ui';

/**
 * Asks an approver to let this item go to one marketplace (DESIGN section 5.6). It shows the checklist the API
 * computes now and asks the person to check every attestation; the request carries the metadata version and
 * rule set version shown here, so the API refuses it (`METADATA_CHANGED`, `RULES_CHANGED`) when either moved
 * meanwhile, and checks the rights gate, the checklist and the attestations again. One idempotency key per
 * distinct request: a retry of the same request is answered with the same submission.
 */
export function RequestApprovalDialog({
  item,
  platformKey,
  onCancel,
  onRequested,
}: {
  item: StockItemDetail;
  platformKey: StockPlatformKey | string;
  onCancel: () => void;
  onRequested: (submission: StockSubmissionDetail) => void;
}) {
  const checklist = useApiResource<StockChecklist>(`/api/v1/stock/items/${item.id}/checklist`, { platform: platformKey });
  const [checked, setChecked] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const pending = useRef<{ body: string; key: string } | null>(null);
  const titleId = useId();
  const panel = useRef<HTMLDivElement>(null);
  useFocusTrap(panel);

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === 'Escape' && !busy) {
      event.stopPropagation();
      onCancel();
    }
  }

  const data = checklist.data;
  const required = data?.attestations_required ?? [];
  const allChecked = required.every((code) => checked[code] === true);
  const ready = Boolean(data && data.passed && data.metadata_version_id && allChecked);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!data || !data.metadata_version_id) {
      return;
    }
    const body = {
      item_id: item.id,
      platform_key: platformKey,
      metadata_version_id: data.metadata_version_id,
      rule_set_version: data.rule_set_version,
      attestations: Object.fromEntries(required.map((code) => [code, checked[code] === true])),
    };
    const serialized = JSON.stringify(body);
    if (pending.current?.body !== serialized) {
      pending.current = { body: serialized, key: crypto.randomUUID() };
    }
    setBusy(true);
    setError(undefined);
    try {
      onRequested(await api.post<StockSubmissionDetail>('/api/v1/stock/submissions', body, { idempotencyKey: pending.current.key }));
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto bg-black/70 p-4" onKeyDown={onKeyDown}>
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className="max-h-[90vh] w-full max-w-2xl space-y-4 overflow-y-auto rounded-xl border border-white/10 bg-slate-900 p-6 shadow-2xl"
        data-testid="request-dialog"
      >
        <h2 id={titleId} className="text-lg font-semibold text-white">
          Minta persetujuan untuk {platformLabel(platformKey)}
        </h2>
        <p className="text-sm text-slate-300">
          Penyetuju (Owner atau Administrator) meninjau file, metadata, atestasi, dan checklist ini sebelum Anda boleh mengunggahnya ke
          marketplace.
        </p>
        {checklist.loading ? (
          <LoadingState label="Memeriksa checklist…" />
        ) : !data ? (
          <ErrorBanner message={describeStockError(checklist.error)} />
        ) : (
          <form onSubmit={(event) => void submit(event)} className="space-y-4" noValidate>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <Chip tone={data.passed ? 'success' : 'danger'}>
                {data.passed ? 'Semua pemeriksaan otomatis lulus' : 'Checklist belum lulus: perbaiki dulu item ini'}
              </Chip>
              <p className="text-xs text-slate-400">Aturan {visibleText(data.rule_set_version)}</p>
            </div>
            <ul className="divide-y divide-white/5 rounded-lg border border-white/10">
              {data.items
                .filter((entry) => entry.kind !== 'ATTEST')
                .map((entry, index) => (
                  <li key={`${entry.code}:${index}`} className="flex flex-wrap items-start justify-between gap-2 px-3 py-2 text-sm">
                    <span className="min-w-0 text-slate-100">{checkMessage(entry)}</span>
                    <Chip tone={tone(CHECK_RESULT_TONES, entry.result)}>{visibleText(label(CHECK_RESULT_LABELS, entry.result))}</Chip>
                  </li>
                ))}
            </ul>
            {required.length > 0 ? (
              <fieldset className="space-y-2">
                <legend className="text-sm font-medium text-white">Saya menyatakan bahwa:</legend>
                {required.map((code) => (
                  <label key={code} className="flex items-start gap-2 text-sm text-slate-200">
                    <input
                      type="checkbox"
                      className="mt-1"
                      checked={checked[code] === true}
                      onChange={(event) => setChecked((current) => ({ ...current, [code]: event.target.checked }))}
                    />
                    <span>{attestationText(code, data.items)}</span>
                  </label>
                ))}
              </fieldset>
            ) : null}
            <p className="text-xs text-slate-400">{CHECKLIST_DISCLAIMER}</p>
            {error ? <ErrorBanner message={describeStockError(error)} /> : null}
            <div className="flex flex-wrap justify-end gap-2">
              <button type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
                Batal
              </button>
              <button type="submit" className={buttonClass.primary} disabled={busy || !ready}>
                {busy ? 'Mengirim…' : 'Kirim ke penyetuju'}
              </button>
            </div>
          </form>
        )}
        {!data && !checklist.loading ? (
          <div className="flex justify-end">
            <button type="button" className={buttonClass.secondary} onClick={onCancel}>
              Tutup
            </button>
          </div>
        ) : null}
      </div>
    </div>
  );
}
