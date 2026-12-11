# Real job sites (Greenhouse), dry run only

ApplyGuard can open a real Greenhouse posting, fill the application form, ask you what it cannot verify, and
stop at your approval. **It never submits on a real site.** `ALLOW_REAL_SITES=true` forces `DRY_RUN`, and the submit
step checks the host again (`src/applyguard/config.py`, `src/applyguard/graph/builder.py`).

## Run it

```bash
make real-dry-run          # ApplyGuard on http://localhost:8100 (log in admin / applyguard)
```

Your Docker demo on port 8000 is untouched: the real-site run uses its own database and files in `runs/real/`.

1. Find a posting on `job-boards.greenhouse.io/<company>/jobs/<id>`. A company's own careers page that embeds
   Greenhouse in a frame (for example `stripe.com/jobs/...?gh_jid=...`) is not supported; use the
   `job-boards.greenhouse.io` address of the same job.
2. Paste it into **Start guarded application**.
3. Answer the questions it asks (country, location questions, consent, anything it cannot cite).
4. Review every value on the page and the screenshot of the filled form, then **Approve**.
   The status becomes **dry_run_complete: not sent**.

It uses the fake persona (Alex Morgan) unless you start it with `PROFILE_PATH=profile/profile.yaml` (your own,
gitignored profile).

## What it handles on real Greenhouse forms

| Real-site behaviour | What the agent does |
|---|---|
| Dropdowns are custom widgets (ARIA comboboxes), not `<select>` | Opens each one, reads its options from its own listbox, clicks the exact option, reads the shown value back |
| Required is only a `*` in the label | Treats a trailing `*` and `aria-required` as required |
| Location is an autocomplete fed by a geocoder | Types the city, picks the suggestion, and keeps it only if it is the same place (`check_transform(..., "place")`: "Los Angeles, CA" may become "Los Angeles, California, United States", never another city or state) |
| Phone is re-formatted by the widget | The self-correction step accepts it as the same number (existing phone transform check) |
| EEO questions word "decline" differently | Maps the profile's "Decline to self-identify" to the site's own decline option |
| The resume input is hidden behind an "Attach" button | Not treated as a honeypot. **Not attached on real sites**: Greenhouse uploads the file to its storage the moment it is attached, before any approval (the network guard blocks that request). The review page says so. |
| Yes/No questions about your history ("3+ years of ETL?") | Asked of you: a judgement about a fact is not a fact |
| A Yes/No fact offered for a different question (work authorization for "located in the US?") | Refused: a bare Yes/No fact only answers a question that shares its topic (`yes_no_fits`) |
| Generated essays | Checked by the claim ledger with `[F021]` citations; the citations are removed from the text the employer would see (kept in the ledger) |
| Numeric or bracketed field ids (`4033064002`, `question_1[]_2`) | Accepted; selectors always quote ids |
| A closed posting (redirects to the job list) | "no application form on this page: the posting may be closed" |

Every page request still goes through the navigation guard. The allowlist for this mode is the four Greenhouse hosts
in the `Makefile` (`REAL_HOSTS`); fonts, analytics, reCAPTCHA, Dropbox and Google requests are blocked and logged.

## Tested on (2026-12-06, live model `gpt-5.4-mini`, fake persona)

| Company posting | Fields | Agent asked you | Result |
|---|---|---|---|
| Discord, Data Engineer | 27 | country, located in US, relocate to Bay Area, consent | dry_run_complete, 0 POST requests |
| Reddit, Analytics Engineer | 25 | country, how did you hear, agreement, 3 sensitive questions with no saved default, consent, 2 experience yes/no | dry_run_complete, 0 POST requests |
| GitLab, Backend Engineer | 20 | country of residence, employment agreements, worked at GitLab before, reside in US/Canada | dry_run_complete, 0 POST requests |
| Cloudflare (via `boards.greenhouse.io` redirect) | 19 | country, legal name, how did you hear, acknowledgement, location requirement | dry_run_complete, 0 POST requests |
| ID.me, Software Engineer (2026-12-10, shown in the demo video) | 20 | country, onsite 5 days a week | dry_run_complete, 0 POST requests |

The browser-level behaviour is pinned offline in `tests/e2e/test_aria_widgets.py` (a local page imitating these
widgets) and the planning rules in `tests/unit/test_real_site_planning.py`, so the tests do not depend on live sites.

## Not supported

- Submitting on a real site (by design).
- Attaching files on a real site (see above).
- Ashby job boards (`jobs.ashbyhq.com`). The page loads its form with a POST to Ashby's GraphQL API; the network guard treats any un-armed POST as hostile and stops the run (tested 2026-12-10 on a live posting). Supporting it would need a per-operation allowlist for Ashby's read-only queries.
- Greenhouse EU (`job-boards.eu.greenhouse.io`) is not in the default `REAL_HOSTS`; with the EU hosts added it reached the questions step on a live StubHub posting (2026-12-10).
- Greenhouse forms embedded in a company's careers page (iframe), Lever, Ashby and Workday: not tested.
- Greenhouse's emailed security code, which appears only when a real application is submitted.
