'use client';

import { useRef, useState, type FormEvent, type ReactNode } from 'react';

import { ApiError } from '@/lib/api';
import { useApiResource, useFocusFirstInvalid } from '@/lib/hooks';
import { describePostError, plannedAt, plannedDay, plannedTime, postFieldError, priceTag } from '@/lib/marketingFormat';
import { canKopi, PERMISSIONS } from '@/lib/permissions';
import { ACCOUNT_MAX, HASHTAGS_MAX, POST_TEXT_MAX, postLength, SOCIAL_PLATFORM_LABELS, splitHashtags, VISIBILITY_LABELS } from '@/lib/publicationFormat';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import { SOCIAL_PLATFORMS, VISIBILITIES, type KopiProduct, type Post } from '@/lib/types';

import { SelectField, TextField } from '../kopi/fields';
import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass } from '../ui';
import { CampaignField } from './CampaignField';
import { FilePicker, type ChosenFile } from './FilePicker';
import { isHalf, PlannedTime, type Planned } from './PlannedTime';

const TITLE_MAX = 120;
const NOTE_MAX = 500;
/** The fields that show their own refusal; one about another field goes to the banner. */
const SHOWN = ['title', 'platform', 'account_name', 'planned_at', 'product_id', 'caption', 'hashtags', 'visibility', 'note', 'asset_ids', 'campaign_id'] as const;

interface Draft {
  title: string;
  platform: string;
  account: string;
  planned: Planned;
  productId: string;
  caption: string;
  tags: string;
  visibility: string;
  note: string;
  files: ChosenFile[];
  campaignId: string;
}

function draftOf(post: Post | undefined, day: string, campaignId = ''): Draft {
  return {
    title: post?.title ?? '',
    platform: post?.platform ?? '',
    account: post?.account_name ?? '',
    planned: post?.planned_at ? { day: plannedDay(post.planned_at), time: plannedTime(post.planned_at).replace('.', ':') } : { day, time: '' },
    productId: post?.product?.id ?? '',
    caption: post?.caption ?? '',
    tags: (post?.hashtags ?? []).map((tag) => `#${tag}`).join(' '),
    visibility: post?.visibility ?? 'PUBLIC',
    note: post?.note ?? '',
    files: (post?.files ?? []).map((file) => ({ assetId: file.asset_id, title: file.title, photo: file.kind === 'PHOTO' })),
    campaignId: post ? (post.campaign?.id ?? '') : campaignId,
  };
}

/** As the API takes it. An empty field is nothing, not an empty text. */
export type PostFields = ReturnType<typeof fieldsOf>;

function fieldsOf(draft: Draft) {
  return {
    title: draft.title.trim(),
    note: draft.note.trim() || null,
    platform: draft.platform || null,
    account_name: draft.account.trim() || null,
    planned_at: plannedAt(draft.planned.day, draft.planned.time),
    product_id: draft.productId || null,
    caption: draft.caption,
    hashtags: splitHashtags(draft.tags),
    visibility: draft.visibility,
    asset_ids: draft.files.map((file) => file.assetId),
    campaign_id: draft.campaignId || null,
  };
}

/** What was typed stays; every other field becomes what somebody else saved meanwhile. */
function onto(newest: Draft, before: Draft, typed: Draft): Draft {
  return Object.fromEntries(Object.entries(newest).map(([name, value]) => [name, same(typed[name as keyof Draft], before[name as keyof Draft]) ? value : typed[name as keyof Draft]])) as unknown as Draft;
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

/** Only what was changed, so what somebody else wrote meanwhile in another field stays. */
function changesOf(before: PostFields, after: PostFields): Partial<PostFields> {
  return Object.fromEntries(Object.entries(after).filter(([name, value]) => !same(value, before[name as keyof PostFields])));
}

/** The active products of the coffee shop, and the price of the chosen one as a tag in the text. */
function ProductField({ unitId, value, onChange, onPrice, error }: { unitId: string; value: string; onChange: (id: string) => void; onPrice: (code: string) => void; error?: string }) {
  const products = useApiResource<{ items: KopiProduct[] }>('/api/v1/kopi/products', { business_unit_id: unitId, status: 'ACTIVE' });
  const items = products.data?.items ?? [];
  const chosen = items.find((product) => product.id === value);
  if (products.error) {
    return <ErrorBanner message={describePostError(products.error)} />;
  }
  return (
    <div className="space-y-2">
      <SelectField
        id="post-product"
        label="Produk yang diangkat (boleh kosong)"
        value={value}
        onChange={onChange}
        options={[{ value: '', label: 'Tidak ada' }, ...items.map((product) => ({ value: product.id, label: visibleText(product.name) }))]}
        error={error}
      />
      {chosen ? (
        <button type="button" className={buttonClass.secondary} onClick={() => onPrice(chosen.code)}>
          Sisipkan harga {visibleText(chosen.name)}
        </button>
      ) : null}
    </div>
  );
}

/**
 * Everything of one post (docs/phase-8/DESIGN.md section 4). An idea or a draft can be saved half filled in; what is still
 * missing is asked for when it is sent.
 */
export function PostForm({
  unitId,
  post,
  newest,
  day = '',
  campaignId,
  children,
  actions,
  onCancel,
}: {
  unitId: string;
  /** The post that is changed; absent for a new one. */
  post?: Post;
  /** Reads it again, once somebody else turns out to have changed it. */
  newest?: () => Promise<Post>;
  /** The day of the calendar it was started from. */
  day?: string;
  /** The campaign it was started from. */
  campaignId?: string;
  /** Before the first field. */
  children?: ReactNode;
  /** Saves; what it throws is shown here. The first one is the main one, and Enter presses it. */
  actions: readonly { label: string; save: (fields: Partial<PostFields>, version?: number) => Promise<void> }[];
  onCancel?: () => void;
}) {
  const me = useMe();
  // As it was when the form opened: the page may know a newer one, but the person who types does not.
  const [base, setBase] = useState(post);
  const [draft, setDraft] = useState(() => draftOf(post, day, campaignId));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const formRef = useRef<HTMLFormElement>(null);
  const caption = useRef<HTMLTextAreaElement>(null);
  useFocusFirstInvalid(formRef, error);

  const set = <K extends keyof Draft>(name: K, value: Draft[K]) => setDraft((old) => ({ ...old, [name]: value }));
  const wrong = Object.fromEntries(SHOWN.map((name) => [name, postFieldError(error, name)])) as Record<(typeof SHOWN)[number], string | undefined>;
  const fields = fieldsOf(draft);
  const length = postLength(draft.caption, fields.hashtags);
  const tooLong = length > POST_TEXT_MAX;
  const changes = base ? changesOf(fieldsOf(draftOf(base, day)), fields) : fields;
  const ready = fields.title !== '' && !isHalf(draft.planned) && !tooLong && Object.keys(changes).length > 0;

  async function save(action: (typeof actions)[number]) {
    setBusy(true);
    setError(undefined);
    try {
      await action.save(changes, base?.version);
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  async function reload(read: () => Promise<Post>) {
    setBusy(true);
    try {
      const latest = await read();
      setDraft((typed) => onto(draftOf(latest, day), draftOf(base, day), typed));
      setBase(latest);
      setError(undefined);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const first = actions[0];
    if (first && ready && !busy) {
      void save(first);
    }
  }

  function insertPrice(code: string) {
    const at = caption.current?.selectionStart ?? draft.caption.length;
    set('caption', `${draft.caption.slice(0, at)}${priceTag(code)}${draft.caption.slice(at)}`);
    caption.current?.focus();
  }

  return (
    <form ref={formRef} className="space-y-5" onSubmit={submit} noValidate data-testid="post-form">
      {children}
      <TextField id="post-title" label="Judul" value={draft.title} onChange={(value) => set('title', value)} maxLength={TITLE_MAX} error={wrong.title} hint="Untuk Anda sendiri; tidak ikut diunggah." />
      <div className="grid gap-4 sm:grid-cols-2">
        <SelectField
          id="post-platform"
          label="Diunggah ke"
          value={draft.platform}
          onChange={(value) => set('platform', value)}
          options={[{ value: '', label: 'Belum dipilih' }, ...SOCIAL_PLATFORMS.map((key) => ({ value: key as string, label: SOCIAL_PLATFORM_LABELS[key] }))]}
          error={wrong.platform}
        />
        <TextField id="post-account" label="Nama akun atau halaman" value={draft.account} onChange={(value) => set('account', value)} maxLength={ACCOUNT_MAX} error={wrong.account_name} />
        <PlannedTime value={draft.planned} onChange={(value) => set('planned', value)} error={wrong.planned_at} />
        <SelectField
          id="post-visibility"
          label="Siapa yang bisa melihat"
          value={draft.visibility}
          onChange={(value) => set('visibility', value)}
          options={VISIBILITIES.map((key) => ({ value: key as string, label: VISIBILITY_LABELS[key] }))}
          error={wrong.visibility}
        />
      </div>
      <FilePicker unitId={unitId} files={draft.files} onChange={(files) => set('files', files)} error={wrong.asset_ids} />
      {canKopi(me, PERMISSIONS.kopiCatalogRead, unitId) ? (
        <ProductField unitId={unitId} value={draft.productId} onChange={(id) => set('productId', id)} onPrice={insertPrice} error={wrong.product_id} />
      ) : null}
      {canKopi(me, PERMISSIONS.marketingRead, unitId) ? (
        <CampaignField unitId={unitId} value={draft.campaignId} current={base?.campaign} onChange={(id) => set('campaignId', id)} error={wrong.campaign_id} />
      ) : null}
      <div>
        <label htmlFor="post-caption" className={labelClass}>
          Teks unggahan
        </label>
        <textarea
          ref={caption}
          id="post-caption"
          className={`${inputClass} min-h-32`}
          value={draft.caption}
          onChange={(event) => set('caption', event.target.value)}
          aria-invalid={wrong.caption || tooLong ? true : undefined}
          aria-describedby={wrong.caption ? 'post-caption-error post-caption-length' : 'post-caption-length'}
        />
        <FieldHint id="post-caption-error" error={wrong.caption} />
        <p id="post-caption-length" className={tooLong ? 'mt-1 text-xs text-rose-300' : 'mt-1 text-xs text-slate-500'}>
          {length.toLocaleString('id-ID')} dari {POST_TEXT_MAX.toLocaleString('id-ID')} huruf, termasuk tagar. Harga yang disisipkan selalu mengikuti daftar harga.
        </p>
      </div>
      <TextField
        id="post-hashtags"
        label="Tagar (boleh kosong)"
        value={draft.tags}
        onChange={(value) => set('tags', value)}
        error={wrong.hashtags}
        hint={`Pisahkan dengan spasi; paling banyak ${HASHTAGS_MAX}.`}
      />
      <TextField id="post-note" label="Catatan untuk tim (boleh kosong)" multiline value={draft.note} onChange={(value) => set('note', value)} maxLength={NOTE_MAX} error={wrong.note} />
      {error && !Object.values(wrong).some(Boolean) ? <ErrorBanner message={describePostError(error)} /> : null}
      {newest && error instanceof ApiError && error.code === 'VERSION_CONFLICT' ? (
        <div className="space-y-2">
          <p className="text-sm text-slate-300">Yang sudah Anda ketik tetap ada; kolom lainnya mengikuti yang terbaru.</p>
          <button type="button" className={buttonClass.secondary} disabled={busy} onClick={() => void reload(newest)}>
            Muat yang terbaru
          </button>
        </div>
      ) : null}
      <div className="flex flex-wrap justify-end gap-2">
        {onCancel ? (
          <button type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
            Batal
          </button>
        ) : null}
        {actions
          .map((action, index) => (
            <button
              key={action.label}
              type={index === 0 ? 'submit' : 'button'}
              className={index === 0 ? buttonClass.primary : buttonClass.secondary}
              onClick={index === 0 ? undefined : () => void save(action)}
              disabled={busy || !ready}
            >
              {action.label}
            </button>
          ))
          .reverse()}
      </div>
    </form>
  );
}
