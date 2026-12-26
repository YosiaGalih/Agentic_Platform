import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppShell } from '@/components/AppShell';
import { StockItemView } from '@/components/stock/StockItemView';
import { StockOverview } from '@/components/stock/StockOverview';
import { SubmissionQueue } from '@/components/stock/SubmissionQueue';
import { TakedownBanner } from '@/components/stock/TakedownBanner';
import { UploadGuide } from '@/components/stock/UploadGuide';
import { setCsrfToken, setNavigateForTesting } from '@/lib/api';
import { setBlobSaverForTesting, setOpenerForTesting } from '@/lib/media';
import { SessionProvider } from '@/lib/session';
import { CANCEL_UPLOAD_TEXT, TAKEDOWN_TEXT } from '@/lib/stockFormat';
import type { Me, StockSubmissionDetail } from '@/lib/types';

import { assetFixture, BU, jsonResponse, makeMe, NO_NOTIFICATIONS, stubApi, unit } from './fixtures';
import { schemaErrors } from './openapiSchema';
import {
  checklistFixture,
  ITEM_ID,
  itemFixture,
  metadataFixture,
  OPERATOR,
  OWNER_REF,
  PAYLOAD_HASH,
  platformFixture,
  STOCK_ASSET_ID,
  STOCK_OPERATOR_PERMISSIONS,
  STOCK_VIEWER_PERMISSIONS,
  SUBMISSION_ID,
  submissionFixture,
} from './stockFixtures';

const push = vi.hoisted(() => vi.fn());
const search = vi.hoisted(() => ({ current: '' }));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push }),
  usePathname: () => '/stock/submissions',
  useSearchParams: () => new URLSearchParams(search.current),
}));

// Built from escapes: `make unicode-scan` refuses these characters in tracked files.
const RLO = String.fromCharCode(0x202e);
const SCRIPT = '<script>alert(1)</script>';

const operator = makeMe({ global_permissions: [], business_units: [unit(BU.stock, STOCK_OPERATOR_PERMISSIONS)] });
const viewer = makeMe({ global_permissions: [], business_units: [unit(BU.stock, STOCK_VIEWER_PERMISSIONS)] });
const owner = makeMe({
  global_permissions: [],
  business_units: [unit(BU.stock, [...STOCK_OPERATOR_PERMISSIONS, 'stock.approve', 'stock.platforms.manage'])],
});

type Routes = Parameters<typeof stubApi>[0];
const SUBMISSIONS = '/api/v1/stock/submissions';
const SUBMISSION = `${SUBMISSIONS}/${SUBMISSION_ID}`;
const ITEM = `/api/v1/stock/items/${ITEM_ID}`;

function renderWith(me: Me, view: ReactNode, routes: Routes) {
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    ...routes,
  });
  render(
    <SessionProvider>
      <AppShell>{view}</AppShell>
    </SessionProvider>,
  );
  return api;
}

function page(items: StockSubmissionDetail[]) {
  return jsonResponse({ items, next_cursor: null });
}

function queueRoutes(detail: StockSubmissionDetail, overrides: Routes = {}): Routes {
  return {
    [`GET ${SUBMISSIONS}`]: () => page([detail]),
    [`GET ${SUBMISSION}`]: () => jsonResponse(detail),
    ...overrides,
  };
}

function callOf(api: ReturnType<typeof stubApi>, method: string, path: string) {
  const call = api.calls.find((entry) => entry.method === method && entry.url.pathname === path);
  if (!call) {
    throw new Error(`no ${method} ${path}`);
  }
  return call;
}

function bodyOf(api: ReturnType<typeof stubApi>, method: string, path: string): unknown {
  return JSON.parse(String(callOf(api, method, path).init?.body));
}

function headerOf(api: ReturnType<typeof stubApi>, method: string, path: string, name: string): string | undefined {
  const headers = callOf(api, method, path).init?.headers as Record<string, string> | undefined;
  return headers?.[name];
}

beforeEach(() => {
  search.current = '';
  window.history.replaceState(null, '', '/stock/submissions');
});

afterEach(() => {
  setCsrfToken(null);
  setNavigateForTesting(null);
  setOpenerForTesting(null);
  setBlobSaverForTesting(null);
  push.mockReset();
});

describe('approve dialog', () => {
  it('shows exactly what is approved and sends the payload hash it received', async () => {
    const user = userEvent.setup();
    search.current = `id=${SUBMISSION_ID}`;
    const detail = submissionFixture({
      metadata: { version_number: 2, title: SCRIPT, description: 'Deskripsi', keywords: ['kopi', `uap${RLO}`], categories: ['Food'] },
      release_names: ['Rilis model A', `Rilis${RLO} kedai`],
    });
    const api = renderWith(
      owner,
      <SubmissionQueue />,
      queueRoutes(detail, {
        [`POST ${SUBMISSION}/approve`]: () =>
          jsonResponse(submissionFixture({ status: 'APPROVED_TO_SUBMIT', approved_by: OWNER_REF, approved_at: '2026-12-20T09:00:00Z' })),
      }),
    );

    await user.click(await screen.findByRole('button', { name: 'Tinjau & setujui…' }));
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByTestId('approve-filename')).toHaveTextContent('kbt_abcdefghijkl.mp4');
    expect(within(dialog).getByTestId('approve-title')).toHaveTextContent(SCRIPT);
    expect(document.querySelector('script')).toBeNull();
    expect(within(dialog).getByTestId('approve-keywords')).toHaveTextContent('kopi');
    expect(within(dialog).getByTestId('approve-keywords')).toHaveTextContent(/uap.U\+202E/);
    expect(within(dialog).getByTestId('approve-keywords').textContent).not.toContain(RLO);
    expect(within(dialog).getByTestId('approve-categories')).toHaveTextContent('Food');
    expect(within(dialog).getByTestId('approve-releases')).toHaveTextContent('Rilis model A');
    expect(within(dialog).getByTestId('approve-releases')).toHaveTextContent(/Rilis.U\+202E/);
    expect(within(dialog).getByTestId('approve-attestations')).toHaveTextContent('Klip tidak di-upscale dari resolusi lebih rendah.');
    const checks = within(dialog).getAllByTestId('approve-check');
    expect(checks.map((entry) => entry.getAttribute('data-code'))).toEqual(['TITLE', 'NOT_UPSCALED']);
    expect(checks[0]).toHaveTextContent('Judul 25/70 karakter.');
    expect(window.location.search).toBe(`?id=${SUBMISSION_ID}&approve=1`);

    await user.click(within(dialog).getByRole('button', { name: 'Setujui pengajuan' }));
    await screen.findByText('Pengajuan disetujui. File dan CSV siap diunduh.');
    const body = bodyOf(api, 'POST', `${SUBMISSION}/approve`);
    expect(body).toEqual({ payload_hash: PAYLOAD_HASH });
    expect(schemaErrors('StockSubmissionApprove', body)).toEqual([]);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(window.location.search).toBe(`?id=${SUBMISSION_ID}`);
  });

  it('sends the approver to the MFA step-up and back to the dialog', async () => {
    const user = userEvent.setup();
    const navigate = vi.fn();
    setNavigateForTesting(navigate);
    search.current = `id=${SUBMISSION_ID}`;
    window.history.replaceState(null, '', `/stock/submissions?id=${SUBMISSION_ID}`);
    renderWith(
      owner,
      <SubmissionQueue />,
      queueRoutes(submissionFixture(), {
        [`POST ${SUBMISSION}/approve`]: () =>
          jsonResponse({ code: 'STEP_UP_REQUIRED', message: 'x', request_id: 'r' }, { status: 401 }),
      }),
    );

    await user.click(await screen.findByRole('button', { name: 'Tinjau & setujui…' }));
    await user.click(screen.getByRole('button', { name: 'Setujui pengajuan' }));

    await waitFor(() => expect(navigate).toHaveBeenCalledTimes(1));
    expect(navigate).toHaveBeenCalledWith(
      `/api/v1/auth/login?step_up=1&return_to=${encodeURIComponent(`/stock/submissions?id=${SUBMISSION_ID}&approve=1`)}`,
    );
  });

  it('opens the dialog again on the return from the step-up', async () => {
    search.current = `id=${SUBMISSION_ID}&approve=1`;
    renderWith(owner, <SubmissionQueue />, queueRoutes(submissionFixture()));

    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByRole('button', { name: 'Setujui pengajuan' })).toBeInTheDocument();
    // Opened by the address, not by a click: a stray Enter must not approve.
    await waitFor(() => expect(within(dialog).getByRole('button', { name: 'Batal' })).toHaveFocus());
    expect(within(dialog).getByTestId('approve-releases')).toHaveTextContent('Tanpa rilis');
  });

  it('offers an administrator only the decline of their own request', async () => {
    const user = userEvent.setup();
    search.current = `id=${SUBMISSION_ID}`;
    const permissions = [...STOCK_OPERATOR_PERMISSIONS, 'stock.approve'];
    const requester = makeMe({
      user: { ...owner.user, id: OPERATOR.id, display_name: OPERATOR.display_name },
      roles: [{ grant_id: 'g-admin', role: 'administrator', role_name: 'Administrator', scope_type: 'GLOBAL', business_unit_id: null }],
      global_permissions: [],
      business_units: [unit(BU.stock, permissions)],
    });
    renderWith(requester, <SubmissionQueue />, queueRoutes(submissionFixture()));

    await user.click(await screen.findByRole('button', { name: 'Tinjau…' }));
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).queryByRole('button', { name: 'Setujui pengajuan' })).not.toBeInTheDocument();
    expect(dialog).toHaveTextContent('Ini pengajuan Anda sendiri: penyetuju lain yang menyetujuinya. Anda tetap dapat menolaknya.');
    expect(within(dialog).getByRole('button', { name: 'Tolak pengajuan…' })).toBeInTheDocument();
  });

  it('lets the Owner approve their own request', async () => {
    search.current = `id=${SUBMISSION_ID}`;
    const ownerSelf = makeMe({
      user: { ...owner.user, id: OPERATOR.id, display_name: OPERATOR.display_name },
      roles: [{ grant_id: 'g-owner', role: 'owner', role_name: 'Owner', scope_type: 'GLOBAL', business_unit_id: null }],
      global_permissions: [],
      business_units: owner.business_units,
    });
    renderWith(ownerSelf, <SubmissionQueue />, queueRoutes(submissionFixture()));

    expect(await screen.findByRole('button', { name: 'Tinjau & setujui…' })).toBeInTheDocument();
  });

  it('says what to do when the item’s releases changed after the request', async () => {
    const user = userEvent.setup();
    search.current = `id=${SUBMISSION_ID}`;
    renderWith(
      owner,
      <SubmissionQueue />,
      queueRoutes(submissionFixture(), {
        [`POST ${SUBMISSION}/approve`]: () => jsonResponse({ code: 'FACTS_CHANGED', message: 'x', request_id: 'r' }, { status: 409 }),
      }),
    );

    await user.click(await screen.findByRole('button', { name: 'Tinjau & setujui…' }));
    await user.click(screen.getByRole('button', { name: 'Setujui pengajuan' }));

    expect(await screen.findByText(/Rilis item berubah setelah pengajuan diminta\. Tarik pengajuan ini lalu ajukan lagi\./)).toBeInTheDocument();
  });

  it('tells the approver to decline a request made under rules replaced since', async () => {
    const user = userEvent.setup();
    search.current = `id=${SUBMISSION_ID}`;
    renderWith(
      owner,
      <SubmissionQueue />,
      queueRoutes(submissionFixture(), {
        [`POST ${SUBMISSION}/approve`]: () => jsonResponse({ code: 'RULES_CHANGED', message: 'x', request_id: 'r' }, { status: 409 }),
      }),
    );

    await user.click(await screen.findByRole('button', { name: 'Tinjau & setujui…' }));
    await user.click(screen.getByRole('button', { name: 'Setujui pengajuan' }));

    expect(await screen.findByText(/Penyetuju: tolak pengajuan ini agar diajukan ulang dengan aturan baru\./)).toBeInTheDocument();
  });

  it('does not reopen the dialog for a submission that is no longer waiting', async () => {
    search.current = `id=${SUBMISSION_ID}&approve=1`;
    renderWith(owner, <SubmissionQueue />, queueRoutes(submissionFixture({ status: 'APPROVED_TO_SUBMIT' })));

    await screen.findByTestId('submission-panel');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('declines with a reason the API declares', async () => {
    const user = userEvent.setup();
    search.current = `id=${SUBMISSION_ID}`;
    const api = renderWith(
      owner,
      <SubmissionQueue />,
      queueRoutes(submissionFixture(), {
        [`POST ${SUBMISSION}/decline`]: () => jsonResponse(submissionFixture({ status: 'DECLINED', decline_reason: 'Judul kurang jelas' })),
      }),
    );

    await user.click(await screen.findByRole('button', { name: 'Tinjau & setujui…' }));
    await user.click(screen.getByRole('button', { name: 'Tolak pengajuan…' }));
    await user.type(screen.getByLabelText('Alasan penolakan'), 'Judul kurang jelas');
    await user.click(screen.getByRole('button', { name: 'Kirim penolakan' }));

    await screen.findByText('Pengajuan ditolak.');
    const body = bodyOf(api, 'POST', `${SUBMISSION}/decline`);
    expect(body).toEqual({ reason: 'Judul kurang jelas' });
    expect(schemaErrors('StockSubmissionDecline', body)).toEqual([]);
  });

  it('is not offered to an operator without stock.approve', async () => {
    search.current = `id=${SUBMISSION_ID}`;
    renderWith(operator, <SubmissionQueue />, queueRoutes(submissionFixture()));

    await screen.findByTestId('submission-panel');
    expect(screen.queryByRole('button', { name: 'Tinjau & setujui…' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Tarik pengajuan…' })).toBeInTheDocument();
  });
});

describe('takedown and upload guidance', () => {
  it('asks for a takedown when the rights of an accepted clip were revoked', () => {
    render(<TakedownBanner submission={submissionFixture({ status: 'ACCEPTED', needs_takedown: true, external_asset_id: 'AS-1' })} />);

    expect(TAKEDOWN_TEXT).toBe('Hak pakai dicabut — turunkan klip ini di marketplace, lalu tandai Diturunkan.');
    expect(screen.getByRole('alert')).toHaveTextContent(TAKEDOWN_TEXT);
  });

  it('asks to cancel the upload when the rights are revoked while the marketplace reviews the clip', () => {
    render(<TakedownBanner submission={submissionFixture({ status: 'UNDER_REVIEW', needs_takedown: true })} />);

    expect(CANCEL_UPLOAD_TEXT).toBe(
      'Hak pakai dicabut — batalkan unggahan di marketplace bila masih bisa, lalu catat hasilnya: Ditolak bila batal atau ditolak, atau Diterima lalu Diturunkan.',
    );
    expect(screen.getByRole('alert')).toHaveTextContent(CANCEL_UPLOAD_TEXT);
    expect(screen.getByRole('alert')).not.toHaveTextContent(TAKEDOWN_TEXT);
  });

  it('shows nothing while the clip may stay', () => {
    const { container } = render(<TakedownBanner submission={submissionFixture({ status: 'ACCEPTED' })} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('guides an Adobe upload through the portal or SFTP and the AI checkbox for an AI clip', () => {
    const { rerender } = render(<UploadGuide platformKey="adobe_stock" aiGenerated packageFilename="kbt_abcdefghijkl.mp4" />);
    const guide = screen.getByTestId('upload-guide');
    expect(guide).toHaveTextContent('portal kontributor Adobe Stock');
    expect(guide).toHaveTextContent('SFTP');
    expect(guide).toHaveTextContent('kbt_abcdefghijkl.mp4');
    expect(guide).toHaveTextContent('Created using generative AI tools');

    rerender(<UploadGuide platformKey="adobe_stock" aiGenerated={false} packageFilename="kbt_abcdefghijkl.mp4" />);
    expect(screen.getByTestId('upload-guide')).not.toHaveTextContent('Created using generative AI tools');
  });

  it('guides a Shutterstock upload through the web uploader or FTPS', () => {
    render(<UploadGuide platformKey="shutterstock" aiGenerated={false} packageFilename="kbt_abcdefghijkl.mp4" />);
    expect(screen.getByTestId('upload-guide')).toHaveTextContent('FTPS');
  });
});

describe('package and marketplace status', () => {
  const approved = submissionFixture({ status: 'APPROVED_TO_SUBMIT', approved_by: OWNER_REF, approved_at: '2026-12-20T09:00:00Z' });

  it('downloads the package file and its one-row CSV', async () => {
    const user = userEvent.setup();
    const opened = vi.fn();
    const saved = vi.fn();
    setOpenerForTesting(opened);
    setBlobSaverForTesting(saved);
    search.current = `id=${SUBMISSION_ID}`;
    const api = renderWith(
      operator,
      <SubmissionQueue />,
      queueRoutes(approved, {
        [`POST ${SUBMISSION}/package/file-url`]: () =>
          jsonResponse({
            url: 'http://localhost:3000/media/kbt-media/x?sig=1',
            filename: 'kbt_abcdefghijkl.mp4',
            expires_at: '2026-12-20T09:05:00Z',
            expires_in_seconds: 300,
          }),
        [`POST ${SUBMISSIONS}/package/csv`]: () =>
          new Response('"Filename","Title"\r\n', {
            status: 200,
            headers: { 'Content-Type': 'text/csv; charset=utf-8', 'Content-Disposition': 'attachment; filename="kbt_adobe_stock_20261220.csv"' },
          }),
      }),
    );

    await user.click(await screen.findByRole('button', { name: 'Unduh file kbt_abcdefghijkl.mp4' }));
    await waitFor(() => expect(opened).toHaveBeenCalledWith('http://localhost:3000/media/kbt-media/x?sig=1'));

    await user.click(screen.getByRole('button', { name: 'Unduh CSV metadata' }));
    await waitFor(() => expect(saved).toHaveBeenCalledTimes(1));
    expect(saved.mock.calls[0]?.[1]).toBe('kbt_adobe_stock_20261220.csv');
    const body = bodyOf(api, 'POST', `${SUBMISSIONS}/package/csv`);
    expect(body).toEqual({ platform_key: 'adobe_stock', submission_ids: [SUBMISSION_ID] });
    expect(schemaErrors('StockPackageCsvRequest', body)).toEqual([]);
  });

  it('exports one CSV for every approved submission of a marketplace in the queue', async () => {
    const user = userEvent.setup();
    const saved = vi.fn();
    setBlobSaverForTesting(saved);
    const second = { ...approved, id: '88888888-8888-4888-8888-888888888882', item_title: 'Kopi kedua' };
    const api = renderWith(operator, <SubmissionQueue />, {
      [`GET ${SUBMISSIONS}`]: ({ url }) =>
        url.searchParams.get('status') === 'APPROVED_TO_SUBMIT' ? page([approved, second]) : page([]),
      [`POST ${SUBMISSIONS}/package/csv`]: () => new Response('x', { status: 200, headers: { 'Content-Type': 'text/csv' } }),
    });

    await user.selectOptions(await screen.findByLabelText('Status pengajuan'), 'APPROVED_TO_SUBMIT');
    await user.click(await screen.findByRole('button', { name: 'Unduh CSV Adobe Stock (2 klip)' }));

    await waitFor(() => expect(saved).toHaveBeenCalledTimes(1));
    expect(saved.mock.calls[0]?.[1]).toMatch(/^kbt_adobe_stock_\d{8}\.csv$/);
    expect(bodyOf(api, 'POST', `${SUBMISSIONS}/package/csv`)).toEqual({
      platform_key: 'adobe_stock',
      submission_ids: [SUBMISSION_ID, second.id],
    });
  });

  it('names the submissions that block the marketplace CSV', async () => {
    const user = userEvent.setup();
    const second = { ...approved, id: '88888888-8888-4888-8888-888888888882', item_title: `Kopi${RLO} kedua` };
    renderWith(operator, <SubmissionQueue />, {
      [`GET ${SUBMISSIONS}`]: ({ url }) =>
        url.searchParams.get('status') === 'APPROVED_TO_SUBMIT' ? page([approved, second]) : page([]),
      [`POST ${SUBMISSIONS}/package/csv`]: () =>
        jsonResponse(
          {
            code: 'RIGHTS_BLOCKED',
            message: 'x',
            request_id: 'r',
            field_errors: [{ field: `submission_ids.${second.id}`, code: 'RIGHTS_NOT_CONFIRMED' }],
          },
          { status: 409 },
        ),
    });

    await user.selectOptions(await screen.findByLabelText('Status pengajuan'), 'APPROVED_TO_SUBMIT');
    await user.click(await screen.findByRole('button', { name: 'Unduh CSV Adobe Stock (2 klip)' }));

    const blocked = await screen.findByTestId('csv-blocked');
    expect(blocked).toHaveTextContent(/Kopi.U\+202E. kedua: Hak pakai aset belum dikonfirmasi, atau sudah dicabut\./);
    expect(blocked).not.toHaveTextContent('Uap kopi');
  });

  it('records the upload and the acceptance with idempotency keys and bodies the API declares', async () => {
    const user = userEvent.setup();
    search.current = `id=${SUBMISSION_ID}`;
    const submitted = { ...approved, status: 'SUBMITTED', submitted_at: '2026-12-20T10:00:00Z' };
    let current: StockSubmissionDetail = approved;
    const api = renderWith(
      operator,
      <SubmissionQueue />,
      queueRoutes(approved, {
        [`GET ${SUBMISSION}`]: () => jsonResponse(current),
        [`POST ${SUBMISSION}/mark-submitted`]: () => {
          current = submitted;
          return jsonResponse(submitted);
        },
        [`POST ${SUBMISSION}/mark-accepted`]: () => jsonResponse({ ...submitted, status: 'ACCEPTED', external_asset_id: 'AS-123' }),
      }),
    );

    await user.click(await screen.findByRole('button', { name: 'Tandai sudah dikirim' }));
    await screen.findByText('Status marketplace tersimpan.');
    const sent = bodyOf(api, 'POST', `${SUBMISSION}/mark-submitted`);
    expect(sent).toEqual({ submitted_at: null });
    expect(schemaErrors('StockSubmissionMarkSubmitted', sent)).toEqual([]);
    expect(headerOf(api, 'POST', `${SUBMISSION}/mark-submitted`, 'Idempotency-Key')).toMatch(/^[0-9a-f-]{36}$/);

    await user.type(await screen.findByLabelText('ID aset di marketplace'), 'AS-123');
    await user.click(screen.getByRole('button', { name: 'Tandai diterima' }));
    await screen.findByTestId('submission-status');
    await waitFor(() => expect(screen.getByTestId('submission-status')).toHaveTextContent('Diterima marketplace'));
    const accepted = bodyOf(api, 'POST', `${SUBMISSION}/mark-accepted`);
    expect(accepted).toEqual({ external_asset_id: 'AS-123' });
    expect(schemaErrors('StockSubmissionMarkAccepted', accepted)).toEqual([]);
    expect(headerOf(api, 'POST', `${SUBMISSION}/mark-accepted`, 'Idempotency-Key')).toMatch(/^[0-9a-f-]{36}$/);
  });

  it('shows a reader statuses without forms or downloads', async () => {
    search.current = `id=${SUBMISSION_ID}`;
    renderWith(viewer, <SubmissionQueue />, queueRoutes(approved));

    await screen.findByTestId('submission-panel');
    expect(screen.queryByRole('button', { name: /Unduh file/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Tandai sudah dikirim' })).not.toBeInTheDocument();
  });

  it('renders a rejection note as text', async () => {
    search.current = `id=${SUBMISSION_ID}`;
    renderWith(
      viewer,
      <SubmissionQueue />,
      queueRoutes(submissionFixture({ status: 'REJECTED', rejection_code: 'METADATA', status_note: SCRIPT })),
    );

    expect(await screen.findByTestId('submission-note')).toHaveTextContent(SCRIPT);
    expect(screen.getByTestId('submission-panel')).toHaveTextContent('Metadata tidak sesuai');
    expect(document.querySelector('script')).toBeNull();
  });
});

describe('item submissions', () => {
  function itemRoutes(overrides: Routes = {}): Routes {
    return {
      [`GET ${ITEM}`]: () => jsonResponse(itemFixture({ current_metadata_version_id: metadataFixture().id })),
      [`GET ${ITEM}/metadata-versions`]: () => jsonResponse({ items: [metadataFixture()], next_cursor: null }),
      [`GET ${ITEM}/checklist`]: () => jsonResponse(checklistFixture()),
      [`GET /api/v1/assets/${STOCK_ASSET_ID}`]: () =>
        jsonResponse(assetFixture({ id: STOCK_ASSET_ID, business_unit_id: BU.stock.id, thumbnail: null })),
      'GET /api/v1/tasks': () => jsonResponse({ items: [], next_cursor: null }),
      'GET /api/v1/stock/platforms': () =>
        jsonResponse({ items: [platformFixture({ enabled: true }), platformFixture({ platform_key: 'shutterstock', enabled: false })] }),
      [`GET ${SUBMISSIONS}`]: () => page([]),
      ...overrides,
    };
  }

  it('requests approval with the checked attestations, the metadata and rules shown, and an idempotency key', async () => {
    const user = userEvent.setup();
    const api = renderWith(
      operator,
      <StockItemView itemId={ITEM_ID} />,
      itemRoutes({ [`POST ${SUBMISSIONS}`]: () => jsonResponse(submissionFixture(), { status: 201 }) }),
    );

    await user.click(await screen.findByRole('button', { name: 'Minta persetujuan Adobe Stock…' }));
    expect(screen.queryByRole('button', { name: 'Minta persetujuan Shutterstock…' })).not.toBeInTheDocument();
    const dialog = await screen.findByRole('dialog');
    expect(screen.getByRole('region', { name: 'Pengajuan marketplace' })).not.toContainElement(dialog);
    const send = await within(dialog).findByRole('button', { name: 'Kirim ke penyetuju' });
    expect(send).toBeDisabled();
    await user.click(within(dialog).getByRole('checkbox', { name: 'Klip tidak di-upscale dari resolusi lebih rendah.' }));
    expect(send).toBeEnabled();
    await user.click(send);

    await screen.findByText('Pengajuan dikirim ke penyetuju.');
    const body = bodyOf(api, 'POST', SUBMISSIONS);
    expect(body).toEqual({
      item_id: ITEM_ID,
      platform_key: 'adobe_stock',
      metadata_version_id: metadataFixture().id,
      rule_set_version: 'adobe_stock.video.2026-12-20',
      attestations: { NOT_UPSCALED: true },
    });
    expect(schemaErrors('StockSubmissionCreate', body)).toEqual([]);
    expect(headerOf(api, 'POST', SUBMISSIONS, 'Idempotency-Key')).toMatch(/^[0-9a-f-]{36}$/);
    const listed = api.calls.find((call) => call.method === 'GET' && call.url.pathname === SUBMISSIONS);
    expect(listed?.url.searchParams.get('item_id')).toBe(ITEM_ID);
  });

  it('shows the field the API refused in the request dialog', async () => {
    const user = userEvent.setup();
    renderWith(
      operator,
      <StockItemView itemId={ITEM_ID} />,
      itemRoutes({
        [`POST ${SUBMISSIONS}`]: () =>
          jsonResponse(
            { code: 'SUBMISSION_OPEN_EXISTS', message: 'x', request_id: 'req-9', field_errors: [{ field: 'platform_key', code: 'SUBMISSION_OPEN_EXISTS' }] },
            { status: 409 },
          ),
      }),
    );

    await user.click(await screen.findByRole('button', { name: 'Minta persetujuan Adobe Stock…' }));
    const dialog = await screen.findByRole('dialog');
    await user.click(await within(dialog).findByRole('checkbox', { name: 'Klip tidak di-upscale dari resolusi lebih rendah.' }));
    await user.click(within(dialog).getByRole('button', { name: 'Kirim ke penyetuju' }));

    expect(
      await within(dialog).findByText('Sudah ada pengajuan terbuka untuk item dan marketplace ini. (ID permintaan: req-9)'),
    ).toBeInTheDocument();
  });

  it('lists the item’s submissions with a takedown warning and offers no new request while one is open', async () => {
    renderWith(
      operator,
      <StockItemView itemId={ITEM_ID} />,
      itemRoutes({
        [`GET ${SUBMISSIONS}`]: () => page([submissionFixture({ status: 'ACCEPTED', needs_takedown: true, external_asset_id: 'AS-1' })]),
      }),
    );

    const row = await screen.findByTestId('item-submission');
    expect(row).toHaveTextContent('Diterima marketplace');
    expect(within(row).getByRole('link', { name: /Buka pengajuan/ })).toHaveAttribute('href', `/stock/submissions?id=${SUBMISSION_ID}`);
    expect(screen.getByRole('alert')).toHaveTextContent(TAKEDOWN_TEXT);
    expect(screen.queryByRole('button', { name: 'Minta persetujuan Adobe Stock…' })).not.toBeInTheDocument();
  });

  it('offers a reader no request', async () => {
    renderWith(viewer, <StockItemView itemId={ITEM_ID} />, itemRoutes());

    await screen.findByTestId('item-submissions');
    expect(screen.queryByRole('button', { name: /Minta persetujuan/ })).not.toBeInTheDocument();
  });
});

describe('stock overview', () => {
  it('counts submissions waiting for approval and clips to take down', async () => {
    renderWith(owner, <StockOverview />, {
      [`GET ${SUBMISSIONS}`]: ({ url }) => {
        const status = url.searchParams.get('status');
        if (status === 'READY_FOR_APPROVAL') {
          return page([submissionFixture(), submissionFixture({ id: '88888888-8888-4888-8888-888888888883' })]);
        }
        if (status === 'ACCEPTED') {
          return page([
            submissionFixture({ status: 'ACCEPTED', needs_takedown: true }),
            submissionFixture({ id: '88888888-8888-4888-8888-888888888884', status: 'ACCEPTED' }),
          ]);
        }
        if (status === 'SUBMITTED') {
          return page([submissionFixture({ id: '88888888-8888-4888-8888-888888888885', status: 'SUBMITTED', needs_takedown: true })]);
        }
        return page([]);
      },
      'GET /api/v1/stock/royalties/imports': () => jsonResponse({ items: [], next_cursor: null }),
      'GET /api/v1/stock/reports/performance': ({ url }) =>
        jsonResponse({ business_unit_id: BU.stock.id, group_by: 'item', from: url.searchParams.get('from'), to: url.searchParams.get('to'), rows: [] }),
    });

    await waitFor(() => expect(screen.getByTestId('summary-pending')).toHaveTextContent(/^2$/));
    await waitFor(() => expect(screen.getByTestId('summary-takedown')).toHaveTextContent(/^2$/));
    expect(screen.getByRole('link', { name: /Pengajuan/ })).toHaveAttribute('href', '/stock/submissions');
    await waitFor(() => expect(screen.getByTestId('summary-unmatched')).toHaveTextContent(/^0$/));
  });
});
