'use client';

import { useState } from 'react';

import { visibleText } from '@/lib/safeText';
import type { ClientProject } from '@/lib/types';

import { ReasonDialog } from './ReasonDialog';

/**
 * The Owner cancels a client project (DESIGN section 5.12). The dialog names every effect before anything is
 * sent, starts on "Batal", sends one key per dialog (a retry returns the cancelled project) and the API asks
 * for a step-up; the page keeps the dialog in the address so the sign-in returns to it.
 */
export function CancelProjectDialog({
  project,
  onCancel,
  onCancelled,
}: {
  project: ClientProject;
  onCancel: () => void;
  onCancelled: (project: ClientProject) => void;
}) {
  const [idempotencyKey] = useState(() => crypto.randomUUID());
  return (
    <ReasonDialog<ClientProject>
      title={`Batalkan proyek ${visibleText(project.code)}`}
      testId="cancel-project-dialog"
      path={`/api/v1/client-projects/${project.id}/cancel`}
      confirmLabel="Batalkan proyek"
      reasonLabel="Alasan pembatalan"
      idempotencyKey={idempotencyKey}
      onCancel={onCancel}
      onDone={onCancelled}
    >
      <div className="space-y-2 text-sm text-slate-300">
        <p>Pembatalan tidak bisa diurungkan. Yang terjadi:</p>
        <ul className="list-disc space-y-1 pl-5">
          <li>Invoice yang belum dibayar menjadi void; invoice yang sudah dibayar sebagian ditutup (nomornya tetap tercatat).</li>
          <li>Link pengiriman video proyek ini dicabut; klien tidak bisa mengunduh lagi.</li>
          <li>DP yang sudah diterima tidak dikembalikan otomatis. Bila ada yang dikembalikan, Finance mengajukan refund yang Owner setujui.</li>
        </ul>
        <p>Pembatalan ditolak selama masih ada pembayaran yang menunggu verifikasi. Tindakan ini meminta verifikasi ulang (MFA).</p>
      </div>
    </ReasonDialog>
  );
}
