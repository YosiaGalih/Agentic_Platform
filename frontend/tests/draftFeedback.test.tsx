import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { DraftFeedback } from '@/components/agents/DraftFeedback';
import { TaskDrafts, useTaskDrafts } from '@/components/agents/TaskDrafts';
import { setCsrfToken } from '@/lib/api';
import type { DraftRating, TaskDraft } from '@/lib/types';

import { jsonResponse, stubApi } from './fixtures';
import { schemaErrors } from './openapiSchema';

vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => '/agents' }));

const RUN_ID = '44444444-4444-4444-8444-444444444444';
const STEP_ID = '88888888-8888-4888-8888-888888888888';
const TASK_ID = '55555555-5555-4555-8555-555555555555';
const PATH = `/api/v1/agent-runs/${RUN_ID}/steps/${STEP_ID}/feedback`;
const RLO = String.fromCodePoint(0x202e);

function rating(overrides: Partial<DraftRating> = {}): DraftRating {
  return {
    verdict: 'USED',
    reason: null,
    note: null,
    source: 'BUTTON',
    decided_by: { id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', display_name: 'Owner Demo' },
    decided_at: '2026-12-25T03:00:00Z',
    version: 1,
    ...overrides,
  };
}

function show(feedback: DraftRating | null, canRate = true) {
  return render(<DraftFeedback runId={RUN_ID} stepId={STEP_ID} feedback={feedback} canRate={canRate} />);
}

const sent = (calls: ReturnType<typeof stubApi>['calls']) =>
  calls.filter((call) => call.method === 'PUT').map((call) => JSON.parse(String(call.init?.body)) as unknown);

afterEach(() => setCsrfToken(null));

describe('rating a draft', () => {
  it('offers nothing for a step that cannot be rated', () => {
    const { container } = show(null, false);
    expect(container).toBeEmptyDOMElement();
  });

  it('records "Dipakai" in one click', async () => {
    const { calls } = stubApi({ [`PUT ${PATH}`]: () => jsonResponse(rating()) });
    show(null);
    expect(screen.getByText('Belum dinilai')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Dipakai' }));
    expect(await screen.findByTestId('draft-verdict')).toHaveTextContent('Dipakai');
    expect(sent(calls)).toEqual([{ verdict: 'USED', expected_version: 0 }]);
    expect(schemaErrors('DraftRatingIn', sent(calls)[0])).toEqual([]);
  });

  it('asks why a draft was not used before it records that', async () => {
    const { calls } = stubApi({
      [`PUT ${PATH}`]: () => jsonResponse(rating({ verdict: 'NOT_USED', reason: 'STYLE', note: 'Terlalu kaku' })),
    });
    show(null);
    await userEvent.click(screen.getByRole('button', { name: 'Tidak dipakai' }));
    expect(sent(calls)).toEqual([]);
    const reason = screen.getByLabelText('Alasan');
    expect(within(reason).getAllByRole('option').map((option) => option.textContent)).toEqual([
      'Pilih alasan',
      'Tidak akurat',
      'Gaya bahasa tidak cocok',
      'Sudah ada',
      'Tidak dibutuhkan',
      'Lainnya',
    ]);
    const save = screen.getByRole('button', { name: 'Simpan penilaian' });
    expect(save).toBeDisabled();
    await userEvent.selectOptions(reason, 'STYLE');
    await userEvent.type(screen.getByLabelText('Catatan (opsional)'), 'Terlalu kaku');
    await userEvent.click(save);
    expect(await screen.findByTestId('draft-verdict')).toHaveTextContent('Tidak dipakai');
    expect(screen.getByText(/Gaya bahasa tidak cocok/)).toBeInTheDocument();
    expect(screen.getByText(/Terlalu kaku/)).toBeInTheDocument();
    expect(sent(calls)).toEqual([{ verdict: 'NOT_USED', reason: 'STYLE', note: 'Terlalu kaku', expected_version: 0 }]);
    expect(schemaErrors('DraftRatingIn', sent(calls)[0])).toEqual([]);
  });

  it('lets the person change their mind, on the version they saw', async () => {
    const { calls } = stubApi({ [`PUT ${PATH}`]: () => jsonResponse(rating({ version: 4 })) });
    show(rating({ verdict: 'NOT_USED', reason: 'DUPLICATE', version: 3 }));
    expect(screen.queryByRole('button', { name: 'Dipakai' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Ubah penilaian' }));
    await userEvent.click(screen.getByRole('button', { name: 'Dipakai' }));
    expect(await screen.findByTestId('draft-verdict')).toHaveTextContent('Dipakai');
    expect(sent(calls)).toEqual([{ verdict: 'USED', expected_version: 3 }]);
  });

  it('says a rating came from what the person did with the draft', () => {
    show(rating({ source: 'ACTION' }), false);
    expect(screen.getByTestId('draft-verdict')).toHaveTextContent('Dipakai');
    expect(screen.getByText(/tercatat dari tindakan/)).toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('explains a rating someone else just gave, without calling it a task', async () => {
    stubApi({ [`PUT ${PATH}`]: () => jsonResponse({ code: 'VERSION_CONFLICT', message: 'x' }, { status: 409 }) });
    show(null);
    await userEvent.click(screen.getByRole('button', { name: 'Dipakai' }));
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Draf ini baru saja dinilai orang lain');
    expect(alert).not.toHaveTextContent('Task');
  });

  it('shows a newer rating the page brings in, and names and notes as plain text', () => {
    const { rerender } = show(null);
    rerender(
      <DraftFeedback
        runId={RUN_ID}
        stepId={STEP_ID}
        canRate
        feedback={rating({ verdict: 'NOT_USED', reason: 'OTHER', note: `<b>catatan</b> ${RLO}x`, version: 2 })}
      />,
    );
    expect(screen.getByTestId('draft-verdict')).toHaveTextContent('Tidak dipakai');
    const note = screen.getByText(/<b>catatan<\/b>/);
    expect(note.textContent).not.toContain(RLO);
  });
});

function Drafts() {
  return <TaskDrafts drafts={useTaskDrafts(TASK_ID)} />;
}

describe('the drafts of a task', () => {
  const draft = (overrides: Partial<TaskDraft> = {}): TaskDraft => ({
    run_id: RUN_ID,
    step_id: STEP_ID,
    tool_name: 'create_stock_idea_draft',
    title: 'Payung di hujan',
    draft_id: null,
    post_ids: [],
    finished_at: '2026-12-25T03:00:00Z',
    feedback: null,
    can_rate: true,
    ...overrides,
  });

  it('lists what the agent drafted with its rating, leaving out what other panels show', async () => {
    stubApi({
      'GET /api/v1/agent-draft-ratings': ({ url }) => {
        expect(url.searchParams.get('task_id')).toBe(TASK_ID);
        return jsonResponse({
          items: [
            draft(),
            draft({ step_id: '88888888-8888-4888-8888-888888888889', draft_id: '99999999-9999-4999-8999-999999999991', tool_name: 'draft_client_message', title: null }),
          ],
        });
      },
    });
    render(<Drafts />);
    const row = await screen.findByTestId('task-draft');
    expect(row).toHaveTextContent('Payung di hujan');
    expect(row).toHaveTextContent('Draf ide klip stok');
    expect(within(row).getByRole('link', { name: 'Lihat run' })).toHaveAttribute('href', `/agents/runs/${RUN_ID}`);
    expect(within(row).getByRole('button', { name: 'Dipakai' })).toBeInTheDocument();
  });

  it('stays out of the way while there is nothing to rate', async () => {
    const { calls } = stubApi({ 'GET /api/v1/agent-draft-ratings': () => jsonResponse({ items: [] }) });
    const { container } = render(<Drafts />);
    await vi.waitFor(() => expect(calls).toHaveLength(1));
    expect(container).toBeEmptyDOMElement();
  });
});
