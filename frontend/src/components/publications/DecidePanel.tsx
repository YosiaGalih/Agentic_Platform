'use client';

import { useState } from 'react';

import { blocksOf, blockText, describePublicationError, publicationFieldError, REASON_MAX } from '@/lib/publicationFormat';
import type { PublicationDetail } from '@/lib/types';
import { pageIsBehind } from '@/lib/videoFormat';

import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass, Panel } from '../ui';
import { usePublicationCommand } from './usePublicationCommand';

/**
 * The approver's decision about what the page shows. Approving sends the `payload_hash` of exactly that; the API compares
 * it with what is stored, asks the reasons against it again, and wants a second factor of at most 15 minutes ago: on
 * `STEP_UP_REQUIRED` the API client sends the approver to sign in again and back to this page.
 */
export function DecidePanel({
  publication,
  own,
  onDecided,
  onBehind,
}: {
  publication: PublicationDetail;
  /** The approver asked for it and is not the Owner: they may only decline. */
  own: boolean;
  onDecided: (result: PublicationDetail, message: string) => void;
  onBehind: () => void;
}) {
  const { busy, error, send } = usePublicationCommand(publication.id, onDecided);
  const [declining, setDeclining] = useState(false);
  const [reason, setReason] = useState('');
  const reasonError = publicationFieldError(error, 'reason');

  return (
    <Panel title="Keputusan" titleId="publication-decide-heading" data-testid="publication-decide">
      <div className="space-y-4">
        <p className="text-sm text-slate-300">
          {publication.files[0]?.kind !== 'PHOTO'
            ? 'Tonton videonya'
            : publication.files.length === 1
              ? 'Lihat fotonya'
              : `Lihat ke-${publication.files.length} fotonya satu per satu`}{' '}
          dan baca teksnya. Yang disetujui persis yang tampil di halaman ini, dan setelah tayang di internet tidak bisa benar-benar
          ditarik kembali.
        </p>
        {own ? <p className="text-sm text-amber-100">Ini permintaan Anda sendiri, jadi orang lain yang menyetujuinya. Anda tetap bisa menolaknya.</p> : null}
        {declining ? (
          <div>
            <label htmlFor="publication-reason" className={labelClass}>
              Alasan menolak
            </label>
            <textarea
              id="publication-reason"
              className={inputClass}
              rows={3}
              maxLength={REASON_MAX}
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              aria-invalid={reasonError ? true : undefined}
              aria-describedby={reasonError ? 'publication-reason-error' : undefined}
            />
            <FieldHint id="publication-reason-error" error={reasonError} />
          </div>
        ) : null}
        {error && !reasonError ? (
          <div className="space-y-2">
            <ErrorBanner message={[describePublicationError(error), ...blocksOf(error).map(blockText)].join(' ')} />
            {pageIsBehind(error) ? (
              <button type="button" className={buttonClass.secondary} onClick={onBehind}>
                Muat ulang isinya
              </button>
            ) : null}
          </div>
        ) : null}
        <div className="flex flex-wrap justify-end gap-2">
          {declining ? (
            <>
              <button type="button" className={buttonClass.secondary} onClick={() => setDeclining(false)} disabled={busy}>
                Batal
              </button>
              <button
                type="button"
                className={buttonClass.danger}
                onClick={() => void send('decline', { reason }, 'Permintaan ditolak.')}
                disabled={busy || reason.trim() === ''}
              >
                {busy ? 'Mengirim…' : 'Kirim penolakan'}
              </button>
            </>
          ) : (
            <>
              <button type="button" className={buttonClass.secondary} onClick={() => setDeclining(true)} disabled={busy}>
                Tolak…
              </button>
              {own ? null : (
                <button
                  type="button"
                  className={buttonClass.primary}
                  onClick={() => void send('approve', { payload_hash: publication.payload_hash }, 'Disetujui. Sekarang boleh diunggah.')}
                  disabled={busy || publication.blocks.length > 0}
                >
                  {busy ? 'Mengirim…' : 'Setujui unggahan ini'}
                </button>
              )}
            </>
          )}
        </div>
      </div>
    </Panel>
  );
}
