"""Render the Hugging Face dataset card (README.md) from the current tables."""

from __future__ import annotations

from . import config
from .report import summarize
from .sources import JA_TITLE_PATTERN
from .store import Store

CARD_TEMPLATE = """---
license: cc0-1.0
pretty_name: Federal Justification & Approval (J&A) Documents
language:
- en
tags:
- government
- procurement
- federal-contracting
- sam-gov
configs:
- config_name: notices
  data_files: data/notices.parquet
  default: true
- config_name: attachments
  data_files: data/attachments.parquet
- config_name: pages
  data_files: data/pages.parquet
- config_name: experimental_extractions
  data_files: analysis/extractions.parquet
- config_name: experimental_theme_tags
  data_files: analysis/theme_tags.parquet
- config_name: experimental_theme_status
  data_files: analysis/theme_status.parquet
---

# Federal Justification & Approval (J&A) Documents

Justification & Approval documents (and similar justifications for other than
full and open competition) that federal agencies posted to
[SAM.gov](https://sam.gov) Contract Opportunities, with the original files,
extracted text, and notice metadata. Most notices were posted as
"Justification" notices; some are Special Notices whose title suggests a
justification (`collection_reason`, see [Sources](#sources)).

Code and issue tracker: {project_url}

## As of

* Tables last built: **{built_at}** (UTC)
* Notices posted from **{start_date}** through **{posted_max}** (PostedDate)
* Source files used, with the `Last-Modified` time SAM reported:
{source_lines}

## Contents

| Path | What |
|---|---|
| `data/notices.parquet` | one row per notice ({n_notices:,} rows), with `collection_reason` saying why it is here: agency, sub-tier, office, dates, award number, SAM's award block with the order number (`sam_award_*` columns, below), and the matching USAspending award (`usaspending_*` columns, below) |
| `data/attachments.parquet` | one row per attachment listed on a notice ({n_attachments:,} rows), including whole-document text |
| `data/pages.parquet` | one row per PDF page or image attachment ({n_pages:,} rows): `page_number`, `text_layer_chars`, `needs_transcription`, `text`, `text_source` (`native`, `transcription`, `xfa_form`, `none`), `text_engine` (the program that read the text layer), transcription model; join to attachments on `notice_id` + `resource_id` (`sha256` identifies the exact file) |
| `data/exclusions.parquet` | rows the collection rules picked from the source CSVs that are not in `notices`, and why ({n_exclusions:,} rows; `collection_reason` as in `notices`) |
| `data/collection_state.json` | source-file ETags and run history |
| `files/<notice_id>/<resource_id>_<filename>` | the original files as downloaded from SAM.gov ({n_files:,} files, {gb:.2f} GB) |
| `analysis/` | **experimental, AI-generated** tables (field extraction, refreshed daily; theme tags, a one-off snapshot); see [Experimental: AI-generated tables](#experimental-ai-generated-tables) |

`attachments` and `pages` repeat the main fields of their notice right after
`notice_id`, so every table shows which J&A a row belongs to: `agency`,
`sub_tier`, `office`, `notice_title` (notices `title`), `posted_date`,
`notice_type` (notices `type`), `award_number`, `sam_link`. They are copies
made when the tables are published; `notices` is the source.

### Coverage at build time

* Notices by `collection_reason`: {by_reason}
* Notices by type: {by_type}
* Attachment-list status: {by_res}
* Attachments by download status: {by_dl}
* Downloaded files by kind: {by_kind}
* Text source of downloaded files: {by_text}
* PDFs with at least one image-only page: {n_scanned:,} of {n_pdfs:,} ({n_pages_scanned:,} such pages)

{sam_award_section}

{usaspending_section}

{experimental_section}

## Sources

1. **Which J&As exist, and their metadata.** SAM.gov publishes bulk CSV
   extracts of Contract Opportunities:
   * the daily file of currently active notices,
     `ContractOpportunitiesFullCSV.csv`, and
   * yearly archives of inactive notices,
     `FY<YYYY>_archived_opportunities.csv`, refreshed weekly.

   A row is collected for one of two reasons, recorded in `collection_reason`:

   * `justification_type`: its `Type` starts with "Justification". Two
     spellings occur: `Justification` and `Justification and Approval (J&A)`.
   * `special_notice_title_match`: its `Type` is exactly `Special Notice` and
     its `Title` (the title only, not the description) matches this regular
     expression, ignoring case, anywhere in the title:

     ```
     {title_pattern}
     ```

     Agencies sometimes post a J&A as a Special Notice, for example a
     "Notice of Intent to Sole Source" with the justification attached. These
     rows are **candidates**: the title only says the notice may carry a
     justification. Many are notices of intent with no J&A attached, and a
     few are unrelated (e.g. "Fair Opportunity" industry updates).
     `analysis/extractions.parquet` keeps a Special Notice only when one of
     its attachments is titled as a justification (a text rule, no model
     call). On 2026-10-26 that kept 2,317 of the 5,423 Special Notices with a
     downloaded document. Rows left out of that table (these, and
     notices whose document the model says is not a J&A) are in
     `analysis/extractions_excluded.parquet`, with the reason.

   `type` is kept as SAM gives it. When a notice appears in more than one
   file, the row with the latest `PostedDate` is kept (ties go to the active
   file, then the newest archive), whichever rule picked it;
   `collection_reason` follows the kept row. `source_file` is the file the
   kept row came from and `source_files` lists every file the notice was
   seen in.
2. **Attachment lists** come from the sam.gov endpoint the SAM.gov website
   uses to list a notice's files,
   `https://sam.gov/api/prod/opps/v3/opportunities/<notice_id>/resources`.
3. **Files** are downloaded from
   `https://sam.gov/api/prod/opps/v3/opportunities/resources/files/<resource_id>/download`,
   which redirects to SAM's file storage. `sha256` and `downloaded_size` are
   computed on the bytes received.

## Documents hosted outside SAM.gov

Some notices attach a LINK instead of a file. Two kinds of link lead
straight to the J&A document and are fetched:

* `www.neco.navy.mil/synopsis_file/...` PDFs (Navy and DLA offices). That
  server does not send its intermediate TLS certificate, so the collector
  adds that one DigiCert intermediate (pinned by SHA-256) to the standard
  certificate bundle; certificate verification stays on.
* `piee.eb.mil` J&A notice pages (`noticeType=JustificationAndApproval`),
  whose attachments are public and downloaded the way the page's own
  "view attachment" button does.

These rows have `resource_type = link`, the original URL in `link_url`, and
the host in `source_host` (`sam.gov` for SAM files). One PIEE page can hold
several documents; extra ones get rows with `resource_id`
`<link resource_id>-<n>` and `parent_resource_id`. Other links (agency home
pages, PIEE vendor guides on acq.osd.mil, training sites) are not fetched.

{link_lines}

## Scope and what is not here

* Only notices with `PostedDate` on or after {start_date}.
* Every attachment SAM lists has a row in `attachments`, but not every one
  has a file. Attachments without a file, by `download_status`:
{not_downloaded_lines}
* {n_res_error:,} notices return HTTP 404 from SAM's attachment-list endpoint
  (and from its notice endpoint), so their attachments are unknown; they are
  listed in `notices` with `resources_status` starting with `error`.
  {n_no_att:,} notices list no attachments at all.
* Each SAM notice is one row. A J&A that was re-posted or amended under a new
  notice ID appears as separate rows; they are not merged.
  {n_multi_groups:,} agency + solicitation-number pairs have more than one
  notice ({n_multi_notices:,} notices).
* A J&A that was posted and removed between two daily snapshots, and never
  reached an archive file, is not in the source CSVs and cannot be here.
* SAM's `Type` is set by the posting office. J&As posted as a Special Notice
  are included only when the title matches the pattern above; J&As posted
  under any other type (for example as an Award Notice or Presolicitation),
  or as a Special Notice with a title that does not match, are not included.
* The CSV metadata is SAM's as of the build date; notices edited later are
  re-checked when their CSV row changes.

## How the text was produced

`attachments.text_source` says where each text came from:

| text_source | method |
|---|---|
| `pdf_text` | the PDF's own text layer, read by `pdftotext` (poppler) from 2026-11-06 and by `pypdf` before that; `pages.text_engine` says which |
| `pdf_xfa` | an XFA PDF form whose page is only a "Please wait..." placeholder: the text is the form's own XML, its wording with the filled-in values (one page, `pages.text_source` `xfa_form`; never transcribed) |
| `docx` | `python-docx` (paragraphs, then table rows) |
| `xlsx` | `openpyxl`, every sheet, tab-separated |
| `text` | plain-text attachment |
| `transcription` | machine transcription of page images; every page of the PDF was image-only (see below) |
| `pdf_text+transcription` | text-layer pages keep their native text; image-only pages are machine-transcribed |
| `none` | no text: unsupported format, unreadable file, or not yet transcribed |

PDF text has `--- page N ---` markers. The scanned/typed decision is made per
page: a page whose text layer has fewer than 300 characters (whitespace
stripped; `text_layer_chars` in `pages`), or whose text layer is
font-encoding garbage (mostly glyph codes such as `/0 /i255 /3` or control
characters), is listed in `textless_pages`, and only those pages are
transcribed (`transcribed_pages`). For a transcribed
page, `pages.text` is the transcription and `pages.text_layer_text` keeps the
thin native layer. PNG/JPEG attachments are treated as one image-only page.
Many J&As are typed documents in which one or more pages (often the redacted
or signed ones) were flattened to images, so these pages would otherwise have
no text. A PDF whose text layer came from OCR before it was posted counts as
typed, and its OCR text is kept as is, errors included.

`pages.text_engine` is `pdftotext` or `pypdf`: the program that read the page's
text layer (an XFA form's text is always read with `pypdf`). It is empty on
rows published before 2026-11-06, which were all read with `pypdf`. `pypdf` splits
some words and drops some apostrophes ("service s", "Th e", "on s" for "on's"),
which `pdftotext` mostly does not. Older rows keep that text until they are
re-read, so the two kinds sit side by side; filter on `text_engine` to separate
them. Page numbers and the typed-or-scanned decision are the same under both.

### Machine transcriptions: read with care

Only image-only pages are transcribed; pages with a text layer keep their
native text. Transcriptions were made by Anthropic's Claude
(`transcription_model`: `{model}`; prompt version in
`transcription_prompt_version`). The model is told to transcribe verbatim,
mark redacted content `[REDACTED]`, mark unreadable text `[illegible]`, and
never guess redacted content. Pages transcribed: {n_tx_pages:,}.

**Transcriptions are machine-made and may contain errors.** A hand check of
52 pages against the page images (a 25-file pilot plus a spot check of the
full run) found no invented text inside redactions and no black redaction
box left unmarked, but did find these error types:

* adjacent redaction boxes merged into one `[REDACTED]` marker, or
  occasionally an extra marker, so marker counts are approximate;
* a thick blank fill-in line marked as `[REDACTED]`;
* `[signature]` inserted where only a redaction box or an empty cell was;
* digital-signature text collapsed to `[signature]`;
* omitted letterheads, page footers and handwritten notes;
* words cut off at the edge of a cropped image completed by the model;
* white-out redactions (values covered by white boxes) marked `[illegible]`
  instead of `[REDACTED]`;
* occasional silent correction of a misspelling in the source.

Pages are sent one per request. An earlier run that sent up to ten pages per
request sometimes skipped a page and shifted the following pages' text by
one; all such pages were re-transcribed one per request before publication.
Transcription failed for {n_tx_failed_pages:,} image-only pages in
{n_tx_failed_docs:,} files (the model declined or its output was blocked);
those pages have `text_source = none` or their thin native text.

Check the original file in `files/` before relying on any transcribed detail.
Token counts and cost are recorded per document.

## Caveats

* The SAM.gov endpoints used for attachments are public but undocumented and
  may change.
* `size` is SAM's declared size; `downloaded_size` is what was received.
* SAM's CSVs are latin-1 encoded; some characters in titles and descriptions
  may be mis-encoded at the source.
* These are U.S. government records obtained from a public website. Some
  attachments may contain contractor-supplied material.

{dictionary_mark}

## License

The dataset is released under [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/):
use it for any purpose, including commercially, without asking.

* The J&A documents and the USAspending figures are U.S. government records,
  which are generally not protected by copyright in the United States
  (17 U.S.C. 105). Material a contractor supplied to the government may be an
  exception; CC0 covers only rights this project holds.
* The transcriptions, metadata tables and match columns are dedicated to the
  public domain under CC0.
* The code that builds the dataset is Apache-2.0: {project_url}
"""


# Static text. analysis/extractions.parquet is refreshed by
# .github/workflows/extract-daily.yml; the theme tables are a one-off
# snapshot, uploaded by hand. Every figure here is copied from
# docs/field_extraction.md and docs/analysis_validation.md; change them only
# together with those documents, a prompt-version bump or a theme re-upload.
# Inserted with str.format as a value, so braces here are literal.
EXPERIMENTAL_SECTION = """## Experimental: AI-generated tables

The tables under `analysis/` were filled in by a language model (Claude Haiku
5.5, `claude-haiku-5-5`). They are not 100% right: check anything you rely on
against the document.

**Extracted from each J&A** (`analysis/extractions.parquet`, one row per notice with a document):

| Field | What it is |
|---|---|
| `is_ja`, `doc_kind` | whether the document is actually a J&A, and what kind |
| `authority_cited`, `authority_plain` | the legal authority cited for not competing, and a plain-language category |
| `summary_model_written` | why the agency is not competing it (the model's words) |
| `estimated_value_usd`, `value_basis`, `value_redacted` | the value stated in the J&A, what it covers, and whether it is redacted |
| `vendor`, `additional_vendors`, `covers_multiple_actions` | the proposed contractor(s), and whether the J&A covers more than one action |
| `period_of_performance`, `signature_date` | how long the work runs; the latest signature date |
| `market_research_summary_model_written`, `other_firms_named` | the market research described, and other firms named |
| `redaction_detected`, `redaction_evidence` | whether redactions were detected, and what showed it ("not detected" is not "no") |
| `redaction_significant` | `yes` / `no` / `unclear`: the model's judgement whether the redactions remove substance (value, prices, rationale, vendor, market-research results) rather than only names and contact details |
| `people_named`, `people_signature_block`, `people_redacted_blocks`, `people_json` | every person the document names (signers, approvers, reviewers, points of contact, vendor staff, anyone else); the subset in signature, approval and review blocks; the number of those blocks whose name is redacted; and the full list, each with name, title, organization, role, a one-sentence description (model-written), a redacted flag and the quote |
| `covered_piids`, `incumbent_piid` | contract, order or modification numbers this action awards, modifies, extends or is placed under; the current or predecessor contract (random samples of 30: `incumbent_piid` 30 right; `covered_piids` 28 right, 2 unclear where the document gives two different numbers, none wrong; lists can miss numbers that appear only in file names) |
| `prior_extension_count` (`_quote`) | how many earlier bridges or extensions the document states, only when its quote states the number ("the fifth bridge" gives 4, "two separate extensions" gives 2); 72 of the 189 counts the model read. Two random samples: 41 of 45 right, 4 unclear (the document's own count may leave out a 52.217-8 extension), none wrong |
| `is_letter_contract` | whether it is a letter contract or undefinitized action (`yes` checked: 28 of 30 right in a random sample) |
| `funding_sources` | the named appropriation(s) or fund(s), as written (random sample of 30: 27 right, 3 unclear because the name is generic, such as "IT Funds"; none wrong) |

Each single-value field has a `*_quote` column with the verbatim text it came
from (`value_quote_pages` and `signature_quote_pages` give the page). The list
fields (`people`, `funding_sources`) keep a quote per item in `people_json` or `record_json`
(the full stored record). Every row also says its `extract_version` (the
prompt), `checks_version`, `model` and `dataset_revision`, and lists in
`values_dropped_by_checks` anything the checks removed. Notices with no
usable text have `status` `skipped` and a `skip_reason`.

**From a second model call** (added 2026-11-11; [docs/extras.md](@@PROJECT_URL@@/blob/main/docs/extras.md)).
A separate call reads each J&A again for facts the main extraction doesn't ask for. Only the fields
below are published: for each, a random sample of notices (usually 20 or 30) was read against the
document, and the counts below are the results. A sample is not a guarantee: 30 right out of 30 is still
consistent with an error rate of up to about 10% across the whole table. The samples were judged by
Claude subagents (an AI model) reading the document text against written criteria, not by a person; each
item, its document text and its verdict are in [docs/checks](@@PROJECT_URL@@/tree/main/docs/checks). The rest of what the call asks
for (unit prices, a proprietary-to-the-contractor reason, and others) did worse in its samples and is not
published. Each value is as the document states it, with its quote; a blank means it was not found,
not that the document doesn't say it.

| Field | What it is |
|---|---|
| `contractor_named` (`_quote`, `_quote_pages`) | a current or previous contractor for this work that the document names (not always the most recent one; 29 of 30 right, 1 unclear) |
| `new_source_approval_quote` (`_pages`) | the document's statement of how a firm not yet approved can become a source (a source approval request, an alternate offer, qualification); 30 of 30 |
| `ceiling_prior_usd`, `ceiling_increase_usd`, `ceiling_new_usd` (each with `_quote`) | a ceiling change, only when the document states all three and they add up; the quote says whose ceiling it is (a contract, an order, or a whole program); 30 of 30 |
| `gao_protest_numbers` | GAO protest numbers (B-4xxxxx) the document mentions in a sentence about a protest, of this or a related procurement; decisions cited as precedent are left out (all 120 numbers read) |
| `dla_approved_sources` | on DLA's AVN Form S53, the approved sources (CAGE \| name) from the form's own table, read by rule |
| `nsns` | National Stock Numbers written in the text, read by rule |
| `interested_firms_named` | firms (CAGE \| name where given) the document names as having responded or expressed interest. Can include the firm that got the award, and is not always every firm: in 20 random lists none named a firm that shouldn't be there, but 4 left out firms the document names. Never "none"; blank means none found. **Not a count of competitors:** on nearly half the lists (989 of 2,177 on 2026-11-11) the J&A's own proposed contractor is one of the firms, and on a third (730) it is the only one (see the next column) |
| `interested_firms_contractor_entry` | the entries of `interested_firms_named` that are the J&A's own proposed contractor (`vendor` or `additional_vendors`): the same name once case, punctuation and legal suffixes (Inc, LLC, Corp) are removed. 30 of 30 random matches were the same firm. Exact names only, so a blank means "no exact match", not "the contractor isn't listed": a parent company, a division or a misspelling is not caught |
| `not_to_exceed_usd` (`_quote`, `_quote_pages`) | a stated not-to-exceed amount for the action; caps on one part of it, estimate ranges and the VA's $5 million sole-source limit are left out (all 43 values read, 43 right) |
| `delay_to_compete_quote` (`_pages`) | the document's sentence on how long competing would delay the work (30 of 30) |
| `cost_to_compete_quote` (`_pages`) | the document's sentence on what competing would cost (29 of 30, 1 unclear) |
| `technical_data_reasons` (`_quote`, `_quote_pages`) | why missing technical data blocks competition, read by rule from the quote's own words: `data_not_available`, `government_lacks_rights`, `government_does_not_own_data`, `data_uneconomical_to_obtain` ("; "-joined). 39 of 41 judged in random samples right, 1 unclear, 1 a software subscription |
| `second_call_version` | the second call's prompt and checks version |

`extras_record_json` holds the second call's stored record for these fields only (the model's
answers for them, what the checks kept, and the run's model, prompt version and cost); the facts that
are not published are not in it either.

**Not published** (removed 2026-11-12). Six fields the extraction still asks for are no longer
columns, because they failed random-sample checks against the documents (each of 30 values read by
Claude subagents, not a person; files in [docs/checks/main_fields](@@PROJECT_URL@@/tree/main/docs/checks/main_fields)):
`need_by_date` (19 of 30 right: requested delivery dates on order forms taken as deadlines),
`stated_pop_limit_days` (18 of 30: the six-month extension option of FAR 52.217-8 taken as a cap on the
whole contract), `urgency_trigger` (17 of 30), `bridge_or_extension` (23 of 30 "yes" right: ceiling
increases and multi-year extensions called bridges), `market_research_methods` (77-84% of codes right in the October validation) and `contract_types` (11 of 18
stated types found). The model's answers for them are still in `record_json`, unchecked.

**Known weak spots** (validation numbers in [docs/field_extraction.md](@@PROJECT_URL@@/blob/main/docs/field_extraction.md)):

* People: names are copied from the public documents as printed, so they can
  carry layout errors (a title glued onto a name, a stray extra word) and
  digital-signature stamps such as `SMITH.JOHN.A.1234567890`. A redacted name
  is a null `name` in `people_json` and `[name redacted]` in
  `people_signature_block`. Redaction blocks with no visible title, and
  black-box redactions in typed PDFs, are usually missed.

**Themes** (`analysis/theme_tags.parquet`: one row per tagged passage, with its quote and page; `analysis/theme_status.parquet`: each notice's status per theme):

| Theme | The J&A says... |
|---|---|
| `workforce_cause` | a shutdown, staff losses, DOGE or a reorganisation caused the need or a delay |
| `agency_delay_cause` | the agency's own planning, reviews, approvals or staffing delayed competing it |
| `sources_rejected` | other firms responded but were found not capable |

**How it works.**

* **Extraction:** the model reads each notice's documents in full (including
  the transcriptions of scanned pages) and returns the fields above, each with
  the verbatim sentence it came from. Code then checks that every quote is in
  the document and that the value appears in its quote; anything that fails is
  removed and listed in `values_dropped_by_checks`. An approval ceiling
  ("not exceeding $15 million") is never reported as the value.
* **Themes:** a [keyword screen](@@PROJECT_URL@@/blob/main/src/federal_ja/analysis/patterns.py) finds candidate passages
  (e.g. "shutdown", "staff losses", "delayed", "responded to the sources
  sought"). Documents with no hit are not sent to the model for that theme.
  The model sees only the passages around the hits and answers a yes/no
  question with a quote; this runs twice, and a tag is kept only if its quote
  is found in the document.

**How the tables are updated.**

* **Extractions** (`analysis/extractions.parquet`) are refreshed after each
  successful daily collection run: notices with no row yet are extracted,
  newest posted first, and the table is republished. Each row says its
  `extract_version` and the dataset commit it was read from
  (`dataset_revision`). When the prompt changes, older rows are not
  re-extracted: the new prompt applies to notices extracted from then on.
  The current prompt is `@@EXTRACT_VERSION@@`. Rows from older prompts,
  which lack the fields added since, sit next to rows from the current one.
  Filter on `extract_version` to use one version.
  The second call runs in the same job, after the extraction, for notices
  that have a row but no second-call record, under its own spend cap.
* **Themes** (`analysis/theme_tags.parquet`, `analysis/theme_status.parquet`)
  are not refreshed: they are a one-off snapshot built 2026-10-18 from
  dataset revision `11a221ab5ae9583a95ae645883de75237a46d44d`, and notices collected after it have no theme
  status.

The model name and every prompt are in [prompts.yaml](@@PROJECT_URL@@/blob/main/src/federal_ja/analysis/prompts.yaml).
"""
EXPERIMENTAL_SECTION = EXPERIMENTAL_SECTION.replace("@@PROJECT_URL@@", config.PROJECT_URL)
# Read from prompts.yaml rather than typed here: the card once said the extract6
# backfill was "expected within a few days of 2026-10-21" long after it finished.
from ..analysis.promptfile import CONFIG as _PROMPTS  # noqa: E402
EXPERIMENTAL_SECTION = EXPERIMENTAL_SECTION.replace("@@EXTRACT_VERSION@@", _PROMPTS["extraction"]["version"])


def render_card(store: Store, start_date: str, built_at: str,
                us_cols: dict | None = None) -> str:
    s = summarize(store)
    from collections import Counter
    dl = Counter(a.get("download_status") for a in store.attachments.values())
    labels = {"link": "link to another website that is not fetched (URL kept in `link_url`)",
              "not_public": "not public on SAM",
              "deleted": "marked deleted by SAM",
              "deleted_at_download": "SAM answered 'The resource has been deleted' when downloaded",
              "link_error": "supported link whose document could not be fetched (see `download_error`)",
              "too_large": "over the size limit", "error": "download failed",
              "pending": "not yet downloaded", "unsupported_type": "unsupported resource type"}
    not_downloaded_lines = "\n".join(f"  * `{k}`: {v:,} ({labels.get(k, k)})"
                                      for k, v in sorted(dl.items()) if k != "ok")
    groups = Counter((n.get("agency"), n.get("solicitation_number")) for n in store.notices.values()
                     if n.get("solicitation_number"))
    multi = [v for v in groups.values() if v > 1]
    res_status = Counter((n.get("resources_status") or "").split(":")[0] for n in store.notices.values())
    n_tx_pages = sum(1 for v in store.pages.values() for r in v if r["text_source"] == "transcription")
    from .links import link_kind, source_host
    lk = Counter((source_host(a.get("link_url") or ""), a.get("download_status"))
                 for a in store.attachments.values()
                 if a.get("resource_type") == "link" and link_kind(a.get("link_url") or ""))
    link_lines = "Fetch results by host and status:\n\n" + ("\n".join(
        f"* `{h}` `{st}`: {n:,}" for (h, st), n in sorted(lk.items())) or "* none yet")
    failed = [(k, r) for k, v in store.pages.items() for r in v
              if r["needs_transcription"] and r["text_source"] != "transcription"]
    src = store.state.get("sources", {})
    source_lines = "\n".join(
        f"  * `{k}`: {v.get('last_modified', '?')}" for k, v in sorted(src.items())) or "  * (none recorded)"
    return CARD_TEMPLATE.format(
        project_url=config.PROJECT_URL, built_at=built_at, start_date=start_date,
        posted_max=(s["posted_date_max"] or "")[:10], source_lines=source_lines,
        n_notices=s["notices"], n_attachments=s["attachments"],
        n_exclusions=len(store.exclusions),
        n_pages=sum(len(v) for v in store.pages.values()),
        n_files=s["attachments_by_download_status"].get("ok", 0),
        gb=s["downloaded_bytes"] / 1e9, by_type=s["notices_by_type"],
        by_reason=s["notices_by_collection_reason"], title_pattern=JA_TITLE_PATTERN.pattern,
        by_res=s["notices_by_resources_status"], by_dl=s["attachments_by_download_status"],
        by_kind=s["downloaded_by_file_kind"], by_text=s["text_source"],
        n_scanned=s["pdfs_needing_transcription"], n_pdfs=s["pdfs"],
        n_pages_scanned=s["textless_pages"],
        model=config.TRANSCRIBE_MODEL, not_downloaded_lines=not_downloaded_lines,
        n_res_error=res_status.get("error", 0), n_no_att=res_status.get("no_attachments", 0),
        n_multi_groups=len(multi), n_multi_notices=sum(multi), n_tx_pages=n_tx_pages,
        sam_award_section=sam_award_section(store),
        usaspending_section=usaspending_section(store, us_cols),
        experimental_section=EXPERIMENTAL_SECTION,
        n_tx_failed_pages=len(failed), link_lines=link_lines, n_tx_failed_docs=len({k for k, _ in failed}),
        dictionary_mark=DICTIONARY_MARK,
    )


# The data dictionary is computed from the published tables, which are written
# after the card is rendered, so render_card leaves this marker and
# add_dictionary fills it in once published.write has run (hf_sync).
DICTIONARY_MARK = "<!-- data dictionary goes here -->"


def dictionary_section(publish_root: str) -> str:
    """The data dictionary of the data/ tables as published (from
    <workdir>/publish/), by data_docs.py from docs/tables.toml. Stops with an
    error if their columns no longer match the descriptions. The analysis/
    tables are not built by this job, so they are described only in
    docs/data_dictionary.md on GitHub."""
    from . import data_docs

    cfg = data_docs.load_config()
    tables = {n: t for n, t in cfg["tables"].items() if t["file"].startswith("data/")}
    joins = [j for j in cfg.get("joins", [])
             if j["left"].split(".")[0] in tables and j["right"].split(".")[0] in tables]
    md = data_docs.markdown(publish_root, {**cfg, "tables": tables, "joins": joins}, level=2,
                            source="the data/ tables in this dataset")
    return md + (f"\nThe `analysis/` tables are described in "
                 f"[docs/data_dictionary.md]({config.PROJECT_URL}/blob/main/docs/data_dictionary.md).\n")


def add_dictionary(card_text: str, publish_root: str) -> str:
    """Fill in render_card's marker. A text without the marker is returned as is."""
    if DICTIONARY_MARK not in card_text:
        return card_text
    return card_text.replace(DICTIONARY_MARK, dictionary_section(publish_root))


SAM_AWARD_TEMPLATE = """## Award and order number from the SAM notice record (`sam_award_*` columns in `notices`)

The CSV extracts give one award number (`award_number`). SAM's notice form
has a second box, the delivery or task **order** number, which the CSVs do
not carry. For a J&A that justifies one order, the award-number box usually
holds the vehicle the order is placed under (a GSA schedule, NASA SEWP, an
agency IDIQ), and only the order number says which order the J&A is for.
Joining J&As to contracts on `award_number` alone attaches such a J&A to
every order under that vehicle, including other agencies' orders.

These columns are read from the notice record the SAM.gov notice page itself
loads, `https://sam.gov/api/prod/opps/v2/opportunities/<notice_id>`
(`data2.award`), one request per notice, copied as the posting office typed
them (surrounding whitespace removed, nothing else changed):

| Column | SAM field |
|---|---|
| `sam_award_status` | `ok` (award block read), `no_award` (record read, no award block; usual for Special Notices), `not_found` (SAM answered 404), `error: ...`, `pending` (new or edited, not yet fetched); empty: not fetched yet |
| `sam_award_checked_at` | when the record was read (UTC) |
| `sam_award_number` | `award.number` (normally the same as the CSV's `award_number`) |
| `sam_award_order_number` | `award.deliveryOrderNumber`: the order the J&A is for, when it is for an order |
| `sam_award_date`, `sam_award_amount` | `award.date`, `award.amount` |
| `sam_awardee_name`, `sam_awardee_uei` | `award.awardee.name`, `award.awardee.ueiSAM` (often empty on J&As) |
| `sam_award_modification_number` | `award.justificationAuthority.modificationNumber` |
| `sam_justification_authority` | `award.justificationAuthority.authority`, SAM's code for the authority selected on the form, as stored, not normalised; values at build time, with notice counts: {authority_values} |
| `sam_organization_id` | `data2.organizationId`, the posting office's SAM Federal Hierarchy key; `agency`, `sub_tier`, `office` and `aac_code` are the same office's names and code from the CSV |

Caveats:

* `sam_award_order_number` is free text. Seen on 2026-10-23: the award
  number repeated, a solicitation number (e.g. a `Q` in the 9th character),
  and a number with a modification suffix (`..._P00020`). It is not
  validated or normalised here.
* Edits made on SAM after a notice was read are picked up only when the
  notice's CSV row changes (the same signal that re-checks the attachment
  list).
* Notices collected before these columns existed are filled by a one-time
  backfill (`ja-collect sam-awards --backfill`); until it has run, their
  `sam_award_status` is empty, which means unknown, not "no order".

Coverage at build time, notices by `sam_award_status`: {coverage}
"""


def authority_values(store: Store) -> str:
    """Every sam_justification_authority value with its notice count, most
    common first. Computed so the card can't fall behind the data (a fixed
    'seen:' list once left out far2, 1, far3 and others)."""
    from collections import Counter
    c = Counter(n.get("sam_justification_authority") for n in store.notices.values()
                if n.get("sam_justification_authority"))
    return ", ".join(f"`{k}` ({v:,})" for k, v in sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))) or "none yet"


def sam_award_section(store: Store) -> str:
    from .sam_award import coverage
    return SAM_AWARD_TEMPLATE.format(coverage=coverage(store), authority_values=authority_values(store))


USASPENDING_TEMPLATE = """## Vendor and amount from USAspending (`usaspending_*` columns in `notices`)

SAM's J&A notices rarely say who got the contract or for how much. Each
notice's `award_number` is looked up in USAspending's prime-contract
transactions, from the public Hugging Face dataset
[`{hf_dataset}`](https://huggingface.co/datasets/{hf_dataset}) (a Parquet
mirror of USAspending's Award Data Archive; only its `serve/contracts/<FY>.parquet`
files, FY{fy_first}-FY{fy_last}, which hold each transaction once). The files
are read from a Cloudflare R2 copy of those same files, not from Hugging Face
itself. Before reading, the join compares each year's file size on R2 with the
Hugging Face file and stops if any year differs or is missing, so it never
reads a stale copy. The sizes compared are recorded in
`data/collection_state.json` under `usaspending.serve_check`.

**As of:** the USAspending data runs through **{as_of}** (latest
`last_modified_date` in the files read; column `usaspending_as_of`). The join
was rebuilt on {joined_at} (UTC) and is rebuilt on every publish. Per-file
dates are in `data/collection_state.json` under `usaspending`.

**Match rate:** {matched:,} of {n:,} notices ({rate:.1%}) matched one
USAspending award.

| `usaspending_match_method` | notices | meaning |
|---|---|---|
{method_lines}

Notices posted more than 90 days before {as_of}: {old_matched:,} of {old_n:,}
matched ({old_rate:.1%}); posted in the last 90 days: {new_matched:,} of {new_n:,}
({new_rate:.1%}), mostly because of the reporting lag described below.

By agency (agencies with at least 50 notices). Most GSA J&As without a match
are Public Buildings Service real-property leases (`award_number` like
`LGA48151` or `GS-09P-LCA02608`), which are not reported as contracts to
USAspending; legislative-branch agencies (e.g. Library of Congress) do not
report to it either.

| agency | notices | matched |
|---|---|---|
{agency_lines}

**Read the amounts carefully.**

* `usaspending_total_obligated` is the sum of `federal_action_obligation`
  over every transaction of the matched award in FY{fy_first}-FY{fy_last}:
  money **obligated so far**. It is **not** the J&A's estimated value, which
  is often the ceiling over all option years. Obligations can be negative
  (de-obligations). Awards with transactions before FY{fy_first} are undercounted.
* For an IDV (an indefinite-delivery contract, BPA, or GWAC) the IDV's own
  transactions usually obligate nothing; money is obligated on the orders
  under it. `usaspending_idv_orders` and `usaspending_idv_orders_obligated`
  count the orders whose parent is that IDV and sum their obligations, for
  all ordering agencies (a GSA schedule or NASA SEWP contract can have orders
  from many agencies, so this is not the amount of the order the J&A is
  about). Only direct orders count; calls under a BPA that was set up under
  the IDV do not.
* `usaspending_current_total_value` and `usaspending_potential_total_value`
  are USAspending's award-level values (base and exercised options; base and
  all options) from the latest transaction.
* **Reporting lag.** USAspending publishes Department of Defense contract
  data about 90 days after the action, and an award is in USAspending only
  once its first action is reported. Recent J&As, DoD ones especially, may
  not match yet, and many J&As are posted before the award. A missing match
  is not evidence that no contract was signed.
* A match is by award number only. A notice's `award_number` is typed by the
  posting office and can be wrong, can be the IDV when the J&A is for one
  order, or can list several awards.

Columns:

| column | meaning |
|---|---|
| `usaspending_matched` | true if exactly one award was chosen |
| `usaspending_match_method` | how (table above) |
| `usaspending_match_note` | for `ambiguous`: the candidate award keys; for `piid_not_found`: whether the number looks like a solicitation number; for a match at another agency: says so |
| `usaspending_candidates` | number of USAspending awards with this PIID |
| `usaspending_award_key` | USAspending `contract_award_unique_key` |
| `usaspending_permalink` | the award's page on usaspending.gov |
| `usaspending_award_or_idv` | `AWARD` or `IDV` |
| `usaspending_award_type` | e.g. DEFINITIVE CONTRACT, DELIVERY ORDER, IDC, BPA |
| `usaspending_piid` | the matched `award_id_piid` as USAspending writes it |
| `usaspending_parent_award_piid` | for an order: the PIID of the IDV it was placed under |
| `usaspending_recipient_name`, `usaspending_recipient_uei` | the vendor (from the latest transaction) |
| `usaspending_recipient_parent_name` | the vendor's parent company |
| `usaspending_awarding_agency`, `usaspending_awarding_sub_agency`, `usaspending_awarding_office` | USAspending's awarding agency, sub-agency and office |
| `usaspending_same_agency` | USAspending's awarding agency is the notice's agency, by agency code (Army, Navy and Air Force count as Defense) or name; false is common and expected when an agency orders under another agency's contract (GSA schedules, NASA SEWP); empty when USAspending gives no agency |
| `usaspending_total_obligated` | sum of `federal_action_obligation`, US dollars (see above) |
| `usaspending_transactions` | number of transactions summed |
| `usaspending_current_total_value` | award-level base and exercised options value |
| `usaspending_potential_total_value` | award-level base and all options value |
| `usaspending_first_action_date`, `usaspending_latest_action_date` | earliest and latest `action_date` |
| `usaspending_extent_competed` | as reported on the latest transaction |
| `usaspending_other_than_full_and_open` | the exception cited on the latest transaction |
| `usaspending_idv_orders`, `usaspending_idv_orders_obligated` | IDVs only: orders under it and their summed obligations |
| `usaspending_as_of` | latest `last_modified_date` in the USAspending files read |
"""

METHOD_MEANING = {
    "exact": "the award number equals one award's PIID (ignoring case, spaces and punctuation)",
    "exact+agency": "several awards share the PIID; exactly one is at the notice's agency",
    "without_modification_number": "matched after dropping a trailing modification number (e.g. `_P00003`)",
    "without_modification_number+agency": "as above, then the notice's agency picked one of several",
    "ambiguous": "several awards share the PIID and the agency does not pick one; none chosen",
    "piid_not_found": "no USAspending award has this PIID (yet)",
    "no_piid": "`award_number` is empty or a placeholder (TBD, N/A, See J&A, XXXX, too short)",
    "multiple_award_numbers": "`award_number` lists several awards; not matched",
}


def usaspending_section(store: Store, us_cols: dict | None) -> str:
    from collections import Counter

    from . import usaspending

    info = store.state.get("usaspending")
    if us_cols is None or not info:
        return ""
    n = len(us_cols)
    matched = sum(1 for c in us_cols.values() if c["usaspending_matched"])
    methods = Counter(c["usaspending_match_method"] for c in us_cols.values())
    order = list(METHOD_MEANING)
    method_lines = "\n".join(
        f"| `{m}` | {k:,} | {METHOD_MEANING.get(m, '')} |"
        for m, k in sorted(methods.items(), key=lambda x: (order.index(x[0]) if x[0] in order else 99)))
    by_agency = Counter()
    by_agency_m = Counter()
    for nid, c in us_cols.items():
        a = (store.notices.get(nid) or {}).get("agency") or "(none)"
        by_agency[a] += 1
        by_agency_m[a] += bool(c["usaspending_matched"])
    agency_lines = "\n".join(
        f"| {a} | {k:,} | {by_agency_m[a]:,} ({by_agency_m[a] / k:.0%}) |"
        for a, k in by_agency.most_common() if k >= 50)
    import datetime as dt
    cutoff = (dt.date.fromisoformat(info["as_of"][:10]) - dt.timedelta(days=90)).isoformat()
    recent = {nid: (store.notices.get(nid) or {}).get("posted_date", "")[:10] >= cutoff for nid in us_cols}
    old_n = sum(1 for nid in us_cols if not recent[nid])
    old_m = sum(1 for nid, c in us_cols.items() if not recent[nid] and c["usaspending_matched"])
    new_n, new_m = n - old_n, matched - old_m
    years = [y["fiscal_year"] for y in info.get("fiscal_years", [])]
    return USASPENDING_TEMPLATE.format(
        hf_dataset=usaspending.HF_DATASET, fy_first=min(years), fy_last=max(years),
        as_of=info.get("as_of"), joined_at=(info.get("joined_at") or "")[:19],
        matched=matched, n=n, rate=matched / n if n else 0,
        method_lines=method_lines, agency_lines=agency_lines,
        old_n=old_n, old_matched=old_m, old_rate=old_m / old_n if old_n else 0,
        new_n=new_n, new_matched=new_m, new_rate=new_m / new_n if new_n else 0)
