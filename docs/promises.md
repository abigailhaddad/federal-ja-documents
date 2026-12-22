# The promises check

Finds new sole-source notices for work an earlier document said would be competed. Experimental: an AI does the reading, nobody checks what it finds, and it is sometimes wrong. After each day's extraction run, `.github/workflows/promises.yml` opens one issue per finding, labeled `experimental`. Nothing here is in the newsletter or on its site, and a test keeps it that way.

## How it works

1. `find.py`: text rules pick out sentences in earlier documents about competing the work later.
2. `match.py`: pairs a new notice with up to three earlier documents from the same department, by a shared contract number, or by vendor name plus enough uncommon words in common.
3. `judge.py`: Claude Haiku reads each new notice with its earlier documents. Code then checks each answer: every quote must be in its document, the earlier sentence must not be a form letter or be hedged nearby, and the two documents must not cover the same dates or carry the same J&A number.
4. The vote: 3 calls per notice. If none finds anything, it stops; otherwise 9 in all, and 6 must agree on the same kind.

A **reversal** is a new notice that mentions no coming competition. **Slipped** means it says one is still coming.

## Running it

`python -m federal_ja.promises.cli --since 2026-11-22 --until 2026-12-21` writes `findings.json` and `findings.md`. Add `--estimate` for the cost only. `--seen FILE` skips notices already checked and records the new ones. `python -m federal_ja.promises.issues findings.json --repo OWNER/NAME` prints the issues; `--post` opens them.

## How often it's right

Each finding was read against both documents. Rules were changed after each window, so only the first pass on a window is a fair test of the rules used for it.

| Notices posted | Rules | Slipped: held up | Reversals |
|---|---|---|---|
| Oct 22 - Nov 21, 2026 | promises4 | 13 of 16 | 1, arguable |
| Oct 3 - 21, 2026 | promises6 | 4 of 5 | 0 |
| Sep 21 - Oct 2, 2026 | promises7 | 10 of 12 | 2: 1 held up, 1 wrong |

Reversals are too rare to have a rate. In a first run on Nov 22 - Dec 21, 2026, 2 of 3 were wrong; the hedge and protest checks were written from those two. The wrong one in September was the same justification posted twice; the J&A-number check was written from it.

## Known limits

- The vote removes unstable answers, not mistakes the model makes every time.
- Only the three best-matching earlier documents are read for each notice.
- Earlier documents start at January 20, 2025, and only those this dataset collected.
- A Special Notice is in this dataset only if its title says sole source or justification. One that says so only in its description is missed.
- Notices the model turned down have not been checked for missed cases.
