'use client';

import { useRef, useState, type ReactNode } from 'react';

import { api, ApiError } from '@/lib/api';
import { formatUsd } from '@/lib/agentFormat';
import { automationInfo, describeAutomationError, stageLabel, type AutomationCommand } from '@/lib/automationFormat';
import type { Automation } from '@/lib/types';

import { QuoteDialog } from '../../clients/QuoteDialog';
import { buttonClass, ErrorBanner } from '../../ui';

const COMMANDS: Record<AutomationCommand, { title: string; confirm: string; done: (name: string) => string }> = {
  'start-trial': { title: 'Mulai uji coba', confirm: 'Mulai uji coba', done: (name) => `Uji coba “${name}” dimulai.` },
  activate: { title: 'Aktifkan', confirm: 'Aktifkan', done: (name) => `“${name}” sekarang aktif.` },
  renew: { title: 'Perpanjang izin', confirm: 'Perpanjang 90 hari', done: (name) => `Izin “${name}” diperpanjang 90 hari.` },
};

function whatHappens(automation: Automation, command: AutomationCommand): ReactNode[] {
  const lines: ReactNode[] = [];
  if (command === 'start-trial') {
    lines.push('Otomatisasi berjalan sesuai jadwalnya, tetapi hasilnya hanya diberitahukan kepada Anda.');
    if (automation.uses_ai) {
      lines.push('Tugas yang dibuatnya tetap terlihat di daftar tugas unit, dengan tanda “Uji coba”.');
    }
    if (automation.stage === 'SUSPENDED') {
      lines.push('Bukti dari uji coba sebelumnya tidak dihitung lagi.');
    }
  }
  if (command === 'activate') {
    lines.push(`Hasilnya diberitahukan kepada ${automationInfo(automation.key)?.audience ?? 'Owner dan orang yang berhak di unitnya'}.`);
  }
  if (command === 'renew' && automation.stage === 'SUSPENDED' && automation.stage_before_suspension) {
    lines.push(`Otomatisasi menyala lagi dan kembali ke tahap ${stageLabel(automation.stage_before_suspension)}.`);
  }
  if (automation.daily_cost_usd !== null) {
    lines.push(`Biaya AI-nya dibatasi ${formatUsd(automation.daily_cost_usd)} per hari, di dalam budget AI harian.`);
  }
  lines.push('Berjalan atas nama Anda. Izin ini berlaku 90 hari sejak verifikasi MFA Anda, dan berhenti bila Anda bukan Owner lagi.');
  lines.push('Bisa dimatikan kapan saja dengan satu klik.');
  return lines;
}

/**
 * The Owner's consent to a stage. The API takes it with an MFA step-up of at most 15 minutes and checks the
 * evaluation and the evidence again; the version is the one this dialog opened on, so consent never reaches an
 * automation that changed meanwhile (`onChanged`).
 */
export function StageDialog({
  automation,
  command,
  onCancel,
  onDone,
  onChanged,
}: {
  automation: Automation;
  command: AutomationCommand;
  onCancel: () => void;
  onDone: (notice: string) => void;
  onChanged: (message: string) => void;
}) {
  const [opened] = useState(automation);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const cancelButton = useRef<HTMLButtonElement>(null);
  const texts = COMMANDS[command];

  async function confirm() {
    setBusy(true);
    setError(undefined);
    try {
      await api.post<Automation>(`/api/v1/automations/${encodeURIComponent(opened.key)}/${command}`, { version: opened.version });
      onDone(texts.done(opened.name));
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === 'AUTOMATION_STAGE_CHANGED') {
        onChanged(describeAutomationError(caught));
        return;
      }
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <QuoteDialog title={`${texts.title}: ${opened.name}`} testId="stage-dialog" busy={busy} onCancel={onCancel} cancelButton={cancelButton}>
      {() => (
        <>
          <ul className="list-disc space-y-1 pl-5 text-sm text-slate-300">
            {whatHappens(opened, command).map((line, index) => (
              <li key={index}>{line}</li>
            ))}
          </ul>
          <p className="text-xs text-slate-400">Memerlukan verifikasi MFA terbaru. Bila diminta masuk lagi, Anda kembali ke dialog ini.</p>
          {error ? <ErrorBanner message={describeAutomationError(error)} /> : null}
          <div className="flex justify-end gap-3">
            <button ref={cancelButton} type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
              Batal
            </button>
            <button type="button" className={buttonClass.primary} onClick={() => void confirm()} disabled={busy}>
              {busy ? 'Memproses…' : texts.confirm}
            </button>
          </div>
        </>
      )}
    </QuoteDialog>
  );
}
