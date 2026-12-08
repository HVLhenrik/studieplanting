# AI-assisted programme review

A manually triggered AI workflow in VS Code, not an app. The assistant gathers
public HVL pages, analyses them, fills the existing Word template and gives you
a draft to review. No API key, cloud deployment or Python dependencies are needed.
Requires Python 3.11 or newer.

On this machine use `py -3.12` instead of `python`: the Python 3.11 executable
currently on PATH is missing its standard library. The working interpreter is
`C:\Program Files\Python312\python.exe`.

## First completed draft

The Geologi og geofare pilot for cohort 2026h is available as
[draft-concise.docx](reviews/geologi-2026h-review/draft-concise.docx), with a
[review summary](reviews/geologi-2026h-review/draft-concise-summary.txt).
It covers 29 template rows, 22 course plans and 12 programme outcomes.
The source bundle and editable findings are saved beside it. The earlier, detailed
Word draft is retained, but is no longer the default output style.

## Start a review

Open this folder in VS Code with a skill-capable assistant and say:

> Use the programme-review skill to analyse
> https://www.hvl.no/studier/studieprogram/geologi-og-geofare/ for cohort 2026h.
> Fetch all course plans and fill the Word template in Nynorsk for my review.

The reusable instructions are in
[SKILL.md](.github/skills/programme-review/SKILL.md).
If your assistant does not discover local skills automatically, explicitly ask it
to read and follow that file. An assistant session is required: running the helper
alone does **not** perform AI analysis.

You supply the programme URL and cohort. The workflow collects:

1. Public programme description.
2. Cohort study plan.
3. Cohort education plan and every linked course (including elective pathways).
4. NOKUT's NKR level descriptors.

It saves source snapshots and URLs, reads every course, drafts the template rows,
checks citations and generates a new Word document. It never edits the original
template. Course-by-course narratives and an exhaustive outcome matrix are
optional, not part of the default workflow.

## Outputs

Each run gets a new directory under `reviews` containing:

- `draft-concise.docx`: concise completed table, with a single draft notice.
- `draft-concise-summary.txt`: automatically generated findings and limitations.
- `draft-concise-evidence.txt`: row quotations, course inventory/years and source URLs.
- `review.json`: editable, structured AI findings.
- `validation.json`: completeness and quotation checks.
- `bundle.json` and `sources`: fixed evidence, course inventory and version notes.

For revisions, ask the assistant to update `review.json` and render to a new Word
filename. For new source material, recollect into a new directory. No output Word
file is overwritten.

## Report style

The supplied
[MMO example](MMO%20-%20studie-%20og%20emneplananalyse%20periodiske%20evalueringar.docx)
is the style reference: short factual entries and brief, actionable comments.
Routine satisfactory fields need no comment. More complex findings can take a
short paragraph; shared limitations appear once rather than in every row.
The Word document has no course-by-course annex, outcome matrix or repeated
quotations/status codes. Detailed analysis and traceability remain available in
the source snapshots, evidence file and JSON; a shorter report does not mean
checking fewer courses.

## Lower-token default

The assistant writes the table findings once, with short supporting quotations,
and records inspected course codes in `reviewed_courses`. It still checks
programme/course outcome coverage, but need not write a separate paragraph about
every course or a full outcome matrix. Existing detailed reviews remain supported.
Those two sections accounted for about 63% of the generated JSON text in the
Maskin Haugesund review; this is a text-volume measurement, not a measured
reduction in total session tokens.

Reuse collected sources for revisions, read each snapshot once, and query only
needed metadata from `bundle.json` instead of reading its duplicate source text.
Do not inspect helper code, rerun software tests or re-extract the full example
for every programme.

### Which checks are needed?

- **Every review:** automatic row, citation and course-checklist validation;
  read the completed table for accuracy and brevity; confirm Word opens and
  paginates when available. The course checklist records the assistant's claim
  of inspection, not proof, and quote matching does not prove a conclusion.
- **Only when helper code changes:** run the existing unit tests for fetching/
  discovery, validation and Word rendering. These tests are quick local code,
  not AI calls. They do not need to be rerun for new programme content.
- **Optional on request:** exhaustive outcome matrix, course narratives or a
  deeper audit. These increase generated text substantially.

## What you still review

- Whether the cited material actually supports the AI's conclusions.
- Outcome coverage, level and progression, using the relevant NOKUT descriptors.
- Course-year mismatches and any missing sources.
- Elective pathways and the distinction between globally compulsory courses and
  courses compulsory only within a chosen pathway.
- Whether a proposed discrepancy requires correction.
- Final Word pagination and appearance.

The 2023 template's regulation references are **not verified current law**.
Without approved internal guidance the workflow makes documentary observations
and flags judgement calls; it does not certify regulatory compliance or invent
an assessment-percentage calculation. Local internal documents are not uploaded.

## Helper commands

Run in this folder using your configured Python interpreter:

```powershell
py -3.12 .\tools\programme_review.py collect --programme "https://www.hvl.no/studier/studieprogram/geologi-og-geofare/" --cohort 2026h --out ".\reviews\geologi-2026h"
py -3.12 .\tools\programme_review.py prepare --bundle ".\reviews\geologi-2026h\bundle.json" --template ".\Mal - studie- og emneplananalyse periodiske evalueringar - oppdatert 2023.docx"
# The assistant reads the snapshots and fills review.json here.
py -3.12 .\tools\programme_review.py render --bundle ".\reviews\geologi-2026h\bundle.json" --review ".\reviews\geologi-2026h\review.json" --template ".\Mal - studie- og emneplananalyse periodiske evalueringar - oppdatert 2023.docx" --output ".\reviews\geologi-2026h\draft-concise.docx"
# Only after changing helper code:
py -3.12 -m unittest discover -s .\tests -v
```

Collection supports public `www.hvl.no` and `www.nokut.no` HTTPS pages only. It
fetches sequentially with timeouts and a short delay. Failures are recorded and
return a nonzero exit code; the partial bundle remains available for diagnosis.
The assistant must inspect the inventory against the complete education plan.
Unexpected zero-course discovery stops collection. The compact workflow does not
rely on automatic extraction of an exhaustive outcome matrix: the assistant must
read and assess the study-plan outcomes directly.
