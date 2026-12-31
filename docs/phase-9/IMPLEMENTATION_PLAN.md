# Phase 9 — Implementation plan

**Goal:** every rupiah that leaves is recorded once with its unit and kind; the Owner sees what each unit earned and what money came
and went; bills are not forgotten; the company's written rules are in one place, versioned, and the AI reads only the ones in force; one
search box finds everything the reader may see.

**Spec:** `docs/phase-9/DESIGN.md` (approved 2026-12-31 with the recommendations of its section 10).

**Execution:** native, test first, one independent review at the end of every milestone and one fix pass. Decisions the spec left open
are numbered here; later ones go to `docs/phase-9/BUILD_RULINGS.md`.

## Global constraints

- Money is `numeric(14,2)` rupiah, text at the API, summed by PostgreSQL. No model computes, rounds or explains a figure.
- Nothing is typed twice: what the coffee shop, Client Services and Stock already hold is read from there, never copied.
- No permission outside the table of DESIGN section 8. "Bersama" (no unit) is for global roles only, in the service and in the database.
- No bank, tax or payment connection. Nothing here pays anybody.
- One migration per milestone (`0015`, `0017`; `0016` came out of the review of the first), each reversible or refusing to go back once it holds data.

## Decisions

### Costs

1. **One table, `expenses`**, the one Phase 8 made for campaigns. `business_unit_id IS NULL` is "Bersama"; its rows are visible only to a
   session that sees every active unit (`app.sees_every_unit()`), so no new setting is needed for row-level security.
2. **The day of the cost (`spent_on`) puts it in a month of the result; the day it was paid (`paid_on`) puts it in a month of the cash
   flow.** A bill is a cost without `paid_on`, with a due date.
3. **States:** `WAITING`, `BOOKED`, `DECLINED`, `WITHDRAWN`. Only `BOOKED` counts anywhere. What waits is shown beside the result with its
   amount, so a rosy figure is never shown without saying so.
4. **More than Rp 2.000.000 waits** for `finance.expenses.approve` with step-up, by another person; the global Owner may decide their own,
   recorded as `own_request`. This holds for costs of a campaign as well, and across campaigns, or the limit could be walked around.
5. **A mistake is taken back by a mirror row**, as in Phase 8. What needed approval is taken back only by who may approve, with step-up. In a
   locked month the mirror stands on today instead.
6. **Months are locked by the Owner, one company-wide, oldest first or in any order, only when over and when nothing in them waits.** There is
   no unlock. The lock stops costs and payments dated in the month; the figures of the units follow their own rules, and the page says so.
   A trigger holds it for every role.
7. **Copying a cost of last month** opens the form filled in; a person sends it.
8. **A proof** goes through the scan of Phase 4 (`EXPENSE_PROOF`) and is handed out only through its cost. A file needs a unit, so the proof of
   a shared cost is filed under Client Services; nobody reaches it from there.

### Figures

9. **Result of a unit** (DESIGN section 3), each line rounded to whole rupiah in SQL and the result added from the rounded lines, so that the
   page adds up. Kopi has one more line than the design: money given back for orders that still count as sales. Without it a refund
   would not lower the result.
10. **Cash flow** counts money that moved: coffee shop payments except marketplace ones, marketplace payouts on the day they were recorded,
    client money by the day received; out: goods received, drawer cash-outs, refunds, client refunds, paid costs. Money the owner puts in or
    takes out of the drawer stays inside the company and is left out. Royalties are not in it: the application knows the statement, not
    the day the money arrived; the page says how much is left out.
11. **No total result over the units.** They count sales at different moments. Only the cash flow is added up.
12. **Names in the receivables** are for who may read them in their own module; everybody with `finance.read` sees the totals.

### Knowledge Base

13. **Code searches, the model does not.** An agent run has one model call (ADR-008), so what a tool finds would arrive after the model has
    written. The passages (at most three, only of documents in force, only of the task's unit and of all units, only when the requester may
    read them) are found from the task's title and description before the call and stand in the prompt as untrusted text. The run remembers
    which versions were shown, and the page of the run and of the task names them.
14. **The brand voice of Phase 8 stays where it is** and is linked from the Knowledge Base. Moving it would put another person's approval
    between the marketing operator and a wording.
15. **Full-text search** with PostgreSQL's `indonesian` configuration over sections, weighted title first.

### Search and integrations

16. **Search asks each module** with the reader's own permissions, at most five results each, nothing stored. Phone numbers and amounts are
    neither searched nor shown.
17. **The integrations page is a list in code**, with the state the running configuration really has.

## Milestone 1 — costs, bills, months, result, cash flow, receivables

- [x] **T1 Policy and schema.** `finance.read/expenses.record/expenses.approve/periods.close` with the matrix test; `0015_finance`: `expenses`
  widened, `expense_transitions`, `finance_period_locks`, `app.sees_every_unit()`, guards, proof purpose; models.
  Tests: `test_finance_db_security.py`, `test_migrations.py`.
- [x] **T2 Costs and bills.** `domains/finance/expenses.py`, `months.py`, proofs, `api/v1/finance_expenses.py`; campaign costs follow the limit.
  Tests: every state, two people, Owner's own, isolation, "Bersama", locked month, races, replay.
- [x] **T3 Figures.** `statement.py`, `cash_flow.py`, `receivables.py`, CSV; `api/v1/finance_reports.py`. Test: one example month over the three
  units against sums worked out by hand.
- [x] **T4 Owner's rules.** Bill due, last month without costs, negative result; for "Bersama" too; the scheduler counts the same.
- [x] **T5 Screens.** `Sales & Finance`: Ringkasan, Biaya & Tagihan, Piutang, Arus Kas. Vitest, `e2e/phase9.spec.ts`.
- [x] **T6 Documents, independent review, fix pass.**

## Milestone 2 — Knowledge Base

- [x] **T7 Policy and schema.** `knowledge.read/edit/approve`; `0017_knowledge`.
- [x] **T8 Documents.** Draft, waiting, in force, replaced; approval by another person; "Semua unit" only by the Owner; search.
- [x] **T9 The AI reads.** Passages in the prompt (`orchestrator.v8`), remembered by the run, budget re-measured; evaluation suite with a document
  that gives orders, a document of another unit and a draft.
- [x] **T10 Screens, documents, review, fix pass.**

## Milestone 3 — search, integrations

- [x] **T11 Search.** `domains/search/`, one endpoint, box in the top bar.
- [x] **T12 Integrations page.**
- [x] **T13 Validation report, review, fix pass, user guide.**

## Review focus

1. A figure that is right in each part and wrong in the sum (rounding, a refund counted twice, goods paid from the drawer counted twice).
2. Somebody with a role in one unit who learns a shared cost, or another unit's, from a total, an export, an error or a proof.
3. A cost that slips into a locked month: approval, payment, reversal, two requests at once.
4. A person approving their own cost by recording it as a campaign cost, splitting it, or taking an approved one back.
5. A document that tells the AI what to do; a draft or a replaced version reaching the prompt.
