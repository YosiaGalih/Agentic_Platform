# Phase 8 — build rulings

Decisions taken while building, where `DESIGN.md` and the numbered decisions of `IMPLEMENTATION_PLAN.md` left something open.
Each says what was decided, why, and what it costs if it is wrong.

## Milestone 1

### Asking for approval of a post

1. **What must be there.** Platform, account, planned time, text, at least one file, and the promise about people. Everything missing
   is named at once (400 `VALIDATION_FAILED`, code `EMPTY` per field, `MUST_BE_CONFIRMED` for the promise), so nobody fixes one thing
   to learn of the next. *If wrong:* a field becomes optional; no data changes.
2. **Order of the checks:** idempotency key, lock on the post, replay, a live publication, discarded, idea, version, completeness, lock
   on the assets, prices, blocks, changed file, write. Two people who ask at once get one publication and one 409
   (`POST_ALREADY_REQUESTED`). *If wrong:* another refusal is shown first, never a second publication.
3. **Asking does not raise the version of the post:** nothing of the post changed. Its state is read from the publication.
4. **A direct stock request and a post for the same account do not block each other.** They are different texts. The approver is
   told when any of the files is online on that account, was, or is on its way there (corrected after the review: at first only the first
   file and only what had been online counted). *If wrong:* the same clip can wait twice, visible to the approver.

### Posts

5. **An idea may hold any field**, not only a title and a sentence; a draft never goes back to being an idea (409 `POST_IS_A_DRAFT`).
6. **Frozen means frozen, but for the hour.** While a request waits or is approved, a change of only `planned_at` is accepted and it
   may not be emptied. Everything else is 409 `POST_IS_FROZEN`, and the database refuses it too.
7. **Files are named by asset; the post always takes its current clean version.** A newer file in the library is shown as "outdated";
   choosing it again takes the new one. Choosing the same photos again also starts the copies that failed once more, without a new
   version of the post.
8. **A copy to another platform** leaves behind files that may not be used any more instead of refusing, and a planned time that went by.
9. **A draft with a wrong or unknown price tag can be saved.** The page says what is wrong (`text_problem`), asking for approval is
   refused. *If wrong:* the save would be refused; people lose text over a typing mistake.
10. **Limits:** planned time from 2020 to two years ahead; the calendar at most 42 days and 500 posts (`truncated` says so); creating a
    draft needs no idempotency key, because a double draft has no effect outside and is put away with one button.

### Who sees what

11. **`marketing.*` in the Stock unit opens nothing, and `stock.*` in Kopi neither.** Every unit has one pair of permissions. A person
    without access gets an empty list or 404, as for something that does not exist; a unit named in a filter that they may not read is
    `SCOPE_DENIED`; nowhere at all is an audited 403.
12. **Watching the file of a publication** needs the unit's edit permission, the approver's permission, or the permission for the full
    resolution of that kind of file (an upload: `assets.download_original`; a render: `creative.read`). Saving it needs the edit permission,
    an approval, and that no file of the publication is blocked. Every address handed out is one unit of the hourly quota and audited
    (`publication.file_url_issued`), therefore the page asks for a photo only when somebody looks at it.
13. **`needs_takedown` ignores an archived asset and a changed price.** What was right when it went online stays online.
14. **The Marketing Operator still cannot upload** (design section 7 does not give it). Photos come from Owner, Administrator or a Creative
    Operator of the unit. This makes the coffee shop's daily work depend on a second person; raised with the product owner.

### Photos

15. **The copy drops the colour profile** and is drawn as sRGB values as they are. A wide-colour phone photo looks slightly paler.
    *If wrong:* a conversion step in the sandbox; copies are made again by choosing the photos again.

### Screens

16. **"Publikasi" moved from the Stock menu to Marketing** and lists every unit the person reads; one unit can be chosen.
17. **All times are WIB**, whatever the browser says.
18. **Choosing a video replaces the photos and the other way round**, so the two are never mixed.
19. **The home page.** Its quick actions were dead buttons with "Phase 2" to "Phase 5" on them, and every department zone said "not
    active", since Phase 1: modules that were finished looked unfinished. Both are links now, shown by the same rules as the menu; a
    module somebody may not open says so.

### After the independent review of milestone 1

20. **A post that was sent shows what was sent.** Its text and prices come from the publication while one is waiting, approved, online or
    taken down; today's prices are filled in only for a draft. Before, the page of an online post could show a price nobody approved.
21. **"Jangan diunggah" and "Perlu diturunkan" stand wherever a post or a file is listed:** the calendar, the lists, the publications and
    the page of the asset, which now also says for a photo and for a file of the coffee shop where it is online. Nobody is notified: a
    notice when a right is taken back is left to the Owner page.
22. **A form saves against the version it was opened with.** When somebody else saved meanwhile it is refused, what was typed stays, and
    "Muat yang terbaru" brings in the other fields.
23. **What looks like a price tag but is none** (`{harga:X}`, full-width braces) cannot be sent, as with a wrong tag.

Left as it is, with the reason:

- A video goes out byte for byte, so a clip from a phone still carries the place it was taken. Photos do not. *The product owner decides*
  whether videos are written again without it.
- Seven posts of ten photos in one hour use up the hourly quota of file addresses (60). The quota is what bounds copying the library.
- The catalogue of Creative Studio locks assets in the order they were added, publishing by their id. Two people at the same moment can
  make one of them get a 409 and press again.
- The API role could add a file row to a waiting publication with SQL of its own. No route does; approval then compares the hash and refuses.

## Milestone 2 — campaigns, costs, results

24. **Who sees a campaign:** `marketing.read` or `marketing.costs.read` in the unit. Finance records costs and holds no
    `marketing.read`, so otherwise it could not reach them. — Each part of the page keeps its own permission: planned cost and
    spent need `marketing.costs.read`, posts and numbers `marketing.read`, sales `kopi.reports.read`; a part the reader may not
    know is null, never zero. The Marketing Operator therefore sees no sales beside a campaign. — If wrong: one permission more
    for that role, which is the product owner's decision.
25. **Sales beside a campaign** are the figures of the Kopi report (`period_summary`) from the first day up to today's business
    date, never a second query. — If wrong: nothing; the two pages cannot disagree.
26. **A campaign is put away, never deleted.** While it is away it does not change, but a cost that was forgotten may still be
    recorded or taken back. — If wrong: a stricter check.
27. **A cost that is taken back** is a second row with the amount below zero, on the same day as the first, with the reason as its
    note; once per cost. — So the sum of any period is right without looking for pairs. — If wrong: a report by the day of the
    correction needs `recorded_at`, which is there.
28. **A cost may lie outside the period of its campaign** (a banner paid before it starts); only not after today. — If wrong: a
    warning on the page.
29. **How a post did:** only for a post that went online, from that day on; readings are added, never changed, and the newest one
    counts as a whole. A number nobody typed stays unknown even when an older reading had it. — If wrong: show the older one with
    its day.
30. **Which campaign a post belongs to is a label**, not content: it may change at any time, also after the post was sent or is
    online. The database allows the same column and no other. — If wrong: nothing that was approved changes.
31. **The scheduler reads** when posts are due (`id`, unit, title, status, planned time) for the Owner's two new rules, not their
    text, account or address. — If wrong: revoke in the next migration.
32. **Two new rules on the Owner's page, only for the coffee shop.** `MARKETING_POST_MISSED` is one line for the unit however many
    posts are late, and comes back only for a later post; `MARKETING_WEEK_EMPTY` looks at today and the days after it, seven in all, and is
    silent for a unit that never planned a post. — A calendar nobody uses is not an advice worth giving every morning. — If wrong: the
    condition is one line in `facts/marketing.py`.
33. **The three figures on the office page are the calendar's own lists** (missed, waiting, online this week) of the unit the card is
    about: the same SQL conditions, and the link carries both, so the number and the page behind it cannot disagree. "Minggu ini" is
    since Monday 00:00 WIB and counts what is still online. (Corrected after the review: the links carried no unit, and "this week"
    opened every online post.)
34. **Finance reaches campaigns under a menu whose main page is closed to it.** The calendar needs `marketing.read`, which Finance does
    not hold. — If wrong: one line in `nav.ts`.
35. **The campaign form saves against the version it was opened with**, like the form of a post (22), also when the page has read a newer
    one because a cost was recorded meanwhile.
36. **Numbers are typed as a platform shows them** ("1.200"); anything else, such as "1,2 rb", is refused at the field instead of guessed.

### After the independent review of milestone 2

No finding about money, isolation or permissions. Two were important, ten small; all twelve are fixed, each with a test that failed first.

37. **A sum says of how many posts it is.** One post with only its views and one with only its likes both "have numbers", and their
    sums are of one post each. The API gives a count per number (`posts_counted`), the page writes "dari N kiriman" under it.
38. **A list of the week.** `ONLINE_THIS_WEEK` is a list of the calendar now, so the card and the page share one condition (33).
39. **A copy of a post joins no campaign that was put away**, as a new post cannot (26); it is made without one instead of refused.
40. **A promo past its last day is over** without somebody ending it. It can still be chosen, marked "sudah berakhir": a campaign may be
    written down afterwards.
41. **What takes a cost back carries the day of the cost, in the database too.** The service always wrote it so; Phase 9 adds these up by
    month. `0013` was changed in place: it had not left this machine.
42. **The form of a campaign reloads like that of a post** (22): what was typed stays, the rest becomes what somebody else saved.
43. **What an action answered is shown until the page was read again.** A reading does not raise the version of its post, so comparing
    versions alone showed "belum dicatat" under "tercatat".
44. **Amounts of campaign costs stand in the audit log**, as those of Kopi payments do (Phase 5). Who may read the log there sees them
    without `marketing.costs.read`. — If wrong: drop `amount` from the two events in `costs.py`.

## Milestone 3 — brand voice and AI

### What the agent writes

45. **Drafts land on the calendar itself**, as a `DRAFT` or an `IDEA`, not in a table of their own: a person goes on with them where every
    other post is. The picture is a sentence in the note ("Saran gambar: …"), because the AI picks no file. No planned time, account or
    file, so nothing can be asked for until a person has added them.
46. **They stand under the name of the person who asked**, with the run beside it. A copy a person makes is that person's: it names no run.
47. **The database holds the same.** The agent role may insert only columns of a draft, only for the coffee shop, only for a run of the
    person named as its author, and it reads no post. The API role cannot say that a run wrote a post. *If wrong:* one policy in `0014`.
48. **What is refused:** a figure, a number in words or a percentage in any field; a price tag anywhere but in the text; the code of a product
    that is not sold or was not shown; a campaign that was not shown; invisible characters. A product's own name keeps its figure ("Kopi
    Botol 1L"). *If wrong:* a good draft is refused and somebody asks again; the money for that call is spent.
49. **What was put away between planning and writing is left out**, and the text stays. A price of a product that is gone shows as a problem
    on the page of the post, as for a text a person wrote.
50. **Claims are named, never refused, whoever wrote them**: health, superlatives, certificates, something given away. They are found when
    the post is read, so an older post shows them too, and the approver sees them.
51. **Used or not used** is recorded by what people do anyway: a drafted post sent for approval was used, one put away was not. Of a set of ideas
    one taken up is enough; only when all are put away was the set of no use.

### What the agent sees

52. **Promos have no name and products no description in this application**, so the model sees product names and the channels with a promo
    today. DESIGN section 6 promised descriptions and promo names; both would be new fields of the catalog. *If wrong:* the drafts say less
    about taste; a person adds it to the request or to the brand voice.
53. **Campaigns that run or start within 14 days**, by a short name (K1, K2, K3) instead of their id.
54. **The lists are short: 30 products, 5 channels, 3 campaigns, names of 60 and goals of 200 characters.** An Owner's run in the coffee shop
    carries the Kopi catalog as well, and the most a run can cost must stay under US$1 (ADR-011). A product already in that catalog is sent
    as its code only. With every list full there is room for a request of 3,000 characters; longer ones are refused before they cost
    anything. *If wrong:* the Owner raises `AGENT_RUN_BUDGET_USD`.
55. **Automated runs are not offered the two tools.** The only automation that plans is for Stock ideas, and a new one needs its own approval
    (ADR-024).

### Removing the simulated publishing

56. **`publish_social_post` and `social_posts.publish` are gone** (DESIGN sections 6 and 7). A run that is asked to publish is refused
    (`tool_not_allowed`). An approval that still waits from before cannot be decided any more and expires; one that was approved and
    not yet carried out fails closed.
57. **No tool of HIGH risk is left.** The approval path for them stays, because the next one will need it, and is tested with a tool that exists
    only in the tests.
58. **Every pass of an evaluation from before is void**, because the prompt, the tools and the graders changed. No evaluation with a real
    model has ever run, so nothing is lost.

### Screens

59. **"Minta AI" makes an ordinary task and runs it at once**, so the request, its cost and its result are where every other run is. The button is
    there only for who may plan posts, make tasks and start the agent in the coffee shop. A refused run is tried again on the same task.
60. **On the page of a campaign only while the AI is shown that campaign** (53); otherwise the draft could not be tied to it.
61. **The brand voice is one text with its history on one page.** Saving the same text again makes no new version. Somebody else's newer text is
    shown beside what was typed, never merged: two voices do not add up.
62. **An idea shows its sentence in every list** (`idea` in a row of the calendar), because that is what it is chosen by; the note of any
    other post stays on its page.

### After the independent review of the third milestone

The review found nothing critical and four important things; all four are fixed, with tests that failed first: "Minta AI" offered for the Stock unit,
a blank picture suggestion that lost the record of a paid call, figures that passed the filter (joined words, hashtags, English, what people
say for money), and "kosong" refused.

63. **A figure of speech with a number is refused too** ("seribu cerita", "setengah hari"). Code cannot tell it from an offer, so the prompt names
    these words and the person asks again. *If wrong:* a few more refused drafts; a person may type any of them.
64. **The filter finds figures as people write them, not as someone hides them.** Look-alike letters, Roman numerals written as letters, emoji
    digits and "satu meja" are not hunted. The writer is a model that was told the rule, and a person reads every draft before it is asked for.
65. **A rule that breaks refuses its step** (`rule_failed`) and the run keeps its record and its cost. Before, a mistake in a rule would have
    rolled back the row that says a model was paid.
66. **The campaign named in the request is always among the three shown**; the others follow by date. The name is compared as text, so a campaign
    called "Sore" is also found in "sore hari". *If wrong:* one of the other two is not offered.
67. **A price stands alone**: "Rp" before it, or a letter or digit right after it, is refused as `PLACEHOLDER_INVALID`, for people and for the AI,
    because filled in it would read "Rp Rp 18.000" or "Rp 18.000rb".
68. **Sending the same brand voice again is success, whichever version the page had read.** Nothing would change, and it may be the same person
    whose answer was lost.
69. **A task may be made twice when the answer of the network is lost.** `POST /tasks` has no idempotency key, as in every other screen that makes
    tasks. The run is never started twice for one task and one intent. *If wrong:* a second task to close.
70. **Who may read runs reads the text of a draft there**, also without `marketing.read`, as with every other agent draft (T-MAI-10). The link to the
    calendar is hidden from them.
71. **An idea that was used and put away later counts as "not used".** The last thing a person said counts, as for every rating.
72. **The list of claims stays short**: gifts and vouchers were added, "best seller", "#1" and "melancarkan pencernaan" were not. The list helps the
    person who approves; it does not replace reading. *If wrong:* one line in `publishing/claims.py` with its test.
73. **The code of one product beside the name of another is not noticed.** The picture of the finished text, with prices filled in, is what is
    approved.
