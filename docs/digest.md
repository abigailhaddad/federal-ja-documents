# The daily "WOAH! J&As" email digest (experimental)

Once a day, a short email with the few most remarkable J&A notices that the
collector picked up since the previous email: at most five, often three to
five, sometimes none. It opens with one plain line ("N new J&A notices
reviewed today: ..."), then the first pick under a "Top item" heading and the
rest under "Also picked". Each pick has a headline, a line with the agency,
vendor, value and authority, the posted date, award number and title, one to
three sentences on why it is notable, and links to the SAM.gov notice and the
documents. The one or two verbatim quotes behind each pick (with their page)
are on the web archive's page for that day, which the email links; the email
itself has no quotes (house rule, 2026-11-29 draft). After the picks (or after
the one-line "nothing WOAH-worthy" note) and the as-of line, a compact list has
every other notice the email covered, one line each: its solicitation number
(SAM.gov's "Notice ID", else the award number) linked to SAM.gov, then agency,
title, and vendor, value and authority only where the extraction found them
with a checked quote, the response deadline for notices of intent that have
one, and the checked one-line summary; by value. A pick is not repeated in the
list, and no heading carries a count. The web archive's list still shows every
notice, picks starred, under "All new notices (N)".

Subject: "WOAH! J&As: " and a short subject for the top pick in the form
"who did what + the striking fact", at most 70 characters in all
(`render.SUBJECT_MAX_CHARS`), written by one Claude Haiku call and checked
like a headline (step 3 and Checks below). When no option fits and passes,
the subject is the top pick's headline cut at a word to 70 characters. Until
2026-11-28 it was
"WOAH! J&As — Nov 28: " and the whole headline (about 100 characters on
average, up to 142).

Code: `src/federal_ja/digest/`. Prompts and models, and every word of the email and site (`text:`):
[`src/federal_ja/digest/prompts.yaml`](../src/federal_ja/digest/prompts.yaml).
Workflow: [`.github/workflows/digest.yml`](../.github/workflows/digest.yml).
Sample digests from a 7-day backtest: [`docs/digest_samples/`](digest_samples/).

```sh
uv run python -m federal_ja.analysis digest --dry-run --out work/digest     # writes digest.md + picks.json
uv run python -m federal_ja.analysis digest --send                          # sends, then saves the state
```

`--dry-run` sends nothing, never calls Buttondown and never writes the state.
It needs `ANTHROPIC_API_KEY`; `--send` also needs `BUTTONDOWN_API_KEY` and
`HF_TOKEN`.

## Which notices

* **New since the last email.** A notice is new when its `first_seen_at`
  (when the collector first saw it, in `data/notices.parquet`) is later than
  the watermark saved with the last sent email. `posted_date` is not used for
  the window: SAM.gov's notice lists can surface a notice days after its
  posting date.
* **J&A-type notices:** every `Justification` notice, and every Special
  Notice the collector picked up by title whose title says it is a sole-source
  intent or justification. Special Notices picked up only because the title
  says "fair opportunity" (in practice competition-schedule bulletins, 18 of
  341 on 2026-10-21) are left out.
* **Not old news:** notices posted more than 14 days before the email
  (`--max-age-days`) are left out, and the email's footer says how many. When
  the collector picks up a yearly archive or a new collection path, hundreds of
  months-old notices get a new `first_seen_at` on one day (on 2026-10-20, 254
  of 362 newly collected notices were posted more than 14 days before that
  day's backtest run).
* Every left-out notice is counted by reason in `picks.json`.

All tables are read at one dataset commit (recorded in `picks.json`) with
DuckDB, only the needed columns and rows.

## What the model sees and does

For each candidate: the SAM.gov metadata; the fields from
`analysis/extractions.parquet` when the notice has a row (vendor, value,
authority, prior extensions where the document states the number, letter contract,
funding, the model-written summary), labelled as hints (since 2026-11-12 not the urgency trigger
or the bridge flag, which failed their sample checks); and an excerpt of its
text with page markers, the attachment whose filename looks like the
justification first. The SAM.gov description is included too (all of it when
the notice has no document text, as many Special Notices do). The digest
works without extraction rows; a notice first seen today usually gets one in
the same day's extraction run, which the digest waits for.

1. **Screen** (only when there are more than 20 candidates): Claude Haiku 5.5
   scores every candidate 0-10 from a ~1,800-character excerpt, in batches of
   40. The top 20 go on.
2. **Rank**: one Claude Sonnet 5.5 call (strict tool schema) with up to
   7,000 characters per candidate picks at most five and writes each one up.
   When a notice has several justification attachments (often an original
   and a revised version), they share a 1.5 times larger budget so each
   version's opening pages are seen; the prompt asks for the latest
   version's figures.
3. **Subject** (2026-11-29; when there is a pick): one Claude Haiku 5.5 call
   sees only the top kept pick's checked headline, why and quotes and its
   agency, title, vendor, value and authority, and returns three subjects,
   longest first (Haiku can't count characters reliably). The code takes the
   first that fits and passes the checks. The prompt says not to make a
   proposal sound done: keep "to", "plans to" or "proposes" when the pick
   does. No passing option falls back to the headline cut at a word. A
   failed call also falls back, but only for the draft: an API failure holds
   the send (a refusal does not; see "Held sends" below). The spend cap fails the run.

The rubric (in `prompts.yaml`): very large dollar values or extensions;
candid admissions of agency dysfunction (staff losses, deferred resignation,
"manpower reductions", a shutdown, missed deadlines); politically salient
urgency (Congress or oversight deadlines, litigation, executive orders);
unusual or aggressive authorities (urgency, letter contracts, national
security exceptions, new legislation such as the One Big Beautiful Bill
Act); notable vendors (large consultancies, AI or surveillance technology,
detention and border operations); weird or candid language; serial bridges
and protest-driven chaos. Routine buys (OEM spare parts, brand-name lab
equipment, software maintenance renewals, leases, small purchases) are
downranked unless something in them is genuinely surprising. The prompt says
to pick fewer, or none, rather than pad.

## Checks (code, not the model, decides what is sent)

`src/federal_ja/digest/verify.py`:

* **Quotes.** Every quote must be in the notice's own text (its document
  pages or its SAM.gov description), at least 5 words, no ellipsis, using the
  analysis package's `locate_quote`: exact, or after normalisation (curly
  quotes and dashes straightened, ligatures expanded, whitespace collapsed,
  line-wrap hyphens), or differing only in case; failing that, with words
  split across a line break rejoined ("reduc-/tion" as "reduction"). A
  failed quote is dropped; a pick with no quote left is dropped. The page in
  the email is where the code found the quote, and a machine-transcribed page
  is labelled.
* **Dollar figures** in the headline and the "why" must match an amount in
  one of the pick's verified quotes or the extraction's quote-checked
  `estimated_value_usd`: the same amount, or that amount rounded or truncated
  at the precision written ("$1.2B" or "$1.23 billion" for $1,229,179,038;
  "$170M" for $170,829,743). Totals, conversions and other arithmetic fail.
  When the model wrote a figure without quoting where it comes from, the code
  looks for a sentence of the document that contains a matching amount (not
  approval-threshold language) and adds it as a quote, marked "source of the
  figure above, quoted by the checks"; if there is none, the figure fails.
* **How amounts are written** (2026-12-01, `digest/money.py`, the rule every
  Federal Data Stories newsletter uses): under $10 million, one decimal with
  no ".0" ("$4.7 million", "$5 million"); $10 million up to $1 billion, whole
  millions ("$136 million" for $135,600,000; "$10 million" for $9,950,000);
  $1 billion and up, billions with one decimal and no ".0" ("$29 billion"
  for $28,950,000,000; "$1 billion" for $999,600,000; "$1.1 billion" for
  $1,050,000,000), half up. Under $1 million amounts are written in full. The value slot uses it,
  and a dollar figure the model wrote that matches a source amount ($1
  million or more) must be written this way (or, under $10 million, in full):
  "$135.6 million", "$135,600,000" and "$28.95 billion" for $28,950,000,000 fail
  (`verify.figure_problem`). So that a pick, sentence, gist or subject is not
  lost for precision alone, `verify.round_figures` first rewrites such a
  figure the way the rule writes the closest matching amount, in the same
  style ("$28.95 billion" becomes "$29 billion", "$489.86M" becomes
  "$490M"); kept picks list these under `rounded` in `picks.json`. A figure
  inside quotation marks, and the quotes themselves, stay as the document
  writes them.
* **Other numbers** in the headline and "why" must appear whole in the
  notice's text or metadata ("24" is not found in "2024"). Since 2026-11-28
  number words and ordinals count too: "one" to "twenty", "first" to
  "twentieth", the tens, "dozen" and hyphenated ones like "Eighty-nine" are
  turned into digits, in the model's text and the notice's, before matching.
* A "why" sentence that fails is removed; a failing headline drops the pick.
* **One-line summaries** (the gist under each notice in the list, written by
  the screen model) are checked since 2026-11-28 (`check_gist`, the same kind
  of check as federal-register's "what it does" sentence): at most 25 words;
  dollar figures and other numbers as above, against every amount in the
  notice; every capitalized word or acronym after the first must appear in the
  notice's text, metadata or attachment file names (a few contracting acronyms,
  such as IDIQ and OEM, pass when their long form appears); none of a list of
  hype and "the document does not say" phrases. A gist that fails is left out
  and its notice's line stays; `picks.json` lists it under `gists_dropped`. On
  the 690 gists of the 34 digests sent before the check (re-checked against
  the notices at dataset commit 74a99ba), 25 would have failed
  (24 for a name not in the notice, such as "IDIQ" for an "Indefinite Quantity
  Contract", one for "the document does not state"). The email's note that
  the summaries are "not quote-checked" was removed then; the web archive
  keeps it, since its older issues show unchecked gists.
  Since 2026-11-30 a gist that says the notice gives no reason for not
  competing ("with no competition reason stated", "gives no competition
  reason", `verify.NO_REASON`) fails when the authority is known: SAM.gov's
  form field `sam_justification_authority` or the extraction's
  `authority_cited`. Both models now see that form field on each card, with
  SAM's own description of the code (`sam_authority:` in `prompts.yaml`, from
  the "Stauth Valid Values" table on GSA's Opportunities API page), and the
  checks count that description as the notice's metadata. On Nov 30 the
  gist for W912CH-27-D-A002 said "no competition reason stated" though the
  form says `far1` (FAR 6.302-1, only one responsible source); of the 693
  gists in the 35 digests sent through Nov 30, 9 said no reason was given,
  5 of them for notices with a form authority.
* **Quotes that stop mid-sentence** (2026-11-30): a verified quote that does
  not end a sentence runs on to the end of its sentence in the document, when
  that is at most 25 more words on the same page with no redaction; otherwise
  a trailing comma, semicolon or colon is dropped and it ends in "…". A
  sentence the checks quote for a dollar figure no longer ends with the next
  paragraph's number ("... adequate competition. 3."). Words that the PDF
  breaks across a line with a hyphen ("mission-/ready") are stored joined
  without the hyphen ("missionready"): poppler's `pdftotext`, in the reading
  mode the collection uses, removes line-end hyphens, so the dataset's text
  and the quotes taken from it say "missionready".
* **Display** (2026-11-30): the posted date reads "Posted Nov 28", not
  "Posted 2026-11-28"; SAM's product/service code in front of a title
  ("6515--", "Q201--") is not shown.
* **Subject** (2026-11-29): the Haiku subject must fit in 70 characters with
  the prefix and pass the same dollar-figure and number checks as a headline
  (number words included), plus the one-line summaries' names check and
  banned phrases. The first option that passes is used; otherwise the
  headline cut at a word. The options, the one chosen and the reasons the
  others were turned down are in `picks.json` (`subject_model`).
* **Summary line:** vendor, value and authority come from the extraction's
  quote-checked fields when there is a row; otherwise the model's, only if
  found in the text (a value only if it is an amount in a verified quote).
  The vendor slot names every firm the extraction found (`vendor` and
  `additional_vendors`), with the count: "A; B; C (3 firms named)", or the
  first three "and N more". Until 2026-11-10 it showed `vendor` alone, so a
  DLA form listing three approved sources read as a sole source to the first
  (`candidates.vendor_label`).
  The value slot always says what the figure is: "$5,000,000
  (modification/increase)", "$146,630 (per year/period)". A figure whose basis
  is "other" is not shown (`candidates.value_label`); until 2026-11-10 the
  notice list showed bare figures.
  When the extraction flags the document's text layer as garbled, vendor,
  value and authority are all left blank (`candidates.text_unreadable`): on
  2026-11-06 six such notices read "value redacted" though each document
  states its value.
  "value redacted" is said only where the transcription has a [REDACTED]
  marker or a file is named as redacted. A bare blank where the figure belongs
  reads "value blank or redacted": in a PDF's text a black box and an empty
  field look the same.
* The prompt tells the model to state only what the document says, with no
  speculation about motives or wrongdoing. Code cannot check that; the
  backtest below was read by hand for it.

Everything dropped is listed with its reason in `picks.json`
(`dropped_by_checks`), next to the model's raw answer.

## Sending and state

* **Buttondown:** `POST https://api.buttondown.com/v1/emails` with
  `Authorization: Token $BUTTONDOWN_API_KEY`, `status: about_to_send` (send
  now), `X-API-Version: 2026-04-01` (under which a missing status means a
  draft, never an accidental send) and `X-Buttondown-Live-Dangerously: true`
  (Buttondown requires it the first time an API key sends immediately). Any
  non-201 answer fails the run with Buttondown's error code; the key is never
  printed. `--buttondown-status draft` saves a draft instead (state
  unchanged).
* **State:** `analysis/digest_state.json` in the dataset: the watermark (the
  latest `first_seen_at` among the notices the last sent email looked at), the
  date it was sent, and the last 90 runs. It is written only after Buttondown
  accepted the email, so a dry run, a failure or a rerun never skips notices,
  and a rerun after a send finds nothing new. Kept in the dataset because the
  workflows already have `HF_TOKEN`, an upload is one atomic commit, nothing
  needs to push to this repository, and `publish --delete-stale` never
  touches `analysis/`. Each email carries its watermark in Buttondown
  metadata; if a send succeeded but saving the state failed, the next run
  finds that email in Buttondown and adopts its watermark instead of sending
  the same notices again.
* **Zero picks:** the email is the one line "Nothing WOAH-worthy today (N new
  notices reviewed)." so it is clear the job ran (`--zero-picks skip` sends
  nothing instead).
* **Empty weekday:** a send run with no new notices in a window that covers
  a weekday that is not a federal holiday (`holidays.yaml`, OPM's list for
  2026 and 2027) sends nothing, leaves the state, so the next run covers the
  same window, and exits 2, so the run fails and the workflow's notify job
  opens (or comments on) an issue (2026-11-28). On 2026-11-24 the email said
  "Nothing WOAH-worthy today (0 new notices reviewed)" for a Nov 21-24 window
  that covered Monday Nov 23; the next day had 64. Days that had notices but
  no picks still get the zero-picks email. Dry runs are not failed. While the
  collection is stalled every hourly fallback tick fails the same way.
* **Quiet days:** with nothing picked and fewer than 5 new notices (most
  weekends and holidays), nothing is sent and the state is left alone, so
  those notices go in the next digest, which goes out once there are 5 or
  more or one is picked (2026-11-01). Never held when the last digest is 3 or
  more Eastern days old, so there is an email at least every 3 days (a stalled
  collection still shows up) and held notices stay far from the 14-day age
  cutoff. `--hold-under 0` turns this off; `--max-gap-days` sets the 3.
* **Held sends** (rule revised 2026-12-05, the same for every Federal Data
  Stories newsletter: hold when our side is broken or a whole source can't be
  read; don't block the email for one item that broke on the government
  side). A send run sends nothing, keeps the state and exits 3
  (`topic_mail.HELD_EXIT`) when:
  * `ANTHROPIC_API_KEY` is missing, or any model call (screen batch, ranking,
    gist shortening, subject) failed with an API error after its retries;
  * a spend cap left notices unread: an upstream extraction the cap left
    unsent (`analysis/extraction_failures.json`, error "capped..."), or scanned
    pages the transcription cap left without text;
  * `analysis/extraction_failures.json` can't be read for any reason but a
    404 (a source is down);
  * more than half of the notices in the digest's window failed one by one
    (the denominator is the window's notices after the age and type
    exclusions; a notice counts once, however many things failed for it).

  It does not hold, and sends, for one notice whose extraction or second call
  failed upstream, one notice whose scanned attachment failed transcription,
  or one model refusal (the call worked and declined; a refused screen batch
  counts one failure per notice in it, a refused gist shortening or subject
  counts one; a refused ranking holds, since it covers the whole email). Those notices go out as plain lines, and
  `model_calls.notes` in `picks.json` lists them. Permanent declines (an
  extraction refusal; a transcription refusal or content-filter block) are
  never counted. A hold known before any model call (missing key, upstream
  cap, too many upstream failures) stops there with no spend and nothing
  drafted; a hold found mid-run leaves a Buttondown draft of what was built,
  never sent. One `topic_mail.LLMCheck` records all of it (`model_calls`,
  `held`, `held_key`, `extraction_failures`, `transcription_errors` in
  `picks.json`). The hold comes before the zero-picks, Thanksgiving and
  quiet-day branches, so a day that looks quiet because calls failed is held,
  not skipped. The run fails and the hourly schedule retries, **twice per
  edition, then stops** (2026-12-05): a repeated hold reuses one Buttondown
  draft (updated in place, matched on its `edition` metadata, the Eastern
  date) whose `held_attempts` metadata counts the holds. At 2, later scheduled
  and workflow_run runs that day (`--held-cap 2`) exit 0 before any model call
  or Buttondown write, logging "held twice for <date>; not retrying until
  tomorrow or a manual run", so there is no new issue comment. A manual
  dispatch (`--held-cap 0`) still counts but never stops, so it can try again; the next Eastern date starts at
  0. A hold known before any model call (missing key, upstream hold) leaves no
  draft, costs nothing, and is not counted. If the draft lookup fails the run
  carries on. The notify job comments on the open issue only when the set of
  failures (`held_key`) changes. A sentence the
  checks turn down is not a failure.
* **One email a day:** once a digest has been sent on an Eastern-time day,
  every later run that day sends nothing, even if it finds new notices; they
  stay after the watermark and go in the next day's digest (2026-10-22).

## Web archive and RSS feed

Every sent email is also published at **https://woah-jas.abigailhaddad.com**
(Cloudflare Pages project `woah-jas`; added 2026-10-21): an index of all
issues (newest first: date, subject, number of picks), one page per issue
with the picks, their quotes and links and the "All new notices" list, an
about page, and an RSS 2.0 feed of the last 30 issues with their full content
(`/feed.xml`). Static HTML and one stylesheet, light and dark; no JavaScript,
cookies, trackers or external fonts. Every email's footer links to it.

* **Archive:** after a successful send (Buttondown accepted the email with
  `about_to_send`), right after the state file, the run saves the email to
  `analysis/digest_archive/YYYY-MM-DD.json` in the dataset (Eastern-time date;
  a second email the same day is `YYYY-MM-DD-2.json`): subject, date,
  `sent_at`, the Buttondown email id and URL, the dataset commit, the Markdown
  body as sent, the picks (headline, why, agency/vendor/value/authority line,
  quotes with their page, document links) and the "All new notices" rows. Dry
  runs, drafts and failed sends write nothing there (every run writes the
  entry it would archive to `archive_entry.json` under `--out`, for
  previews). A file is never overwritten; a rerun that finds the same email id
  for that day writes nothing; the upload is one commit made against the
  commit the name was chosen at, so two writers cannot take the same name.
  If the archive upload fails, the run fails (the state is already saved, so
  nothing is re-sent) and `archive_entry.json` in the run's artifact can be
  uploaded with
  `uv run python -m federal_ja.analysis digest-archive-add archive_entry.json`.
  A digest adopted from Buttondown by the recovery step (see above) is not
  archived automatically.
* **Site:** `uv run python -m federal_ja.analysis digest-site --out site/dist`
  reads every archive entry and writes the site (`--archive-dir DIR` reads a
  local directory instead, e.g. for a preview). Pages are rendered from the
  stored structure, not by parsing the Markdown, and all text (headlines,
  quotes, titles, summaries) is HTML-escaped; only http(s) links are kept.
  The issue pages show what was sent; nothing is regenerated.
* **Deploy:** `.github/workflows/deploy-site.yml` builds `site/dist` (an
  allow-list: the builder wipes it and writes only the site's files), runs
  `tests/test_site_dist.py` on the built tree (no file types other than
  html/css/xml/txt/svg/ico, no source/data/dot files, Cloudflare's 25 MiB per
  file and 20,000 files limits, no dangling links, no scripts or external
  assets), then deploys with `cloudflare/wrangler-action`. `digest.yml` calls
  it after every sent digest; it can also be run by hand (Actions, "Deploy
  digest web archive") to rebuild from the archive. Without the
  `CLOUDFLARE_API_TOKEN` secret it builds and checks the site, skips the
  deploy with a notice, and the email is unaffected.
* **Setup (once):** in the Cloudflare dashboard, My Profile, API Tokens,
  Create Token: the "Edit Cloudflare Workers" template, or a custom token with
  Account, Cloudflare Pages, Edit, limited to this account. Then
  `gh secret set CLOUDFLARE_API_TOKEN -R abigailhaddad/federal-ja-documents`
  and `gh secret set CLOUDFLARE_ACCOUNT_ID -R abigailhaddad/federal-ja-documents`.
* The 2026-10-21 issue, sent before the archive existed (with the earlier
  "Whoa J&As" subject prefix), was archived afterwards from that run's
  `picks.json` (whose body is the one Buttondown holds) and the notices and
  extractions at its dataset commit. Re-rendered, that reconstruction matches
  the sent picks and notice list line for line; the only difference is a note
  sentence about one-line summaries, added to the list after that email.

## When it runs

`.github/workflows/digest.yml`:

* after each "Daily experimental field extraction" run that the daily
  collection triggered (not manual backfill runs), whether it succeeded or
  failed, so the picks can use that day's extraction fields;
* after each successful "Daily J&A collection" run while the extraction job
  is off (`EXTRACT_DAILY_ENABLED` not `true`);
* a fallback schedule at 22:30 UTC, for days when neither fired (it sends
  only if nothing was sent that day, and then says how many new notices there
  were, possibly 0);
* by hand (`workflow_dispatch`, a dry run unless "dry_run" is unticked).

All triggers share the watermark, so a notice is covered once. Automatic runs
send only when the repository variable `DIGEST_ENABLED` is `true`; until then
the workflow-run triggers make a dry run and upload it as the `digest`
artifact, and the schedule does nothing. `workflow_run` and `schedule`
triggers only fire for the workflow file on the default branch.

## Cost

In the 7-day backtest ([`digest_samples/`](digest_samples/README.md)): $0.01-0.14
a day, $0.10 on average, almost all of it the one Sonnet ranking call (about
40,000 input tokens for 20 candidates, 750-1,700 output tokens); the Haiku
screen costs under a cent per 40 candidates, and the Haiku subject call about
$0.0001-0.0003 (about 1,550 input and 100 output tokens). `--max-usd` (default 1.00) caps a
run: before each call the worst case (estimated input plus the full output
allowance) is checked against what is left, and if any call would not fit the
run fails and sends nothing (2026-12-01; nothing is cut to make it fit). The
largest real run Oct 25-Dec 1 2026 cost $0.17. Before a real send the workflow
also checks the latest collection and extraction runs
(`federal_ja.digest.upstream`): if either failed, for example by hitting its
own spend cap, nothing is sent and the run fails.

## Turning it on

1. In Buttondown, create an API key (Settings, API) and store it:
   `gh secret set BUTTONDOWN_API_KEY -R abigailhaddad/federal-ja-documents`.
   The workflow also uses the existing `ANTHROPIC_API_KEY` and `HF_TOKEN`
   secrets (the token must be able to write to the dataset, for the state file).
2. Check a real send by hand first: Actions, "Daily J&A digest email", Run
   workflow, untick "dry_run". This sends one email and saves the state.
3. `gh variable set DIGEST_ENABLED -R abigailhaddad/federal-ja-documents --body true`.

To stop: set `DIGEST_ENABLED` to anything else. To start over from scratch,
delete `analysis/digest_state.json` from the dataset; the next run then
covers the notices first seen in the last 36 hours.

## Backtest

See [`digest_samples/README.md`](digest_samples/README.md).

### Delivery time (2026-10-21)

The run finishes around 3am ET (after the daily collection), but the email is created as a Buttondown **scheduled** email for **7:00 AM ET** (`--send-at`, default `07:00`). A run that finishes after 7am (the 22:30 UTC fallback) sends at once. The daily collection is started at 06:15 UTC by a Cloudflare Worker cron (`cron-trigger/`), because GitHub's own schedule fired 5–7 hours late every day of the week of 2026-10-19; the GitHub schedule stays as a backup. Collecting later would not catch more notices: SAM.gov refreshes its active-notices file once a night (~03:30 UTC), and about 1% of J&As are posted between midnight and 6am ET.
