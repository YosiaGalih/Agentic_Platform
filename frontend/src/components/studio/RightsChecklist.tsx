'use client';

import Link from 'next/link';

import {
  ASSET_KIND_LABELS,
  ASSET_SOURCE_LABELS,
  label,
  RIGHTS_STATUS_LABELS,
  RIGHTS_STATUS_TONES,
  tone,
} from '@/lib/assetFormat';
import { isUuid, visibleText } from '@/lib/safeText';
import type { VersionInput } from '@/lib/types';

import { Chip, cx, UntrustedText } from '../ui';

/** Sources whose licence terms must be checked for commercial use (DESIGN §5.5); the system never decides. */
export const CHECK_LICENSE: ReadonlySet<string> = new Set(['AI_GENERATED', 'LICENSED']);

/**
 * Whether a version may be delivered as far as rights go: every input's asset has rights `CONFIRMED` now.
 * This is the API's rule for making a link and for every redeem; an archived asset still counts, since
 * archiving hides an asset from the library but does not change its rights.
 */
export function rightsSummary(inputs: VersionInput[]): { confirmed: number; total: number; deliverable: boolean } {
  const confirmed = inputs.filter((input) => input.rights_status === 'CONFIRMED').length;
  return { confirmed, total: inputs.length, deliverable: inputs.length > 0 && confirmed === inputs.length };
}

/**
 * The rights checklist of a version ("2 dari 3 input terkonfirmasi"): each input with its rights as they
 * are now, its source and the licence note copied at render time, a reminder to check the provider's terms
 * for AI-generated and licensed material, and a way to the asset where its rights are decided.
 */
export function RightsChecklist({ inputs }: { inputs: VersionInput[] }) {
  const { confirmed, total, deliverable } = rightsSummary(inputs);
  return (
    <div className="space-y-3" data-testid="rights-checklist">
      <p className={cx('text-sm font-medium', deliverable ? 'text-emerald-200' : 'text-amber-200')} data-testid="rights-summary">
        {confirmed} dari {total} input terkonfirmasi hak pakainya
        {deliverable ? '.' : ': delivery diblokir sampai semuanya dikonfirmasi.'}
      </p>
      <ul className="space-y-2">
        {inputs.map((input) => (
          <li key={input.version_id} className="rounded-lg border border-white/10 bg-slate-950/40 p-3" data-testid="version-input">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="min-w-0 truncate text-sm font-medium text-white">
                {visibleText(input.asset_title)} <span className="text-slate-400">(versi {input.version_number})</span>
              </p>
              <div className="flex flex-wrap gap-1">
                <Chip>{label(ASSET_KIND_LABELS, input.kind)}</Chip>
                <Chip tone={input.source === 'CLIENT_PROVIDED' ? 'violet' : 'neutral'}>{label(ASSET_SOURCE_LABELS, input.source)}</Chip>
                <Chip tone={tone(RIGHTS_STATUS_TONES, input.rights_status)}>Hak: {label(RIGHTS_STATUS_LABELS, input.rights_status)}</Chip>
                {input.archived ? <Chip tone="warning">Diarsip</Chip> : null}
              </div>
            </div>
            {input.license_note ? (
              <div className="mt-2">
                <p className="text-xs text-slate-400">Catatan lisensi saat render:</p>
                <UntrustedText text={input.license_note} />
              </div>
            ) : null}
            {CHECK_LICENSE.has(input.source) ? (
              <p className="mt-2 text-xs text-amber-300" data-testid="license-reminder">
                Periksa syarat lisensi penyedia untuk penggunaan komersial.
              </p>
            ) : null}
            {input.rights_status !== 'CONFIRMED' && isUuid(input.asset_id) ? (
              <p className="mt-2 text-xs">
                <Link href={`/assets/${input.asset_id}`} className="text-violet-300 underline underline-offset-2 hover:text-violet-200">
                  Buka aset di Asset Library
                </Link>{' '}
                <span className="text-slate-400">untuk memeriksa dan memutuskan hak pakainya.</span>
              </p>
            ) : null}
          </li>
        ))}
      </ul>
    </div>
  );
}
