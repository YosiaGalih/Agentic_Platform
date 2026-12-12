'use client';

import { useState, type FormEvent } from 'react';

import { api, fieldErrorFor } from '@/lib/api';
import {
  ASSET_SOURCE_LABELS,
  label,
  RIGHTS_STATUS_LABELS,
  RIGHTS_STATUS_TONES,
  tone,
} from '@/lib/assetFormat';
import { fieldErrorText } from '@/lib/fieldErrors';
import { formatDateTime } from '@/lib/format';
import { PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useSession } from '@/lib/session';
import type { Asset, AssetSource } from '@/lib/types';

import { buttonClass, Chip, ErrorBanner, FieldHint, inputClass, labelClass, Panel, UntrustedText } from '../ui';
import { describeAssetError } from './assetErrors';

type Decision = 'CONFIRM' | 'REVOKE';

const DECISION_LABELS: Record<Decision, string> = {
  CONFIRM: 'Konfirmasi hak pakai',
  REVOKE: 'Cabut hak pakai',
};

/** What to check before confirming, by where the file came from. */
const SOURCE_REMINDERS: Partial<Record<AssetSource, string>> = {
  LICENSED:
    'Periksa bukti lisensi: pemberi lisensi, nomor lisensi, dan bahwa lisensinya mencakup penggunaan komersial untuk klien atau marketplace yang dituju.',
  AI_GENERATED:
    'Periksa ketentuan alat AI yang dipakai: apakah hasilnya boleh dipakai secara komersial, dan tidak meniru karya, merek atau wajah orang lain.',
  CLIENT_PROVIDED: 'Materi klien hanya boleh dipakai untuk proyek klien tersebut.',
};

function RightsDecisionForm({ asset, onSaved }: { asset: Asset; onSaved: (asset: Asset) => void }) {
  const [decision, setDecision] = useState<Decision>(asset.rights_status === 'CONFIRMED' ? 'REVOKE' : 'CONFIRM');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      onSaved(
        await api.post<Asset>(`/api/v1/assets/${asset.id}/rights`, {
          decision,
          note,
          expected_version: asset.version,
        }),
      );
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  const noteError = fieldErrorText(fieldErrorFor(error, 'note'));
  return (
    <form className="mt-4 space-y-3 border-t border-white/10 pt-4" onSubmit={submit} noValidate data-testid="rights-form">
      <fieldset className="space-y-2">
        <legend className={labelClass}>Keputusan</legend>
        {(['CONFIRM', 'REVOKE'] as const).map((value) => (
          <label key={value} className="flex items-center gap-2 text-sm text-slate-200">
            <input
              type="radio"
              name="rights-decision"
              value={value}
              checked={decision === value}
              onChange={() => setDecision(value)}
            />
            {DECISION_LABELS[value]}
          </label>
        ))}
      </fieldset>
      <div>
        <label htmlFor="rights-note" className={labelClass}>
          Catatan keputusan
        </label>
        <textarea
          id="rights-note"
          className={`${inputClass} min-h-20`}
          value={note}
          maxLength={500}
          placeholder="Mis. lisensi diperiksa: nomor, cakupan, masa berlaku."
          onChange={(event) => setNote(event.target.value)}
          aria-invalid={noteError ? true : undefined}
          aria-describedby={noteError ? 'rights-note-error' : undefined}
        />
        <FieldHint id="rights-note-error" error={noteError} />
      </div>
      <div className="flex justify-end">
        <button
          type="submit"
          className={decision === 'REVOKE' ? buttonClass.danger : buttonClass.primary}
          disabled={busy || !note.trim()}
        >
          {busy ? 'Menyimpan…' : 'Simpan keputusan'}
        </button>
      </div>
      {error && !noteError ? <ErrorBanner message={describeAssetError(error)} /> : null}
    </form>
  );
}

/**
 * Usage rights of an asset (docs/phase-2/DESIGN.md §5.5): a delivery is blocked until every input's rights
 * are CONFIRMED by a holder of `creative.approve`, with a note. Render outputs inherit their sources' rights.
 */
export function RightsPanel({ asset, onSaved }: { asset: Asset; onSaved: (asset: Asset) => void }) {
  const { hasInBu } = useSession();
  const rendered = asset.kind === 'RENDER_OUTPUT';
  const canDecide = !rendered && hasInBu(PERMISSIONS.creativeApprove, asset.business_unit_id);
  const reminder = SOURCE_REMINDERS[asset.source];

  return (
    <Panel title="Hak pakai" titleId="rights-heading" data-testid="rights-panel">
      <div className="flex flex-wrap items-center gap-2">
        {rendered ? null : (
          <Chip tone={tone(RIGHTS_STATUS_TONES, asset.rights_status)}>
            <span data-testid="rights-status">{label(RIGHTS_STATUS_LABELS, asset.rights_status)}</span>
          </Chip>
        )}
        <span className="text-sm text-slate-300">Asal: {label(ASSET_SOURCE_LABELS, asset.source)}</span>
      </div>
      {rendered ? (
        <p className="mt-3 text-sm text-slate-400">Hak pakai hasil render mengikuti aset-aset sumbernya.</p>
      ) : (
        <>
          <p className="mt-3 text-sm text-slate-400">
            Aset hanya dapat dipakai dalam delivery setelah hak pakainya dikonfirmasi oleh pemegang izin approval
            kreatif.
          </p>
          {reminder ? (
            <p className="mt-2 rounded-lg border border-amber-400/30 bg-amber-500/10 px-3 py-2 text-sm text-amber-100">
              {reminder}
            </p>
          ) : null}
          <dl className="mt-4 space-y-3 text-sm">
            <div>
              <dt className="text-xs uppercase tracking-wide text-slate-400">Catatan lisensi</dt>
              <dd className="mt-1">
                {asset.license_note ? <UntrustedText text={asset.license_note} testId="license-note" /> : '—'}
              </dd>
            </div>
            {asset.rights_decided_at ? (
              <div data-testid="rights-decision">
                <dt className="text-xs uppercase tracking-wide text-slate-400">Keputusan terakhir</dt>
                <dd className="mt-1 text-slate-200">
                  {label(RIGHTS_STATUS_LABELS, asset.rights_status)} oleh{' '}
                  {visibleText(asset.rights_decided_by?.display_name ?? 'pengguna tidak dikenal')},{' '}
                  {formatDateTime(asset.rights_decided_at)}
                </dd>
                <dd className="mt-1">
                  <UntrustedText text={asset.rights_note} testId="rights-note" />
                </dd>
              </div>
            ) : null}
          </dl>
          {canDecide ? <RightsDecisionForm key={asset.version} asset={asset} onSaved={onSaved} /> : null}
        </>
      )}
    </Panel>
  );
}
