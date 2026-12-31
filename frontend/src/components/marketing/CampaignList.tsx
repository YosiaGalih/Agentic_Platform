'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useState } from 'react';

import { api } from '@/lib/api';
import { tone } from '@/lib/assetFormat';
import { useApiResource } from '@/lib/hooks';
import { describeCampaignError, periodText, PHASE_TONES, phaseLabel, spentText } from '@/lib/marketingFormat';
import { canKopi, kopiUnitsWith, PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { Campaign, CampaignRow } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, Forbidden, inputClass, LoadingState, PageHeader, Panel } from '../ui';
import { CampaignForm } from './CampaignForm';

export const campaignPath = (id: string) => `/marketing/campaigns/${id}`;

export function CampaignChips({ campaign }: { campaign: Pick<CampaignRow, 'phase' | 'archived'> }) {
  return (
    <span className="flex flex-wrap gap-1">
      {campaign.archived ? <Chip tone="neutral">Diarsipkan</Chip> : null}
      <Chip tone={tone(PHASE_TONES, campaign.phase)}>{phaseLabel(campaign.phase)}</Chip>
    </span>
  );
}

function Row({ campaign }: { campaign: CampaignRow }) {
  const said = [periodText(campaign.starts_on, campaign.ends_on), campaign.post_count === null ? null : `${campaign.post_count} kiriman`, spentText(campaign)];
  return (
    <li data-testid="campaign-row">
      <Link href={campaignPath(campaign.id)} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/10 bg-slate-950/40 px-4 py-3 hover:bg-white/5">
        <span className="min-w-0">
          <span className="block break-words font-medium text-white">{visibleText(campaign.name)}</span>
          <span className="mt-1 block break-words text-xs text-slate-400">{said.filter((part) => part !== null).join(' · ')}</span>
        </span>
        <CampaignChips campaign={campaign} />
      </Link>
    </li>
  );
}

/** Posts, costs and results that belong together (docs/phase-8/DESIGN.md section 4). Only the coffee shop has campaigns. */
export function CampaignList() {
  const me = useMe();
  const router = useRouter();
  const readable = canKopi(me, PERMISSIONS.marketingRead) || canKopi(me, PERMISSIONS.marketingCostsRead);
  const [archived, setArchived] = useState(false);
  const [writing, setWriting] = useState(false);
  const page = useApiResource<{ items: CampaignRow[]; truncated: boolean }>(readable ? '/api/v1/marketing/campaigns' : null, { archived });
  const unit = kopiUnitsWith(me, PERMISSIONS.marketingEdit)[0];

  if (!readable) {
    return (
      <>
        <PageHeader title="Kampanye" />
        <Forbidden message="Kampanye terbuka bagi yang membaca marketing atau biayanya di KOPI BUKA TUTUP." />
      </>
    );
  }
  return (
    <div className="space-y-6">
      <PageHeader
        title="Kampanye"
        description="Satu tujuan dan satu periode: kumpulkan kirimannya, catat biayanya, lihat hasilnya."
        actions={
          unit && !writing ? (
            <button type="button" className={buttonClass.primary} onClick={() => setWriting(true)}>
              Kampanye baru
            </button>
          ) : null
        }
      />
      {unit && writing ? (
        <Panel title="Kampanye baru" titleId="campaign-new-heading">
          <CampaignForm
            unitId={unit.id}
            action="Simpan kampanye"
            onCancel={() => setWriting(false)}
            onSave={async (fields) => router.push(campaignPath((await api.post<Campaign>('/api/v1/marketing/campaigns', { business_unit_id: unit.id, ...fields })).id))}
          />
        </Panel>
      ) : null}
      <Panel
        title={archived ? 'Diarsipkan' : 'Semua kampanye'}
        titleId="campaigns-heading"
        actions={
          <div className="w-56">
            <label htmlFor="campaigns-shown" className="sr-only">
              Tampilkan
            </label>
            <select id="campaigns-shown" className={inputClass} value={String(archived)} onChange={(event) => setArchived(event.target.value === 'true')}>
              <option value="false">Yang dipakai</option>
              <option value="true">Diarsipkan</option>
            </select>
          </div>
        }
      >
        {page.error ? <ErrorBanner message={describeCampaignError(page.error)} /> : null}
        {page.loading && !page.data ? <LoadingState label="Memuat kampanye…" /> : null}
        {page.data?.items.length === 0 ? <EmptyState>{archived ? 'Tidak ada yang diarsipkan.' : 'Belum ada kampanye.'}</EmptyState> : null}
        <ul className="space-y-2">
          {page.data?.items.map((campaign) => (
            <Row key={campaign.id} campaign={campaign} />
          ))}
        </ul>
        {page.data?.truncated ? <p className="mt-2 text-xs text-slate-500">Hanya 100 kampanye terbaru yang tampil.</p> : null}
      </Panel>
    </div>
  );
}
