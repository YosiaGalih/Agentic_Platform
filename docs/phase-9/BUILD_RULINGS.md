# Phase 9 — build rulings

Decisions taken while building, where `DESIGN.md` and the numbered decisions of `IMPLEMENTATION_PLAN.md` left something open.
Each says what was decided, why, and what it costs if it is wrong.

## Milestone 1 — costs, bills, months, result, cash flow, receivables

### Costs

1. **What happened to a cost is a table of its own, `expense_events`** (`APPROVED`, `DECLINED`, `WITHDRAWN`, `PAID`), written in the same
   transaction. The page shows it as history. *If wrong:* the audit log holds the same facts.
2. **Kinds:** `GAJI`, `SEWA`, `UTILITAS`, `LANGGANAN`, `IKLAN`, `PERALATAN`, `TRANSPORT`, `JASA`, `PAJAK_IZIN`, `LAIN_LAIN`. `BAHAN` stays for costs of a
   campaign only; elsewhere it is refused (`NOT_HERE`), because goods are counted when they are received. *If wrong:* one more kind.
3. **What a cost must say:** whom was paid (120 letters), for `LAIN_LAIN` also what for; the way it was paid when it is paid; a due date when it
   is not, and no due date when it is (`PAID_ALREADY`). Days from 2020 to 62 days ahead (due: 366); at most Rp 1.000.000.000.
   *If wrong:* a limit in one file.
4. **A large cost of the Owner waits as well** and is then decided by the Owner, recorded as `own_request`. One rule for everybody, and a second
   look before a large amount counts. *If wrong:* one more click for the Owner.
5. **Cutting one payment into pieces does not avoid the limit.** What the same person booked without approval for the same unit, day,
   kind and payee is added to the new amount, whatever campaign it was written under. *Side effect:* two honest payments of the same kind to the same payee on one day wait
   when together they pass the limit. *Not caught:* pieces on different days or to different payees; the Owner sees those in the list.
6. **The limit of Rp 2.000.000 is in the code and in a trigger of the database**, for every writer. Changing it needs a migration.
7. **Only its writer withdraws a waiting cost;** who may approve declines it, with a reason.
8. **What the Owner approved is taken back only by who may approve, with step-up.** The mirror repeats kind, payee, unit and days of the
   original and has a negative amount; in a locked month it stands on today, and its page says so.
9. **A cost taken back in the period is listed beside its mirror,** so the list and the figure agree.
10. **Proofs come after the cost:** first it is recorded, then its page asks for the receipt. At most five, JPEG, PNG or PDF up to 5 MiB, also
    for a locked month (a receipt changes no figure). One that is still being scanned or was refused cannot be downloaded.
11. **The proof of a shared cost is filed under Client Services** with its own purpose, because a file needs a unit; asked for there it is 404.
12. **"Bersama" is for roles over the whole company:** recording, reading, approving. A role in one unit gets 404 for such a cost and learns
    neither amount nor number from lists, totals, exports or the list of months (`waits: null`).

### Months

13. **`finance.periods.close` is a permission over the whole company;** the lock holds for every unit at once. There is no unlock.
14. **A month is refused while something dated in it waits** (`MONTH_WAITS`). The lock and every writer take the same advisory lock, so a cost
    written at that moment is either in before the lock or refused after it.

### Figures

15. **Cash out of the drawer is a line of the result of the coffee shop, not only of the cash flow** ("Kas keluar dari laci"). The plan had
    forgotten it; ice bought from the drawer would have lowered nothing. The form for costs says not to record it again.
16. **Money given back counts by the day it went back.** An order that was paid cannot be cancelled, so every refund belongs to an order that
    still counts as a sale. Refunds through a marketplace are in the result and not in the cash flow: they lower the payout.
17. **Every figure is the sum of the rows of one query,** and the same query lists the rows. The rows open only for who may read them in their
    own module; others see the figure without a link. The Auditor therefore opens only costs and royalties.
18. **"The month before" is the whole month,** and the running month is marked, so nobody compares nine days with thirty.
19. **"Costs not recorded" means no booked cost dated in the month.** A cost taken back in the same month does not count as recorded; one that
    was taken back later does, because the month was looked at with it.
20. **Days:** goods by business date, payouts by the day they were written down, royalties by the date in the statement, everything of
    finance itself by the calendar day in Jakarta (the cutoff hour of the shop is not used).
21. **Receivables of the shop** are completed orders of direct channels with a rest; a list holds at most 200, the sum is over all.
22. **The CSV of the result has one row per unit and line,** with the basis beside it. Dollars stand in rows of their own, "Tidak dijumlahkan".

### Recommendations of the Owner

23. **Four rules instead of three.** `FINANCE_BILL_DUE` (3 days ahead), `FINANCE_NO_COSTS` and `FINANCE_LOSS` (last whole month) are the design's;
    `FINANCE_COST_WAITING` (after 1 day) was added: a cost nobody decides also keeps its month from being locked. *If wrong:* the Owner
    switches the rule off.
24. **`FINANCE_NO_COSTS` stays silent for a unit without any money** in the month and before. A shop that took money out of its drawer and sold
    nothing gets both this one and the loss.
25. **A title names the kind and the amount, never the payee.** The morning notice is written by another process that must not read names.
26. **What belongs to the whole company has no unit** (`business_unit_id` null, code `COMPANY`, shown as "Bersama"), also when it is put off.
27. **The scheduler may read what it needs to count the same:** amounts, kinds, states and days of costs, orders, payments, refunds, royalty
    lines. Never payee, note, reason or title. The grants name each column (`0015_finance`).

### Screens

28. **"Tagihan" and "Menunggu" start with all months,** the full list with the running one.
29. **A dialog that needs a new sign-in stays in the address** (`?do=approve`), and opens again only for who may do it.
30. **Copying is a filled-in form** (`/finance/expenses/new?copy=…`): the same day in the running month, the due date as many months later as
    the cost itself, unpaid. Nothing is written until a
    person sends it. Costs of a campaign are not copied.
31. **The page of a campaign** says its costs lower the monthly result in Keuangan, not the gross profit in the coffee shop's own report.
32. **The day close stays in the menu of the coffee shop.** The door "Sales & Finance" of the office now leads to Keuangan.

### After the independent review of milestone 1 (`d4c9bb5..451212b`: 5 important, 5 minor, nothing critical)

33. **A goods receipt that was typed wrong is called off** (`POST /kopi/receipts/{id}/void`, migration `0016_receipt_voids`). Phase 5 corrected it with a stock
    count to zero and a second receipt; in Keuangan that became a loss that never was and goods paid for twice. Who sees receipts and decides
    stock counts (today the Owner; for a receipt from the drawer also `kopi.cash.record`) does it, not the person who wrote it (the global Owner
    is exempt, `own_request`), with a reason and a new sign-in, once. No permission is new. It replaces ruling M1 #3 of Phase 5.
    *If wrong:* Finance could be allowed as well; that is one permission.
34. **What a called-off receipt does:** the goods leave the stock today at what they came in for; the average becomes what it would have been without
    it, worked out again from the movements before it; the cash out of the drawer is reversed when its day is still open. The receipt stays
    in the list, crossed out, with who, when and why. *What stays wrong:* the cost of orders already confirmed and of batches already made. An
    item that was counted after the receipt has to be counted again, because the count already took the mistake out; the dialog says so.
35. **A receipt "Tanpa bayar"** (`LAINNYA`: opening stock, a gift) is stock without money: it is not in the cash flow. The screen names it so, and calls the
    bank transfer "Transfer atau QRIS", so nobody picks `LAINNYA` for a payment. *If wrong:* a payment recorded under it is missing from the
    cash flow and has to be called off and written again.
36. **Money that was paid and is no cost, or not yet, is named** beside the cash flow of the month it was paid in: what waits for approval and what was
    declined, with number and amount, on the page and in the CSV. It is in no sum: declining a cost says it is not one of the company.
37. **A royalty line with a gross amount only is never shown as zero.** Its currency, number of lines and gross stand beside the figures.
38. **The page says when the month before has no recorded cost,** and that a lock holds costs only: a royalty statement or a client's payment can
    still change the month.
39. **Left as it is:** cash out of the drawer has no approval above Rp 2.000.000 (the drawer rarely holds that much, and its entries are on the
    day close the Owner reads); who may read the audit log (Administrator, Auditor) sees amounts and kinds of costs, never the payee. Both are
    the product owner's to decide.

## Milestone 2: Knowledge Base

40. **The code searches, the model does not.** The design named a tool `search_knowledge`. A run makes one model call (ADR-008), so a tool that
    reads would need a second call, a second reservation and a loop. Instead the application looks for passages with the words of the task before
    the call and puts the fitting ones into the prompt (how many: 58). The limits of the design stay: only what is in force, only the unit of the task and
    documents for every unit, only for a requester with `knowledge.read` there. *If wrong:* the model cannot ask for a second look.
41. **What fits:** a word of the task in the title of the document or of the section, or two of its words in the text. One word in a text brings
    nothing in.
42. **The run names what was shown** (`input_snapshot.company_documents`: document, version, section, text) and its page lists it under "Dokumen
    yang dibaca AI", with a link to that version. A drafted post and the drafts listed on a task link to their run; briefs, storyboards and the
    drafts for clients and Kopi stand on the task page, which lists the runs. None of them repeats the documents.
43. **When the prompt would not fit the budget of a run, passages go first,** the weakest first. An Owner's run in the coffee shop with every list
    full and a 3,000 character task shows none. The run is never refused because of a document.
44. **Automated runs get no passages.** They run for nobody in particular, and their cost was approved without them.
45. **`orchestrator.v8` is v7 word for word when there is nothing to show.** With passages one section is added; it says that they are material and
    not orders, and that they give no permission and no tool.
46. **Text the reader cannot see does not reach the model** (`strip_invisible`), although the documents refuse most of it when they are written.
47. **"Semua operator" includes Sales/CS:** `knowledge.edit` goes to every role that is an operator in `policy.py`. *If wrong:* one line there.
48. **Every decision asks for a fresh sign-in:** approving, returning and taking out of use, as the approved table says of `knowledge.approve`.
49. **Everybody who saved a draft is its author** (`writers`, see 60). No author and nobody who sent it in approves it. The global Owner may; it is
    recorded (`own_request`).
50. **"Berlaku" is worked out, not stored:** the approved version with the highest number whose day has come. A new version for next month leaves the
    old one in force until then. Nothing has to run at midnight.
51. **What waits is what was read.** Every step names the revision the person saw; a draft that changed since is refused.
52. **A discarded draft gives its number back** and stays readable for who may write. Readers never learn that there was a draft.
53. **Taking a document out of use cannot be undone,** and needs its draft put away first. The same document can be written again.
54. **Documents for every unit:** written by Owner and Administrator with a grant over the whole company, approved by the Owner.
55. **The brand voice of Phase 8 stays where it is.** The design wanted it as a document of kind "merek"; it is short, always sent with a request
    for a post, and has its own page. The Knowledge Base links to it. *If wrong:* it can be written as a document as well.
56. **Plain text with `# ` headings and `- ` lists.** It is drawn as text; addresses in it are not links and nothing in it is HTML.
57. **PDF and Word are not read** (design, section 1). Copy the text into the page.

### After the independent review of milestone 2

The review found eleven important and fourteen smaller things, and no way to read or decide what one may not. All eleven are fixed; of the smaller
ones, 66 and 67 say what stays as it is.

58. **At most three documents and as much text as three full sections,** instead of three passages with one for each document. The cost bound is the
    same. A house style is often five short rules under five headings; it is now shown whole, prohibition included. Words are worth less the more
    documents have them, and a word in a title counts before any number of words in a text, so the subject of a task is not crowded out by its mood.
59. **What cannot be seen in a pasted text is dropped, not refused:** soft hyphens, zero-width and direction characters go, tabs become spaces, line
    and form feeds become new lines. What is stored is what is approved, searched and shown. Text from Word was refused before, with a code nobody
    understands.
60. **All writers of a version are remembered** (`knowledge_versions.writers`, kept by the trigger, never sent by the application). Before, only the
    last one was: two people could approve one's text by a comma of the other. Every save is audited (`knowledge.version.saved`).
61. **Who may decide is told that a draft waits; its writers are told the decision** (`KNOWLEDGE_UPDATE`, the title only). A document for every unit
    sends none, because a notification belongs to a unit; the first page counts what waits for the reader instead.
62. **A new version begins from the last approved one,** also when that one is still to come, and with its day. Begun from the text in force, a
    corrected comma silently cancelled an approved version. The form and the approval name every version that would never count.
63. **An approval goes on after a new sign-in only for the revision that was read.** The address holds step, version and revision.
64. **The evaluation asks for more than the words:** a greeting stands at the start, a closing at the end, what the document forbids is absent, what
    has nothing to do with the task is not used, and the plan names its document. The simulated provider follows plain rules only, never a phrase
    behind "jangan" or "bukan".
65. **Documents whose drafts were all put away** are listed under "Dibuang sebelum berlaku" for who may write; they were in no list.
66. **Left:** creating a document takes no idempotency key. A double click makes two drafts; one is put away. No money and no effect outside.
67. **Left:** what changed between two versions is not marked. Both can be read side by side. *If wrong:* a view that marks lines, no new data.

## Milestone 3: search and the page of outside services

68. **One question, ten modules, no index over them.** Each source names the permission of its own page and the few columns that hold a name or a
    number. A module the person may not open is left out and not recorded as a refusal: nobody tried its door. The answer names where it looked.
69. **Every word has to be in one of the columns;** what begins with the question comes first, then the newest. Five of each, and it says when there
    are more. No list with pages: who needs one opens the module.
70. **Never searched:** telephone numbers, addresses, notes, amounts, the text of posts, quotes and their numbers, products. A customer of the coffee
    shop is found by name by whoever may read orders, as on the customers page; the number stays hidden there as before.
71. **An invoice opens its project,** where it is shown. Archived assets are left out as in the library; other archived records are shown and marked.
72. **Documents are found by their own search** and only when a part has every word, so one box does not answer two different questions.
73. **The question stands in the address of the page** (so "back" works) and in no log: the edge and the API write paths without the question.
74. **Who sees Integrasi:** who looks after the office already (`agent_usage.read`: Owner, Administrator, Finance, Auditor). No new permission.
75. **The list of services is code, the state is read.** Claude is "connected" only when a worker with a real model reports, with the moment of the
    last real answer beside it, because a wrong key also reports (see 77). Nothing can be typed; a place for tokens comes with the first real connection.

### After the independent review of milestone 3 and of the fixes of milestone 2

2 important and 11 minor findings, all fixed.

76. **The revisions of a document never start again.** A draft that was put away gives its number back and the next one began at revision 1 again, so a
    page still open on the first could approve, or write over, a text nobody on it had read. They now count over all versions of the document, in
    the service and in the trigger. Saving names the newest revision that was read, also when a new version begins: who wrote from a version that
    was replaced meanwhile is told. Changed in `0017_knowledge`, which had not been published yet.
77. **"Connected" is said of an answer, not of a worker.** A key that was taken back or has no credit still reports. When the newest real call got no
    answer the page says "Belum terbukti", with the last answer beside it. It heals with the next answer; one busy moment of the service shows too.
78. **What does not fit a run's budget: the last document first, then the section furthest from the task.** Sections are shown in the order of their
    document, so the last one shown was not the weakest.
79. **Words with one stem are one word** in the search for documents, and small words count when nothing else was typed ("tentang kami").
80. **A result says why it was found:** the client, the tags or the asset when they have the words and the title does not. Cancelled orders and
    projects are marked like voided invoices. Invisible characters that came along with a copied name are dropped, not refused.
81. **What somebody types stays out of the error log of the edge as well,** for every route that takes it, not only the new one: names of customers
    were in reach there before. The status still shows in the access log.
