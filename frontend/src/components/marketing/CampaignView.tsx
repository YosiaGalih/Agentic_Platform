'use client';

import Link from 'next/link';
import { useEffect, useRef, useState } from 'react';

import { api, ApiError } from '@/lib/api';
import { formatRupiah, jakartaToday } from '@/lib/clientFormat';
import { formatDateTime, shiftDate } from '@/lib/format';
import { useApiResource } from '@/lib/hooks';
import { describeCampaignError, numbersText, periodText, spentText } from '@/lib/marketingFormat';
import { canKopi, PERMISSIONS } from '@/lib/permissions';
import { isUuid, visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { Campaign } from '@/lib/types';

import { buttonClass, EmptyState, ErrorBanner, LoadingState, PageHeader, Panel, SuccessBanner } from '../ui';
import { AskAi, canAskAi } from './AskAi';
import { CampaignCosts } from './CampaignCosts';
import { CampaignForm } from './CampaignForm';
import { CampaignChips } from './CampaignList';
import { Numbers } from './Numbers';
import { PostRow } from './PostRow';

const CampaignsLink = () => (
  <Link href="/marketing/campaigns" className="text-sm text-violet-200 underline underline-offset-2 hover:text-white">
    Semua kampanye
  </Link>
);

/** The AI is told of the campaigns that run or start within two weeks (marketing/drafts.py), so only for those it can be asked. */
const isShownToAi = ({ phase, starts_on: starts }: Campaign) => phase === 'RUNNING' || (phase === 'UPCOMING' && starts <= shiftDate(jakartaToday(), 14));

const wasOnline = (state: string) => state === 'PUBLISHED' || state === 'REMOVED';

function Facts({ campaign }: { campaign: Campaign }) {
  const { promo } = campaign;
  const facts = [
    ['Periode', periodText(campaign.starts_on, campaign.ends_on)],
    ['Promo', promo === null ? 'Tidak ada' : `${visibleText(promo.channel_name)} ${promo.promo_percent}%, ${periodText(promo.starts_on, promo.ends_on)}${promo.ended ? ', sudah berakhir' : ''}`],
    ['Biaya', spentText(campaign)],
    ['Terakhir diubah', `${visibleText(campaign.updated_by.display_name)}, ${formatDateTime(campaign.updated_at)}`],
  ] as const;
  return (
    <dl className="grid gap-3 sm:grid-cols-2">
      {facts.map(([term, value]) =>
        value === null ? null : (
          <div key={term} className="min-w-0">
            <dt className="text-xs uppercase tracking-wide text-slate-500">{term}</dt>
            <dd className="break-words text-sm text-slate-100">{value}</dd>
          </div>
        ),
      )}
    </dl>
  );
}

function Posts({ campaign, writable, onAsk }: { campaign: Campaign; writable: boolean; onAsk: (() => void) | null }) {
  const { posts, numbers, posts_truncated: truncated } = campaign;
  if (posts === null || numbers === null) {
    return null;
  }
  return (
    <Panel
      title="Kiriman dan hasilnya"
      titleId="campaign-posts-heading"
      actions={
        writable && !campaign.archived ? (
          <div className="flex flex-wrap gap-2">
            {onAsk === null ? null : (
              <button type="button" className={buttonClass.secondary} onClick={onAsk}>
                Minta AI
              </button>
            )}
            <Link href={`/marketing/posts/new?campaign=${campaign.id}`} className={buttonClass.secondary}>
              Kiriman baru untuk kampanye ini
            </Link>
          </div>
        ) : null
      }
    >
      <div className="space-y-4">
        <div className="space-y-2" data-testid="campaign-numbers">
          <Numbers numbers={numbers} counted={numbers.posts_counted} />
          <p className="text-xs text-slate-500">
            {numbers.posts_online === 0 ? 'Belum ada kiriman yang tayang.' : `${numbers.posts_with_numbers} dari ${numbers.posts_online} kiriman yang tayang sudah dicatat angkanya.`}
          </p>
        </div>
        {posts.length === 0 ? (
          <EmptyState>Belum ada kiriman di kampanye ini.</EmptyState>
        ) : (
          <ul className="space-y-2">
            {posts.map((post) => (
              <PostRow key={post.id} post={post} detail={wasOnline(post.state) ? numbersText(post.numbers) : undefined} />
            ))}
          </ul>
        )}
        {truncated ? <p className="text-xs text-slate-500">Hanya 500 kiriman pertama yang tampil; jumlahnya tetap menghitung semuanya.</p> : null}
      </div>
    </Panel>
  );
}

/** All sales of these days as the Kopi report says them. Whether the campaign brought them is not something we know. */
function Sales({ campaign }: { campaign: Campaign }) {
  const { sales } = campaign;
  return (
    <Panel title="Penjualan di hari-hari itu" titleId="campaign-sales-heading">
      <div className="space-y-1" data-testid="campaign-sales">
        {sales === null ? (
          <p className="text-sm text-slate-400">{campaign.phase === 'UPCOMING' ? 'Kampanye ini belum mulai.' : 'Hari usaha pertamanya belum mulai. Penjualannya tampil setelah jam ganti hari kedai.'}</p>
        ) : (
          <>
            <p className="text-lg font-semibold text-white">{formatRupiah(sales.net)}</p>
            <p className="text-sm text-slate-300">{`${sales.order_count.toLocaleString('id-ID')} pesanan, ${periodText(sales.from, sales.to)}`}</p>
            <p className="text-xs text-slate-400">Ini seluruh penjualan bersih kopi di tanggal itu, bukan bukti bahwa kampanye ini penyebabnya.</p>
          </>
        )}
      </div>
    </Panel>
  );
}

/** One campaign (docs/phase-8/DESIGN.md section 4). What the reader may not know is absent, not zero; the API decides. */
export function CampaignView({ campaignId }: { campaignId: string }) {
  const me = useMe();
  const path = `/api/v1/marketing/campaigns/${campaignId}`;
  const valid = isUuid(campaignId);
  const resource = useApiResource<Campaign>(valid ? path : null, undefined, { keepPreviousData: true });
  const [editing, setEditing] = useState(false);
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [message, setMessage] = useState<string | null>(null);
  const said = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (message !== null) {
      said.current?.focus();
    }
  }, [message]);
  const campaign = resource.data;

  if (!campaign) {
    return (
      <>
        <PageHeader title="Kampanye" actions={<CampaignsLink />} />
        {!valid ? <ErrorBanner message="Kampanye ini tidak ditemukan." /> : resource.error ? <ErrorBanner message={describeCampaignError(resource.error)} /> : <LoadingState label="Memuat kampanye…" />}
      </>
    );
  }
  const unit = campaign.business_unit_id;
  const mayEdit = canKopi(me, PERMISSIONS.marketingEdit, unit);
  const show = (text: string) => {
    setMessage(text);
    setError(undefined);
    setEditing(false);
    resource.reload();
  };

  async function move(to: 'archive' | 'restore', text: string, version: number) {
    setBusy(true);
    setError(undefined);
    setMessage(null);
    try {
      await api.post<Campaign>(`${path}/${to}`, { expected_version: version });
      show(text);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title={visibleText(campaign.name)}
        description={visibleText(campaign.goal)}
        actions={
          <div className="flex flex-wrap items-center gap-3">
            <CampaignChips campaign={campaign} />
            <CampaignsLink />
          </div>
        }
      />
      {message !== null ? <SuccessBanner ref={said} message={message} /> : null}
      {error ? (
        <div className="space-y-2">
          <ErrorBanner message={describeCampaignError(error)} />
          {error instanceof ApiError && error.status === 409 ? (
            <button
              type="button"
              className={buttonClass.secondary}
              onClick={() => {
                setError(undefined);
                resource.reload();
              }}
            >
              Muat yang terbaru
            </button>
          ) : null}
        </div>
      ) : null}
      <Panel title={editing ? 'Ubah kampanye' : 'Tentang kampanye ini'} titleId="campaign-about-heading">
        {editing ? (
          <CampaignForm
            unitId={unit}
            campaign={campaign}
            newest={() => api.get<Campaign>(path)}
            action="Simpan perubahan"
            onCancel={() => {
              setEditing(false);
              resource.reload();
            }}
            onSave={async (fields, version) => {
              await api.patch<Campaign>(path, { expected_version: version, ...fields });
              show('Perubahan tersimpan.');
            }}
          />
        ) : (
          <div className="space-y-4">
            <Facts campaign={campaign} />
            {mayEdit ? (
              <div className="flex flex-wrap gap-2">
                {campaign.archived ? (
                  <button type="button" className={buttonClass.primary} disabled={busy} onClick={() => void move('restore', 'Kampanye ini dipakai lagi.', campaign.version)}>
                    Pakai lagi
                  </button>
                ) : (
                  <>
                    <button
                      type="button"
                      className={buttonClass.secondary}
                      disabled={busy}
                      onClick={() => {
                        setMessage(null);
                        setEditing(true);
                      }}
                    >
                      Ubah
                    </button>
                    <button type="button" className={buttonClass.secondary} disabled={busy} onClick={() => void move('archive', 'Kampanye ini diarsipkan, tidak dihapus. Kiriman dan biayanya tetap ada.', campaign.version)}>
                      Arsipkan
                    </button>
                  </>
                )}
              </div>
            ) : null}
          </div>
        )}
      </Panel>
      {asking ? <AskAi unitId={unit} campaign={campaign.name} onCancel={() => setAsking(false)} /> : null}
      <Posts campaign={campaign} writable={mayEdit} onAsk={!asking && isShownToAi(campaign) && canAskAi(me, unit) ? () => setAsking(true) : null} />
      {canKopi(me, PERMISSIONS.kopiReportsRead, unit) ? <Sales campaign={campaign} /> : null}
      {canKopi(me, PERMISSIONS.marketingCostsRead, unit) ? (
        <CampaignCosts campaignId={campaign.id} writable={canKopi(me, PERMISSIONS.marketingCostsRecord, unit)} onChanged={resource.reload} />
      ) : null}
    </div>
  );
}
