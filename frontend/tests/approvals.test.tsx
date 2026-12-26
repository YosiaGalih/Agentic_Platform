import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it } from 'vitest';

import { ApprovalDetailView } from '@/components/approvals/ApprovalDetailView';
import { AppShell } from '@/components/AppShell';
import { setCsrfToken } from '@/lib/api';
import { SessionProvider } from '@/lib/session';
import type { Approval } from '@/lib/types';

import { BU, jsonResponse, makeMe, NO_NOTIFICATIONS, OWNER_BU_PERMISSIONS, stubApi, unit } from './fixtures';

const APPROVAL_ID = '66666666-6666-4666-8666-666666666666';
const HASH = 'a'.repeat(64);
const RLO = String.fromCodePoint(0x202e);

function approval(overrides: Partial<Approval> = {}): Approval {
  return {
    id: APPROVAL_ID,
    business_unit_id: BU.client.id,
    run_id: '44444444-4444-4444-8444-444444444444',
    step_id: '77777777-7777-4777-8777-777777777777',
    task_id: '55555555-5555-4555-8555-555555555555',
    task_title: 'Update klien',
    tool_name: 'send_client_message',
    risk_level: 'MEDIUM',
    status: 'PENDING',
    summary: 'Kirim email ke Klien',
    payload: {
      recipient_name: 'Klien',
      channel: 'EMAIL',
      subject: 'Update',
      body: `<img src=x onerror="alert(1)"> lihat <b>ini</b> ${RLO}fdp.exe`,
    },
    payload_hash: HASH,
    requested_by: { id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', display_name: 'Owner Demo' },
    requested_at: '2026-01-01T00:00:00Z',
    expires_at: '2026-01-02T00:00:00Z',
    decided_by: null,
    decided_at: null,
    decision_reason: null,
    requires_step_up: false,
    self_approval: true,
    can_decide: true,
    ...overrides,
  };
}

function renderApproval(data: Approval, after: Approval = data) {
  const me = makeMe({ business_units: [unit(BU.client, OWNER_BU_PERMISSIONS)] });
  let decided = false;
  const api = stubApi({
    'GET /api/v1/me': () => jsonResponse(me),
    'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    [`GET /api/v1/approvals/${APPROVAL_ID}`]: () => jsonResponse(decided ? after : data),
    [`POST /api/v1/approvals/${APPROVAL_ID}/approve`]: () => {
      decided = true;
      return jsonResponse(after);
    },
    [`POST /api/v1/approvals/${APPROVAL_ID}/reject`]: () => {
      decided = true;
      return jsonResponse(after);
    },
  });
  render(
    <SessionProvider>
      <AppShell>
        <ApprovalDetailView approvalId={APPROVAL_ID} />
      </AppShell>
    </SessionProvider>,
  );
  return api;
}

afterEach(() => {
  setCsrfToken(null);
  window.localStorage.clear();
});

describe('Approval detail', () => {
  it('renders the payload as text: no markup is interpreted and hidden characters are revealed', async () => {
    renderApproval(approval());

    const payload = await screen.findByTestId('approval-payload');
    expect(payload.tagName).toBe('PRE');
    expect(payload.querySelector('img, b')).toBeNull();
    expect(document.querySelector('img')).toBeNull();
    expect(payload.textContent).toContain('<img src=x onerror=\\"alert(1)\\">');
    expect(payload.textContent).toContain('⟦U+202E⟧fdp.exe');
    expect(payload.textContent).not.toContain(RLO);
    expect(screen.getByRole('note')).toHaveTextContent('karakter tersembunyi');
    expect(screen.getByTestId('payload-hash')).toHaveTextContent(HASH);
  });

  it('reveals hidden characters in the task title as well', async () => {
    renderApproval(approval({ task_title: `Update ${RLO}klien` }));

    const link = await screen.findByRole('link', { name: 'Update ⟦U+202E⟧klien' });
    expect(link.textContent).not.toContain(RLO);
  });

  it('approves with the hash of exactly the payload shown', async () => {
    const { calls } = renderApproval(approval(), approval({ status: 'APPROVED', can_decide: false }));

    await userEvent.click(await screen.findByRole('button', { name: 'Setujui' }));

    const post = calls.find((call) => call.method === 'POST');
    expect(post?.url.pathname).toBe(`/api/v1/approvals/${APPROVAL_ID}/approve`);
    expect(JSON.parse(String(post?.init?.body))).toEqual({ payload_hash: HASH, reason: null });
    expect((post?.init?.headers as Record<string, string>)['X-CSRF-Token']).toBe('csrf-test-token');
    expect(await screen.findByText('Approval disetujui.')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId('approval-status')).toHaveTextContent('Disetujui'));
    expect(screen.queryByTestId('decision-form')).toBeNull();
  });

  it('requires a reason to reject and sends it', async () => {
    const { calls } = renderApproval(approval(), approval({ status: 'REJECTED', can_decide: false }));

    await userEvent.click(await screen.findByRole('button', { name: 'Tolak' }));
    expect(screen.getByText('Alasan penolakan wajib diisi.')).toBeInTheDocument();
    expect(calls.filter((call) => call.method === 'POST')).toHaveLength(0);

    await userEvent.type(screen.getByLabelText('Alasan (wajib untuk menolak)'), 'Jangan kirim dulu');
    await userEvent.click(screen.getByRole('button', { name: 'Tolak' }));

    const post = calls.find((call) => call.method === 'POST');
    expect(post?.url.pathname).toBe(`/api/v1/approvals/${APPROVAL_ID}/reject`);
    expect(JSON.parse(String(post?.init?.body))).toEqual({ reason: 'Jangan kirim dulu' });
    expect(await screen.findByText('Approval ditolak.')).toBeInTheDocument();
  });

  it('shows no decision form when the API says the user may not decide', async () => {
    renderApproval(approval({ can_decide: false, risk_level: 'HIGH', requires_step_up: true }));

    expect(await screen.findByTestId('cannot-decide')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Setujui' })).toBeNull();
  });

  it('warns that a high-risk decision needs a fresh MFA', async () => {
    renderApproval(approval({ risk_level: 'HIGH', requires_step_up: true, self_approval: false }));

    const form = await screen.findByTestId('decision-form');
    expect(within(form).getByText(/verifikasi MFA terbaru/)).toBeInTheDocument();
  });

  it('explains a payload that changed since it was shown (PAYLOAD_MISMATCH)', async () => {
    const me = makeMe({ business_units: [unit(BU.client, OWNER_BU_PERMISSIONS)] });
    stubApi({
      'GET /api/v1/me': () => jsonResponse(me),
      'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
      [`GET /api/v1/approvals/${APPROVAL_ID}`]: () => jsonResponse(approval()),
      [`POST /api/v1/approvals/${APPROVAL_ID}/approve`]: () =>
        jsonResponse({ code: 'PAYLOAD_MISMATCH', message: 'x', request_id: 'req-1' }, { status: 409 }),
    });
    render(
      <SessionProvider>
        <AppShell>
          <ApprovalDetailView approvalId={APPROVAL_ID} />
        </AppShell>
      </SessionProvider>,
    );

    await userEvent.click(await screen.findByRole('button', { name: 'Setujui' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Isi tindakan berbeda dari yang Anda lihat');
  });

  it('does not call the API for an id that is not a UUID', async () => {
    const me = makeMe();
    const { calls } = stubApi({
      'GET /api/v1/me': () => jsonResponse(me),
      'GET /api/v1/notifications/summary': () => jsonResponse(NO_NOTIFICATIONS),
    });
    render(
      <SessionProvider>
        <AppShell>
          <ApprovalDetailView approvalId="../../users" />
        </AppShell>
      </SessionProvider>,
    );

    expect(await screen.findByText('Data tidak ditemukan.')).toBeInTheDocument();
    // The bell's request can start a tick after the page renders, so wait for it.
    await waitFor(() =>
      expect(calls.map((call) => call.url.pathname)).toEqual(['/api/v1/me', '/api/v1/notifications/summary']),
    );
  });
});
