import { useApiResource } from '@/lib/hooks';
import { describeCampaignError } from '@/lib/marketingFormat';
import { visibleText } from '@/lib/safeText';
import type { CampaignRow, Post } from '@/lib/types';

import { SelectField } from '../kopi/fields';
import { ErrorBanner } from '../ui';

/**
 * The campaign a post belongs to: one that is not put away, or the one it has. One a link brought along that is not among
 * them stays visible, because it is what would be saved.
 */
export function CampaignField({ unitId, value, current, onChange, error }: { unitId: string; value: string; current?: Post['campaign']; onChange: (id: string) => void; error?: string }) {
  const campaigns = useApiResource<{ items: CampaignRow[] }>('/api/v1/marketing/campaigns', { business_unit_id: unitId });
  if (campaigns.error) {
    return <ErrorBanner message={describeCampaignError(campaigns.error)} />;
  }
  const items: readonly { id: string; name: string }[] = campaigns.data?.items ?? [];
  const all = current && !items.some((one) => one.id === current.id) ? [current, ...items] : items;
  const unknown = value === '' || all.some((one) => one.id === value) ? [] : [{ value, label: campaigns.data ? 'Kampanye lain, tidak ada di daftar ini' : 'Memuat kampanye…' }];
  return (
    <SelectField
      id="post-campaign"
      label="Kampanye (boleh kosong)"
      value={value}
      onChange={onChange}
      options={[{ value: '', label: 'Tidak ada' }, ...unknown, ...all.map((one) => ({ value: one.id, label: visibleText(one.name) }))]}
      error={error}
    />
  );
}
