import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { DraftedPosts } from '@/components/agents/DraftedPosts';
import { AppShell } from '@/components/AppShell';
import { BrandVoice } from '@/components/marketing/BrandVoice';
import { CampaignView } from '@/components/marketing/CampaignView';
import { MarketingCalendar } from '@/components/marketing/MarketingCalendar';
import { PostRow } from '@/components/marketing/PostRow';
import { PostView } from '@/components/marketing/PostView';
import { PublicationView } from '@/components/publications/PublicationView';
import { policyReasonLabel, toolLabel } from '@/lib/agentFormat';
import { setCsrfToken } from '@/lib/api';
import { suiteLabel, suiteTool } from '@/lib/evalFormat';
import { SessionProvider } from '@/lib/session';
import type { BrandVoice as Voice, BrandVoiceVersion, Me } from '@/lib/types';

import { BU, jsonResponse, makeMe, NO_NOTIFICATIONS, stubApi, unit } from './fixtures';
import { CAMPAIGN_ID, campaignFixture, MARKETER, MARKETER_PERMISSIONS, POST_ID, postFixture, postRow } from './marketingFixtures';
import { schemaErrors } from './openapiSchema';
import { PUBLICATION_ID, publicationDetail } from './publicationFixtures';

const push = vi.hoisted(() => vi.fn());
vi.mock('next/navigation', () => ({ useRouter: () => ({ push }), usePathname: () => '/marketing' }));

const VOICE = '/api/v1/marketing/brand-voice';
const TASK = '44444444-4444-4444-8444-444444444441';
const RUN = '66666666-6666-4666-8666-666666666661';
const RLO = String.fromCodePoint(0x202e);

const of = (...permissions: string[]) => makeMe({ global_permissions: [], business_units: [unit(BU.kopi, permissions)] });
const reader = of('marketing.read');
const marketer = of(...MARKETER_PERMISSIONS, 'tasks.read', 'tasks.create', 'agent_runs.create', 'agent_runs.read');

type Routes = Parameters<typeof stubApi>[0];
const errorResponse = (status: number, code: string, fields: { field: string; code: string }[] = []) =>
  jsonResponse({ code, message: 'x', request_id: 'r1', field_errors: fields.map((one) => ({ ...one, message: 'x' })) }, { status });

function open(me: Me, view: React.ReactNode, routes: Routes = {}) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    'GET /api/v1/marketing/calendar': () => jsonResponse({ from: '2026-12-28', to: '2027-01-03', items: [], truncated: false, missed: 0, undated: 0 }),
    ...routes,
  });
  render(
    <SessionProvider>
      <AppShell>{view}</AppShell>
    </SessionProvider>,
  );
  return api;
}
type Api = ReturnType<typeof stubApi>;
const bodies = (api: Api, path: string) =>
  api.calls.filter((call) => call.method === 'POST' && call.url.pathname === path).map((call) => JSON.parse(String(call.init?.body)) as Record<string, unknown>);
const keysOf = (api: Api, path: string) => api.calls.filter((call) => call.method === 'POST' && call.url.pathname === path).map((call) => new Headers(call.init?.headers).get('Idempotency-Key'));

const version = (number: number, text: string): BrandVoiceVersion => ({
  id: `99999999-9999-4999-8999-99999999999${number}`,
  version: number,
  text,
  written_by: MARKETER,
  written_at: '2026-12-30T03:00:00Z',
});
const voice = (...texts: string[]): Voice => {
  const history = texts.map((text, index) => version(index + 1, text)).reverse();
  return { current: history[0] ?? null, history, truncated: false };
};

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'], now: new Date('2026-12-31T05:00:00Z') });
  setCsrfToken('csrf');
});
afterEach(() => {
  vi.useRealTimers();
  setCsrfToken(null);
  push.mockReset();
  vi.restoreAllMocks();
});

describe('the brand voice', () => {
  it('shows the one in use, who wrote it and the earlier ones, and no form to who only reads', async () => {
    open(reader, <BrandVoice />, { [`GET ${VOICE}`]: () => jsonResponse(voice('Formal.', `Santai${RLO}, seperti teman.`)) });
    const current = await screen.findByTestId('voice-current');
    expect(current).toHaveTextContent('Santai');
    expect(current.textContent).not.toContain(RLO);
    expect(screen.getAllByText(/Ditulis Kopi Marketing Demo, 30 Des 2026/)).toHaveLength(2);
    expect(screen.getByTestId('voice-history')).toHaveTextContent('Formal.');
    expect(screen.queryByRole('button', { name: /Tulis|Ubah|Simpan/ })).not.toBeInTheDocument();
  });

  it('saves a new version against the one that was read, and says how much room there is', async () => {
    let now = voice('Formal.');
    const api = open(marketer, <BrandVoice />, {
      [`GET ${VOICE}`]: ({ url }) => {
        expect(url.searchParams.get('business_unit_id')).toBe(BU.kopi.id);
        return jsonResponse(now);
      },
      [`POST ${VOICE}`]: () => {
        now = voice('Formal.', 'Santai.');
        return jsonResponse(now, { status: 201 });
      },
    });
    const text = await screen.findByLabelText('Gaya bahasa');
    expect(text).toHaveValue('Formal.');
    expect(screen.getByRole('button', { name: 'Simpan gaya bahasa' })).toBeDisabled(); // nothing changed
    await userEvent.clear(text);
    await userEvent.type(text, 'Santai.');
    expect(screen.getByText('7 dari 1.500 huruf')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Simpan gaya bahasa' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Gaya bahasa tersimpan');
    expect(bodies(api, VOICE)).toEqual([{ business_unit_id: BU.kopi.id, text: 'Santai.', expected_version: 1 }]);
    expect(schemaErrors('VoiceSave', bodies(api, VOICE)[0])).toEqual([]);
    expect(screen.getByTestId('voice-history')).toHaveTextContent('Formal.');
  });

  it('starts empty, and names what is wrong at the field', async () => {
    const api = open(marketer, <BrandVoice />, {
      [`GET ${VOICE}`]: () => jsonResponse(voice()),
      [`POST ${VOICE}`]: () => errorResponse(400, 'VALIDATION_FAILED', [{ field: 'text', code: 'too_long' }]),
    });
    await userEvent.type(await screen.findByLabelText('Gaya bahasa'), 'Santai.');
    await userEvent.click(screen.getByRole('button', { name: 'Simpan gaya bahasa' }));
    expect(await screen.findByLabelText('Gaya bahasa')).toHaveAttribute('aria-invalid', 'true');
    expect(bodies(api, VOICE)[0]).toMatchObject({ expected_version: 0 });
    expect(screen.queryByTestId('voice-history')).not.toBeInTheDocument();
  });

  it('keeps what was typed when somebody else saved first', async () => {
    let now = voice('Formal.');
    const api = open(marketer, <BrandVoice />, {
      [`GET ${VOICE}`]: () => jsonResponse(now),
      [`POST ${VOICE}`]: () => {
        if (now.current?.version === 1) {
          now = voice('Formal.', 'Ramah.');
          return errorResponse(409, 'VERSION_CONFLICT');
        }
        return jsonResponse(voice('Formal.', 'Ramah.', 'Santai.'), { status: 201 });
      },
    });
    const text = await screen.findByLabelText('Gaya bahasa');
    await userEvent.clear(text);
    await userEvent.type(text, 'Santai.');
    await userEvent.click(screen.getByRole('button', { name: 'Simpan gaya bahasa' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('baru saja diubah orang lain');
    await userEvent.click(screen.getByRole('button', { name: 'Muat yang terbaru' }));
    expect(await screen.findByTestId('voice-newest')).toHaveTextContent('Ramah.');
    expect(screen.getByTestId('voice-history')).toHaveTextContent('Formal.'); // the page knows the newest too
    expect(screen.getByLabelText('Gaya bahasa')).toHaveValue('Santai.');
    await userEvent.click(screen.getByRole('button', { name: 'Simpan gaya bahasa' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Gaya bahasa tersimpan');
    expect(bodies(api, VOICE).map((body) => body.expected_version)).toEqual([1, 2]);
  });

  it('is closed to who does not read the marketing of the coffee shop', async () => {
    open(of('marketing.costs.read'), <BrandVoice />);
    expect(await screen.findByText(/Gaya bahasa terbuka bagi/)).toBeInTheDocument();
  });
});

describe('asking the AI from the calendar', () => {
  const runs = '/api/v1/agent-runs';
  const tasks = '/api/v1/tasks';

  it('makes a task of the request and a run that carries it out, once, and opens the run', async () => {
    let refuse = true;
    const api = open(marketer, <MarketingCalendar />, {
      [`POST ${tasks}`]: () => jsonResponse({ id: TASK }, { status: 201 }),
      [`POST ${runs}`]: () => {
        if (refuse) {
          refuse = false;
          return errorResponse(409, 'AGENTS_PAUSED');
        }
        return jsonResponse({ id: RUN }, { status: 202 });
      },
    });
    await userEvent.click(await screen.findByRole('button', { name: 'Minta AI' }));
    const form = screen.getByTestId('ask-ai');
    expect(form).toHaveTextContent('AI hanya menulis draf');
    expect(within(form).getByRole('button', { name: 'Minta sekarang' })).toBeDisabled();
    await userEvent.selectOptions(within(form).getByLabelText('Untuk platform'), 'tiktok');
    await userEvent.type(within(form).getByLabelText('Tentang apa'), 'Es kopi susu sore');
    await userEvent.type(within(form).getByLabelText('Yang perlu diketahui AI (boleh kosong)'), 'Untuk pekerja kantor.');
    await userEvent.click(within(form).getByRole('button', { name: 'Minta sekarang' }));
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    await userEvent.click(within(form).getByRole('button', { name: 'Minta sekarang' }));
    await waitFor(() => expect(push).toHaveBeenCalledWith(`/agents/runs/${RUN}`));

    // One task and one intent, although the run was refused the first time.
    expect(bodies(api, tasks)).toEqual([{ business_unit_id: BU.kopi.id, title: 'Draf kiriman TikTok: Es kopi susu sore', description: 'Untuk pekerja kantor.' }]);
    expect(schemaErrors('TaskCreate', bodies(api, tasks)[0])).toEqual([]);
    expect(bodies(api, runs)).toEqual([1, 2].map(() => ({ task_id: TASK, agent_key: 'orchestrator', mode: 'PLAN_AND_EXECUTE' })));
    const keys = keysOf(api, runs);
    expect(keys[0]).toBeTruthy();
    expect(new Set(keys).size).toBe(1);
  });

  it('asks for the ideas of a week without a platform, and a changed request is another task', async () => {
    let refuse = true;
    const api = open(marketer, <MarketingCalendar />, {
      [`POST ${tasks}`]: () => jsonResponse({ id: TASK }, { status: 201 }),
      [`POST ${runs}`]: () => {
        if (refuse) {
          refuse = false;
          return errorResponse(409, 'AGENTS_PAUSED');
        }
        return jsonResponse({ id: RUN }, { status: 202 });
      },
    });
    await userEvent.click(await screen.findByRole('button', { name: 'Minta AI' }));
    const form = screen.getByTestId('ask-ai');
    await userEvent.click(within(form).getByLabelText(/Ide untuk seminggu/));
    expect(within(form).queryByLabelText('Untuk platform')).not.toBeInTheDocument();
    await userEvent.type(within(form).getByLabelText('Tentang apa'), 'Musim hujan');
    await userEvent.click(within(form).getByRole('button', { name: 'Minta sekarang' }));
    await screen.findByRole('alert');
    await userEvent.type(within(form).getByLabelText('Tentang apa'), ' di kedai');
    await userEvent.click(within(form).getByRole('button', { name: 'Minta sekarang' }));
    await waitFor(() => expect(push).toHaveBeenCalled());
    expect(bodies(api, tasks).map((body) => [body.title, body.description])).toEqual([
      ['Ide konten seminggu: Musim hujan', null],
      ['Ide konten seminggu: Musim hujan di kedai', null],
    ]);
    expect(new Set(keysOf(api, runs)).size).toBe(2);
  });

  it('is not there for a unit without a shop, whatever the Owner may do in it', async () => {
    const everything = [...MARKETER_PERMISSIONS, 'stock.read', 'stock.edit', 'tasks.create', 'agent_runs.create'];
    const ownerMe = makeMe({ global_permissions: [], business_units: [unit(BU.stock, everything), unit(BU.kopi, everything)] });
    const api = open(ownerMe, <MarketingCalendar unit={BU.stock.id} />, {
      [`POST ${tasks}`]: () => jsonResponse({ id: TASK }, { status: 201 }),
      [`POST ${runs}`]: () => jsonResponse({ id: RUN }, { status: 202 }),
    });
    expect(await screen.findByRole('link', { name: 'Kiriman baru' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Minta AI' })).not.toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText('Unit yang ditampilkan'), '');
    await userEvent.click(await screen.findByRole('button', { name: 'Minta AI' }));
    await userEvent.type(screen.getByLabelText('Tentang apa'), 'Kedai sore');
    await userEvent.click(screen.getByRole('button', { name: 'Minta sekarang' }));
    await waitFor(() => expect(push).toHaveBeenCalled());
    expect(bodies(api, tasks)[0]).toMatchObject({ business_unit_id: BU.kopi.id });
  });

  it('puts the keyboard in the form it opens and back on the button when it closes', async () => {
    open(marketer, <MarketingCalendar />);
    await userEvent.click(await screen.findByRole('button', { name: 'Minta AI' }));
    expect(screen.getByRole('radio', { name: /Satu draf kiriman/ })).toHaveFocus();
    await userEvent.click(screen.getByRole('button', { name: 'Batal' }));
    expect(screen.getByRole('button', { name: 'Minta AI' })).toHaveFocus();
  });

  it('is there only for who may draft posts, make tasks and start the agent in the coffee shop', async () => {
    open(of(...MARKETER_PERMISSIONS, 'tasks.create'), <MarketingCalendar />);
    expect(await screen.findByRole('link', { name: 'Kiriman baru' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Minta AI' })).not.toBeInTheDocument();
  });

  it('is not offered where no AI is installed, so no task is made for nothing', async () => {
    open({ ...marketer, ai_installed: false }, <MarketingCalendar />);
    expect(await screen.findByText(/AI belum dipasang di server ini/)).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Minta AI' })).not.toBeInTheDocument();
  });

  it('names the campaign when it is asked from its page', async () => {
    const one = `/api/v1/marketing/campaigns/${CAMPAIGN_ID}`;
    const api = open(marketer, <CampaignView campaignId={CAMPAIGN_ID} />, {
      [`GET ${one}`]: () => jsonResponse(campaignFixture({ phase: 'RUNNING' })),
      [`GET ${one}/costs`]: () => jsonResponse({ items: [], truncated: false, spent: '0', waiting: '0', planned_cost: null }),
      [`POST ${tasks}`]: () => jsonResponse({ id: TASK }, { status: 201 }),
      [`POST ${runs}`]: () => jsonResponse({ id: RUN }, { status: 202 }),
    });
    await userEvent.click(await screen.findByRole('button', { name: 'Minta AI' }));
    await userEvent.type(screen.getByLabelText('Tentang apa'), 'Kedai sore');
    await userEvent.click(screen.getByRole('button', { name: 'Minta sekarang' }));
    await waitFor(() => expect(push).toHaveBeenCalled());
    expect(bodies(api, tasks)[0]).toMatchObject({ description: 'Untuk kampanye Tahun baru di kedai.' });
  });
});

describe('what the AI wrote', () => {
  it('is marked on the post, with the run it came from, and its claims are named', async () => {
    open(marketer, <PostView postId={POST_ID} />, {
      [`GET /api/v1/marketing/posts/${POST_ID}`]: () =>
        jsonResponse(
          postFixture({
            files: [],
            written_by_ai: true,
            agent_run_id: RUN,
            claims: [
              { kind: 'HEALTH', words: ['menyehatkan'] },
              { kind: 'SUPERLATIVE', words: ['terbaik', 'paling enak'] },
            ],
          }),
        ),
    });
    const note = await screen.findByTestId('written-by-ai');
    expect(note).toHaveTextContent('AI yang menulis draf pertamanya');
    expect(within(note).getByRole('link')).toHaveAttribute('href', `/agents/runs/${RUN}`);
    const claims = screen.getByTestId('claims');
    expect(claims).toHaveTextContent('Khasiat kesehatan: “menyehatkan”');
    expect(claims).toHaveTextContent('Paling unggul: “terbaik”, “paling enak”');
  });

  it('says nothing of a post a person wrote without such words', async () => {
    open(marketer, <PostView postId={POST_ID} />, { [`GET /api/v1/marketing/posts/${POST_ID}`]: () => jsonResponse(postFixture({ files: [] })) });
    await screen.findByTestId('post-text');
    expect(screen.queryByTestId('written-by-ai')).not.toBeInTheDocument();
    expect(screen.queryByTestId('claims')).not.toBeInTheDocument();
  });

  it('shows the claims to who decides on the publication', async () => {
    open(marketer, <PublicationView publicationId={PUBLICATION_ID} />, {
      [`GET /api/v1/publications/${PUBLICATION_ID}`]: () => jsonResponse(publicationDetail({ business_unit_id: BU.kopi.id, claims: [{ kind: 'OFFER', words: ['gratis'] }] })),
    });
    expect(await screen.findByTestId('claims')).toHaveTextContent('Janji hadiah atau potongan: “gratis”');
  });

  it('links to the one post, or to the ideas of the shop, for who reads its calendar', async () => {
    open(
      marketer,
      <>
        <DraftedPosts postIds={[POST_ID]} />
        <DraftedPosts postIds={[POST_ID, TASK]} />
        <DraftedPosts postIds={['../settings']} />
      </>,
    );
    expect(await screen.findByRole('link', { name: 'Buka drafnya di kalender' })).toHaveAttribute('href', `/marketing/posts/${POST_ID}`);
    expect(screen.getByRole('link', { name: 'Lihat 2 idenya di kalender' })).toHaveAttribute('href', `/marketing?view=IDEAS&unit=${BU.kopi.id}`);
    expect(screen.getAllByRole('link', { name: /di kalender/ })).toHaveLength(2);
  });

  it('leads nobody to a calendar that is closed to them', async () => {
    open(of('tasks.read', 'agent_runs.read'), <DraftedPosts postIds={[POST_ID]} />);
    await screen.findAllByRole('navigation', { name: 'Navigasi utama' });
    expect(screen.queryByRole('link', { name: 'Buka drafnya di kalender' })).not.toBeInTheDocument();
  });

  it('says why a draft was refused in words, and what to do', () => {
    expect(policyReasonLabel('business_rule:figure_in_caption')).toBe('AI menulis angka di teks kiriman. Coba minta lagi.');
    expect(policyReasonLabel('invalid_arguments:PLACEHOLDER_INVALID')).toBe('AI menulis harga dengan cara yang salah. Coba minta lagi.');
    expect(policyReasonLabel('business_rule:unknown_product')).toBe('AI menyebut produk yang tidak ada di menu. Coba minta lagi.');
    expect(policyReasonLabel('tool_not_allowed')).toBe('tool_not_allowed');
  });

  it('shows the sentence of an idea in the list it is chosen from', () => {
    const { rerender } = render(<PostRow post={postRow({ state: 'IDEA', idea: `Barista${RLO} menyeduh pesanan pertama.` })} />);
    expect(screen.getByTestId('post-row')).toHaveTextContent('menyeduh pesanan pertama.');
    expect(screen.getByTestId('post-row').textContent).not.toContain(RLO);
    rerender(<PostRow post={postRow()} detail="3 dilihat" />);
    expect(screen.getByTestId('post-row')).toHaveTextContent('3 dilihat');
  });

  it('has a name for each tool and each suite', () => {
    expect(toolLabel('draft_social_post')).toBe('Draf kiriman media sosial');
    expect(toolLabel('draft_content_ideas')).toBe('Draf ide konten');
    expect([suiteLabel('social_post'), suiteTool('social_post')]).toEqual(['Kiriman media sosial', 'draft_social_post']);
    expect([suiteLabel('content_ideas'), suiteTool('content_ideas')]).toEqual(['Ide konten', 'draft_content_ideas']);
  });
});
