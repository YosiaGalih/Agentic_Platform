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
