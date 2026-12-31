'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useState } from 'react';

import { api } from '@/lib/api';
import { isCalendarDate } from '@/lib/format';
import { publishingUnitsWith } from '@/lib/permissions';
import { isUuid } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { Post } from '@/lib/types';

import { SelectField } from '../kopi/fields';
import { Forbidden, PageHeader, Panel } from '../ui';
import { PostForm, type PostFields } from './PostForm';
import { postPath } from './PostRow';

export function CalendarLink() {
  return (
    <Link href="/marketing" className="text-sm text-violet-200 underline underline-offset-2 hover:text-white">
      Kembali ke kalender
    </Link>
  );
}

/** An idea or a draft. `unitId`, `day` and `campaign` come from the address of the page and are only a start. */
export function NewPost({ unitId, day, campaign }: { unitId?: string; day?: string; campaign?: string }) {
  const me = useMe();
  const router = useRouter();
  const units = publishingUnitsWith(me, 'edit');
  const [chosen, setChosen] = useState(unitId);
  // The coffee shop first: Stock Video mostly publishes from the page of its video.
  const unit = units.find((one) => one.id === chosen) ?? units.find((one) => one.code === 'KOPI_RETAIL') ?? units[0];

  if (!unit) {
    return (
      <>
        <PageHeader title="Kiriman baru" actions={<CalendarLink />} />
        <Forbidden message="Anda tidak bisa membuat kiriman di unit bisnis mana pun." />
      </>
    );
  }
  const saveAs = (status: 'IDEA' | 'DRAFT') => async (fields: Partial<PostFields>) => {
    const post = await api.post<Post>('/api/v1/marketing/posts', { business_unit_id: unit.id, status, ...fields });
    router.push(postPath(post.id));
  };
  return (
    <div className="space-y-6">
      <PageHeader title="Kiriman baru" description="Boleh disimpan setengah jadi. Tidak ada yang terkirim ke mana pun sebelum Anda minta persetujuan." actions={<CalendarLink />} />
      <Panel>
        {/* Files and products belong to their unit, so another unit starts an empty form. */}
        <PostForm
          key={unit.id}
          unitId={unit.id}
          day={day !== undefined && isCalendarDate(day) ? day : ''}
          campaignId={campaign !== undefined && isUuid(campaign) && unit.code === 'KOPI_RETAIL' ? campaign : undefined}
          actions={[
            { label: 'Simpan draf', save: saveAs('DRAFT') },
            { label: 'Simpan sebagai ide', save: saveAs('IDEA') },
          ]}
        >
          {units.length > 1 ? (
            <SelectField id="post-unit" label="Untuk unit bisnis" value={unit.id} onChange={setChosen} options={units.map((one) => ({ value: one.id, label: one.name }))} />
          ) : null}
        </PostForm>
      </Panel>
    </div>
  );
}
