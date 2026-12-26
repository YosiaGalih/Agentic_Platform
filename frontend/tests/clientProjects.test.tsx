import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { OverrideDialog } from '@/components/clients/OverrideDialog';
import { ProjectBoard } from '@/components/clients/ProjectBoard';
import { ProjectDetail } from '@/components/clients/ProjectDetail';
import { setCsrfToken, setNavigateForTesting } from '@/lib/api';
import { setOpenerForTesting } from '@/lib/media';
import { SessionProvider } from '@/lib/session';
import type { Me } from '@/lib/types';

import {
  administrator,
  ASSET_VERSION_ID,
  CLIENT_PROJECT_ID,
  clientProjectFixture,
  creativeOperator,
  finance,
  overrideFixture,
  previewFixture,
  PREVIEW_ID,
  projectCardFixture,
  projectOwner,
  sales,
  STUDIO_ID,
  VIDEO_2_ID,
  VIDEO_ID,
  videoFixture,
} from './clientFixtures';
import { BU, jsonResponse, NO_NOTIFICATIONS, stubApi } from './fixtures';
import { schemaErrors } from './openapiSchema';

const push = vi.hoisted(() => vi.fn());
const search = vi.hoisted(() => ({ value: '' }));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push }),
  usePathname: () => '/clients/projects',
  useSearchParams: () => new URLSearchParams(search.value),
}));

type Routes = Parameters<typeof stubApi>[0];
const PROJECTS = '/api/v1/client-projects';
const PROJECT = `${PROJECTS}/${CLIENT_PROJECT_ID}`;
const PREVIEWS = `${PROJECT}/videos/${VIDEO_ID}/previews`;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

function renderWith(me: Me, view: ReactNode, routes: Routes) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    // The money panel of a project page (Task 15) for readers of clients.invoices.read.
    'GET /api/v1/client-invoices': () => jsonResponse({ items: [], next_cursor: null }),
    'GET /api/v1/client-payments': () => jsonResponse({ items: [], next_cursor: null }),
    'GET /api/v1/client-quotes': () => jsonResponse({ items: [], next_cursor: null }),
    ...routes,
  });
  render(
    <SessionProvider>
      <AppShell>{view}</AppShell>
    </SessionProvider>,
  );
  return api;
}

function page(items: unknown[]) {
  return jsonResponse({ items, next_cursor: null });
}

function error(status: number, code: string, message = 'server words') {
  return jsonResponse({ code, message, request_id: 'req-9' }, { status });
}

function callsOf(api: ReturnType<typeof stubApi>, method: string, path: string) {
  return api.calls.filter((entry) => entry.method === method && entry.url.pathname === path);
}

function bodyOf(api: ReturnType<typeof stubApi>, method: string, path: string, index = 0): unknown {
  const call = callsOf(api, method, path)[index];
  if (!call) {
    throw new Error(`no ${method} ${path} #${index}`);
  }
  return JSON.parse(String(call.init?.body));
}

function headerOf(api: ReturnType<typeof stubApi>, method: string, path: string, name: string, index = 0): string | undefined {
  const headers = callsOf(api, method, path)[index]?.init?.headers as Record<string, string> | undefined;
  return headers?.[name];
}

beforeEach(() => {
  search.value = '';
  push.mockReset();
  setCsrfToken('csrf-test-token');
});

afterEach(() => {
  setNavigateForTesting(null);
  setOpenerForTesting(null);
  vi.unstubAllGlobals();
});

describe('ProjectBoard', () => {
  it('groups the cards by the stage the API sent, in the order a project moves', async () => {
    // The first card's DP is paid and its video is in production, yet the API says MENUNGGU_DP: the board
    // follows the API and computes nothing.
    const waiting = projectCardFixture({ id: VIDEO_2_ID, code: 'PNW-2026-0002', title: 'Iklan kopi', stage: 'MENUNGGU_DP', dp_paid: true, video_stages: { PRODUKSI: 1 } });
    const review = projectCardFixture({ stage: 'REVIEW', title: 'Video profil PT Nusantara' });
    renderWith(sales, <ProjectBoard />, { [`GET ${PROJECTS}`]: () => page([review, waiting]) });

    const columns = await screen.findAllByTestId('stage-column');
    expect(columns.map((column) => column.getAttribute('data-stage'))).toEqual(['MENUNGGU_DP', 'REVIEW']);
    expect(within(columns[0] as HTMLElement).getByRole('heading', { name: /Menunggu DP/ })).toBeInTheDocument();
    expect(within(columns[0] as HTMLElement).getByText('Iklan kopi')).toBeInTheDocument();
    expect(within(columns[1] as HTMLElement).getByText('Video profil PT Nusantara')).toBeInTheDocument();
  });

  it('asks the API for the unit and the open projects by default', async () => {
    const api = renderWith(sales, <ProjectBoard />, { [`GET ${PROJECTS}`]: () => page([]) });
    await screen.findByText('Belum ada proyek klien.');
    const [call] = callsOf(api, 'GET', PROJECTS);
    expect(call?.url.searchParams.get('business_unit_id')).toBe(BU.client.id);
    expect(call?.url.searchParams.get('lifecycle')).toBe('OPEN');
  });

  it('shows what is owed only when the API sends it', async () => {
    renderWith(sales, <ProjectBoard />, { [`GET ${PROJECTS}`]: () => page([projectCardFixture({ outstanding: '1500000' })]) });
    const card = await screen.findByTestId('project-card');
    expect(within(card).getByText(/Sisa tagihan/)).toHaveTextContent('Rp 1.500.000');
  });

  it('shows the client revisions used against the allowance of every video on the card', async () => {
    const videos = [
      videoFixture({ revisions: { allowance: 2, used: 1, internal: 3 } }),
      videoFixture({ id: VIDEO_2_ID, sequence: 2, code: 'PNW-2026-0001-V02', revisions: { allowance: 2, used: 3, internal: 0 } }),
    ];
    renderWith(sales, <ProjectBoard />, { [`GET ${PROJECTS}`]: () => page([projectCardFixture({ videos })]) });
    const card = await screen.findByTestId('project-card');
    expect(within(card).getByTestId('card-revisions')).toHaveTextContent('Revisi klien: PNW-2026-0001-V01 1/2 · PNW-2026-0001-V02 3/2');
  });

  it('leaves the amount off the card of a names-only reader', async () => {
    renderWith(administrator, <ProjectBoard />, { [`GET ${PROJECTS}`]: () => page([projectCardFixture({ outstanding: null })]) });
    const card = await screen.findByTestId('project-card');
    expect(within(card).queryByText(/Sisa tagihan/)).not.toBeInTheDocument();
    expect(within(card).queryByText(/Rp/)).not.toBeInTheDocument();
    expect(within(card).getByText('PT Nusantara Wisata')).toBeInTheDocument();
  });

  it('flags a late delivery and overdue milestones from the API flags', async () => {
    renderWith(sales, <ProjectBoard />, { [`GET ${PROJECTS}`]: () => page([projectCardFixture({ overdue: true, milestones_overdue: 2 })]) });
    const card = await screen.findByTestId('project-card');
    expect(within(card).getByText('Lewat tenggat')).toBeInTheDocument();
    expect(within(card).getByText('2 milestone terlambat')).toBeInTheDocument();
  });
});

describe('ProjectDetail', () => {
  const routes = (project = clientProjectFixture()): Routes => ({
    [`GET ${PROJECT}`]: () => jsonResponse(project),
    [`GET ${PROJECT}/overrides`]: () => jsonResponse({ items: [] }),
  });

  it('lists the videos with their stage and revisions, and money only when the API sends it', async () => {
    renderWith(finance, <ProjectDetail projectId={CLIENT_PROJECT_ID} />, routes());
    const video = await screen.findByTestId('client-video');
    expect(within(video).getByText('PNW-2026-0001-V01')).toBeInTheDocument();
    expect(within(video).getByText('Siap produksi')).toBeInTheDocument();
    expect(within(video).getByText('0 dari 2 revisi klien terpakai')).toBeInTheDocument();
    expect(screen.getByText('Rp 1.500.000')).toBeInTheDocument();
  });

  it('hides the money of a names-only reader', async () => {
    const project = clientProjectFixture({ contract_total: null, money: { contract_total: null, outstanding: null, dp_paid: true, all_paid: false } });
    renderWith(administrator, <ProjectDetail projectId={CLIENT_PROJECT_ID} />, routes(project));
    await screen.findByTestId('client-video');
    expect(screen.queryByText(/Rp/)).not.toBeInTheDocument();
  });

  it('lets a Creative Operator start a video in a new studio project, and explains an unpaid DP', async () => {
    const user = userEvent.setup();
    let attempt = 0;
    const api = renderWith(creativeOperator, <ProjectDetail projectId={CLIENT_PROJECT_ID} />, {
      ...routes(),
      [`POST ${PROJECT}/videos/${VIDEO_ID}/studio-project`]: () => {
        attempt += 1;
        return attempt === 1
          ? error(409, 'DP_NOT_PAID')
          : jsonResponse(clientProjectFixture({ stage: 'PRODUKSI', videos: [videoFixture({ stage: 'PRODUKSI', studio_project: { id: STUDIO_ID, status: 'DRAFT' } })] }), { status: 201 });
      },
    });
    await user.click(await screen.findByRole('button', { name: 'Buat proyek studio' }));
    expect(await screen.findByText(/DP belum terverifikasi/)).toBeInTheDocument();
    expect(screen.queryByText('server words')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Buat proyek studio' }));
    const link = await screen.findByRole('link', { name: /Buka di studio/ });
    expect(link).toHaveAttribute('href', `/studio/${STUDIO_ID}`);
    expect(callsOf(api, 'POST', `${PROJECT}/videos/${VIDEO_ID}/studio-project`)).toHaveLength(2);
  });

  it('links an existing studio project of the unit with a body the API declares', async () => {
    const user = userEvent.setup();
    const api = renderWith(creativeOperator, <ProjectDetail projectId={CLIENT_PROJECT_ID} />, {
      ...routes(),
      'GET /api/v1/creative-projects': () =>
        page([{ id: STUDIO_ID, business_unit_id: BU.client.id, title: 'Draf profil', status: 'DRAFT', updated_at: '2026-01-02T00:00:00Z' }]),
      [`POST ${PROJECT}/videos/${VIDEO_ID}/link-studio-project`]: () =>
        jsonResponse(clientProjectFixture({ videos: [videoFixture({ stage: 'PRODUKSI', studio_project: { id: STUDIO_ID, status: 'DRAFT' } })] })),
    });
    await user.click(await screen.findByRole('button', { name: 'Tautkan proyek studio' }));
    await screen.findByRole('option', { name: /Draf profil/ });
    await user.selectOptions(screen.getByLabelText('Proyek studio'), STUDIO_ID);
    await user.click(screen.getByRole('button', { name: 'Tautkan' }));
    await screen.findByRole('link', { name: /Buka di studio/ });
    const body = bodyOf(api, 'POST', `${PROJECT}/videos/${VIDEO_ID}/link-studio-project`);
    expect(body).toEqual({ creative_project_id: STUDIO_ID });
    expect(schemaErrors('StudioProjectLink', body)).toEqual([]);
  });

  it('offers no production start to Sales or Finance', async () => {
    renderWith(sales, <ProjectDetail projectId={CLIENT_PROJECT_ID} />, routes());
    await screen.findByTestId('client-video');
    expect(screen.queryByRole('button', { name: 'Buat proyek studio' })).not.toBeInTheDocument();
  });

  it('adds a milestone and marks it done with the version it read', async () => {
    const user = userEvent.setup();
    const milestone = { id: VIDEO_2_ID, title: 'Kirim draf pertama', due_on: '2026-02-01', done_at: null, overdue: false, version: 3 };
    const api = renderWith(sales, <ProjectDetail projectId={CLIENT_PROJECT_ID} />, {
      ...routes(),
      [`POST ${PROJECT}/milestones`]: () => jsonResponse(clientProjectFixture({ milestones: [milestone] }), { status: 201 }),
      [`PATCH ${PROJECT}/milestones/${VIDEO_2_ID}`]: () =>
        jsonResponse(clientProjectFixture({ milestones: [{ ...milestone, done_at: '2026-01-05T00:00:00Z', version: 4 }] })),
    });
    await user.click(await screen.findByRole('button', { name: 'Tambah milestone' }));
    await user.type(screen.getByLabelText('Judul milestone'), 'Kirim draf pertama');
    fireEvent.change(screen.getByLabelText('Tenggat'), { target: { value: '2026-02-01' } });
    await user.click(screen.getByRole('button', { name: 'Simpan milestone' }));
    const added = bodyOf(api, 'POST', `${PROJECT}/milestones`);
    expect(added).toEqual({ title: 'Kirim draf pertama', due_on: '2026-02-01' });
    expect(schemaErrors('MilestoneCreate', added)).toEqual([]);

    await user.click(await screen.findByRole('checkbox', { name: /Kirim draf pertama/ }));
    await waitFor(() => expect(callsOf(api, 'PATCH', `${PROJECT}/milestones/${VIDEO_2_ID}`)).toHaveLength(1));
    const done = bodyOf(api, 'PATCH', `${PROJECT}/milestones/${VIDEO_2_ID}`);
    expect(done).toEqual({ done: true, expected_version: 3 });
    expect(schemaErrors('MilestoneUpdate', done)).toEqual([]);
  });

  it('lists the overrides the Owner granted, their reason as text', async () => {
    renderWith(sales, <ProjectDetail projectId={CLIENT_PROJECT_ID} />, {
      ...routes(),
      [`GET ${PROJECT}/overrides`]: () => jsonResponse({ items: [overrideFixture({ reason: '<b>bukti menyusul</b>' })] }),
    });
    const row = await screen.findByTestId('override-row');
    expect(within(row).getByText('Mulai produksi sebelum DP')).toBeInTheDocument();
    expect(within(row).getByText('<b>bukti menyusul</b>')).toBeInTheDocument();
    expect(within(row).getByText('Belum dipakai')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Beri override' })).not.toBeInTheDocument();
  });
});

describe('OverrideDialog', () => {
  function renderDialog(project = clientProjectFixture({ videos: [videoFixture(), videoFixture({ id: VIDEO_2_ID, sequence: 2, code: 'PNW-2026-0001-V02', title: 'Video kedua' })] })) {
    const granted = vi.fn();
    let attempt = 0;
    const api = renderWith(projectOwner, <OverrideDialog project={project} initialKind="REVISION_BEYOND_ALLOWANCE" onCancel={() => undefined} onGranted={granted} />, {
      [`POST ${PROJECT}/overrides`]: () => {
        attempt += 1;
        return attempt === 1 ? jsonResponse({ code: 'NETWORK', message: 'x' }, { status: 503 }) : jsonResponse(overrideFixture({ kind: 'REVISION_BEYOND_ALLOWANCE', video_id: VIDEO_2_ID }), { status: 201 });
      },
    });
    return { api, granted };
  }

  it('names the kind, needs a reason, and sends one Idempotency-Key for the intent', async () => {
    const user = userEvent.setup();
    const { api, granted } = renderDialog();
    const dialog = await screen.findByRole('dialog', { name: /override/i });
    expect(within(dialog).getByLabelText('Jenis override')).toHaveValue('REVISION_BEYOND_ALLOWANCE');
    expect(within(dialog).getByTestId('override-kind-help')).toHaveTextContent(/satu putaran revisi klien/i);
    const submit = within(dialog).getByRole('button', { name: 'Beri override' });
    expect(submit).toBeDisabled();

    await user.selectOptions(within(dialog).getByLabelText('Video'), VIDEO_2_ID);
    await user.type(within(dialog).getByLabelText('Alasan'), '   ');
    expect(submit).toBeDisabled();
    await user.type(within(dialog).getByLabelText('Alasan'), 'Klien minta satu putaran lagi, ditanggung kantor.');
    expect(submit).toBeEnabled();
    await user.click(submit);
    expect(await within(dialog).findByRole('alert')).toBeInTheDocument();
    await user.click(submit);
    await waitFor(() => expect(granted).toHaveBeenCalledTimes(1));

    const body = bodyOf(api, 'POST', `${PROJECT}/overrides`);
    expect(body).toEqual({ kind: 'REVISION_BEYOND_ALLOWANCE', video_id: VIDEO_2_ID, reason: 'Klien minta satu putaran lagi, ditanggung kantor.' });
    expect(schemaErrors('OverrideGrant', body)).toEqual([]);
    const first = headerOf(api, 'POST', `${PROJECT}/overrides`, 'Idempotency-Key', 0);
    expect(first).toMatch(UUID);
    expect(headerOf(api, 'POST', `${PROJECT}/overrides`, 'Idempotency-Key', 1)).toBe(first);
  });

  it('holds the reason to the API limit of 500 characters and says where it is shown', async () => {
    renderDialog();
    const dialog = await screen.findByRole('dialog', { name: /override/i });
    expect(within(dialog).getByLabelText('Alasan')).toHaveAttribute('maxlength', '500');
    expect(within(dialog).getByText(/Alasan tampil di halaman proyek klien/)).toHaveTextContent(/audit log mencatat override tanpa alasannya/);
    expect(within(dialog).queryByText(/audit log dengan alasannya/)).not.toBeInTheDocument();
  });

  it('keeps itself in the address so the step-up sign-in returns to it', async () => {
    renderDialog();
    await screen.findByRole('dialog', { name: /override/i });
    expect(new URL(window.location.href).searchParams.get('override')).toBe('REVISION_BEYOND_ALLOWANCE');
  });
});

describe('PreviewDownloads', () => {
  const linked = clientProjectFixture({ videos: [videoFixture({ stage: 'REVIEW', studio_project: { id: STUDIO_ID, status: 'REVIEW' } })] });
  const routes = (previews: unknown[]): Routes => ({
    [`GET ${PROJECT}`]: () => jsonResponse(linked),
    [`GET ${PROJECT}/overrides`]: () => jsonResponse({ items: [] }),
    [`GET ${PREVIEWS}`]: () => jsonResponse({ items: previews }),
  });

  it('lets Sales save a READY preview through a short signed URL', async () => {
    const user = userEvent.setup();
    const opened: string[] = [];
    setOpenerForTesting((url) => opened.push(url));
    const api = renderWith(sales, <ProjectDetail projectId={CLIENT_PROJECT_ID} />, {
      ...routes([previewFixture()]),
      [`POST ${PREVIEWS}/${PREVIEW_ID}/download-url`]: () =>
        jsonResponse({ url: 'http://localhost:3000/media/preview?X-Amz-Signature=abc', expires_at: '2026-01-03T03:10:00Z' }),
    });
    await user.click(await screen.findByRole('button', { name: 'Preview' }));
    const row = await screen.findByTestId('preview-row');
    expect(within(row).getByText('v1')).toBeInTheDocument();
    expect(within(row).getByText('Siap')).toBeInTheDocument();
    await user.click(within(row).getByRole('button', { name: 'Unduh preview v1' }));
    await waitFor(() => expect(opened).toEqual(['http://localhost:3000/media/preview?X-Amz-Signature=abc']));
    expect(callsOf(api, 'POST', `${PREVIEWS}/${PREVIEW_ID}/download-url`)).toHaveLength(1);
  });

  it('gives Finance the list without the download', async () => {
    const user = userEvent.setup();
    renderWith(finance, <ProjectDetail projectId={CLIENT_PROJECT_ID} />, routes([previewFixture()]));
    await user.click(await screen.findByRole('button', { name: 'Preview' }));
    const row = await screen.findByTestId('preview-row');
    expect(within(row).queryByRole('button', { name: /Unduh/ })).not.toBeInTheDocument();
  });

  it('says why a preview failed and lets a Creative Operator ask again', async () => {
    const user = userEvent.setup();
    const api = renderWith(creativeOperator, <ProjectDetail projectId={CLIENT_PROJECT_ID} />, {
      ...routes([previewFixture({ status: 'FAILED', error_code: 'PREVIEW_SOURCE_MISSING', size_bytes: null })]),
      [`POST ${PREVIEWS}/retry`]: () => jsonResponse(previewFixture({ id: VIDEO_2_ID, status: 'QUEUED', size_bytes: null }), { status: 202 }),
    });
    await user.click(await screen.findByRole('button', { name: 'Preview' }));
    const row = await screen.findByTestId('preview-row');
    expect(within(row).getByText(/File versi tidak ditemukan/)).toBeInTheDocument();
    expect(within(row).queryByRole('button', { name: /Unduh/ })).not.toBeInTheDocument();
    await user.click(within(row).getByRole('button', { name: 'Buat ulang preview v1' }));
    await waitFor(() => expect(callsOf(api, 'POST', `${PREVIEWS}/retry`)).toHaveLength(1));
    const body = bodyOf(api, 'POST', `${PREVIEWS}/retry`);
    expect(body).toEqual({ asset_version_id: ASSET_VERSION_ID });
    expect(schemaErrors('PreviewRetry', body)).toEqual([]);
    expect(await screen.findByText('Sedang dibuat')).toBeInTheDocument();
  });

  it('offers no retry to Sales', async () => {
    const user = userEvent.setup();
    renderWith(sales, <ProjectDetail projectId={CLIENT_PROJECT_ID} />, routes([previewFixture({ status: 'FAILED', error_code: 'PREVIEW_ERROR', size_bytes: null })]));
    await user.click(await screen.findByRole('button', { name: 'Preview' }));
    const row = await screen.findByTestId('preview-row');
    expect(within(row).getByText('Preview gagal dibuat. Coba buat ulang.')).toBeInTheDocument();
    expect(within(row).queryByRole('button', { name: /Buat ulang/ })).not.toBeInTheDocument();
  });
});
