# ATS resume format

The resume is generated from the verified profile by `src/applyguard/resume/builder.py`. The agent checks it with `src/applyguard/resume/validate.py:check_resume` before every upload. If the check fails, the upload field goes to the human instead of uploading.

| Rule | Why (ATS parsing) | Enforced by |
|---|---|---|
| Single column, top-to-bottom, no tables, images, icons, headers or footers | Parsers read text in stream order; columns and tables scramble it | builder (layout) |
| Line 1 = full name; line 2 = `email \| phone \| location \| LinkedIn` | Contact extraction looks at the top lines | validator |
| Sections in order **EDUCATION, EXPERIENCE, PROJECTS, SKILLS** (UPPERCASE headings); EDUCATION, EXPERIENCE and SKILLS required | Standard section names are what parsers look for | validator |
| Entries `Title, Organization, Dates` and then `- ` bullets | Consistent entry shape | builder |
| Helvetica; 16/11/10 pt | Standard fonts embed and extract reliably | builder |
| Exactly one page, uncompressed text layer | Image-only PDFs are unreadable to ATS parsers | validator |
| File name `First_Last_Resume.pdf` | Recruiters and ATS show the file name | validator |
| Every word traceable to a profile fact; manifest `*.manifest.json` maps line → fact IDs | No fabrication on the resume either | validator + manifest |

The mock TalentFlow portal parses the uploaded PDF on the server and stores the extracted name, email, phone and sections. The eval checker uses that stored parse to confirm the resume really is machine-readable. You can preview the resume at `/resume` in the UI, or with `uv run python -m applyguard.resume`.
