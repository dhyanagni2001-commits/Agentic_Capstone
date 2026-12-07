# Profile import (resume and GitHub)

The agent fills forms and builds its resume **only from profile facts**. Import turns your resume and GitHub into those
facts without letting the model invent any.

## Use it

1. Open **Import profile** in the top bar (`/profile/import`).
2. Upload your resume (`.pdf` with a text layer, `.docx`, `.txt`, `.md`; at most 5 MB) and/or type your GitHub username.
3. Review the proposed facts. Each row shows where it came from:
   - **found in your resume**: ticked;
   - **NOT found in your resume**: unticked; the model changed or invented it. Fix the value or leave it out;
   - **GitHub repository ...**: from the public GitHub API.
4. Edit anything, untick anything wrong, then **Save approved facts as my profile**.
5. The next page previews the resume these facts produce and offers `profile.yaml`. Save it as `profile/profile.yaml`
   (gitignored) and start with `PROFILE_PATH=profile/profile.yaml make real-dry-run`.

## Why it is safe

| Step | Who does it | Check in code |
|---|---|---|
| Read the file | code (`pypdf`, DOCX XML) | size, page count and type limits; image-only PDFs refused |
| Propose facts | LLM (`extract_facts` prompt) | output must be a list; keys outside an allowlist are dropped; duplicates removed |
| Is it really in the resume? | code (`grounded`) | every comma-separated part of the value must appear in the resume text; phone numbers compare digits |
| Keep or drop | **you** | only ticked rows are saved |
| Valid profile? | code | the same `Profile` model the agent loads; needs a name and email; one value per key; IDs assigned in code |

Yes/no answers (work authorization, sponsorship), salary, demographics and ID numbers are never imported. The agent asks
you for those during an application and remembers your approved answers. The sensitive-field policy (`never_fill`,
`sensitive_defaults`) is copied from the running profile.

Your resume text is sent to the configured LLM provider. GitHub is read through `api.github.com` (public data only, no
token). Upload and profile files are written under `runs/import/` with owner-only permissions.

Code: `src/applyguard/profile_import/__init__.py`, routes in `src/applyguard/api/main.py`, tests in
`tests/unit/test_profile_import.py`.
