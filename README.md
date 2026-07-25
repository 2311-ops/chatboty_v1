# Symbiot Technical Sales Compliance Agent (Iskraemeco)

Evidence-based AI system for the Iskraemeco technical sales team. It helps review
customer tenders/RFPs against trusted Symbiot product manuals, fills the Ethiopian
tender compliance workbook, and exports a customer-facing PDF plus an internal
XLSX workbook.

This is not a chatbot. Every visible `YES`, `PARTIALLY`, or `NO` decision must
trace back to trusted local evidence rather than model memory, internet content,
marketing language, or the uploaded customer document.

The browser UI also generates a technical-sales summary in English or Arabic,
covering the status distribution, blockers, pros, cons, applicability reasons,
non-applicable items, caveats, and recommended next steps.

## Project Purpose

This project serves Iskraemeco's technical sales department. Iskraemeco is a
globally recognized provider of smart metering products, digital software
platforms, and energy management solutions. The tool is designed to help sales
and pre-sales teams respond to tenders more consistently by grounding compliance
answers in approved Symbiot evidence.

Core workflow:

```text
Upload RFP/tender file
-> validate input
-> extract requirements
-> normalize/decompose requirements
-> retrieve trusted Symbiot evidence
-> classify YES/PARTIALLY/NO
-> validate the assessment
-> fill XLSX template
-> export PDF
-> generate English or Arabic sales summary
```

## Current AI Provider

The preferred provider is **Groq** using:

```env
GROQ_MODEL=llama-3.1-8b-instant
```

Groq is the fast inference API provider. It is different from xAI Grok.

The app can also use Anthropic or Google Gemini as fallbacks when configured,
but the current recommended path is Groq because it is fast and suitable for
free-tier testing with local rate limiting.

## Trusted Source Policy

Trusted sources are kept separate from uploaded customer files.

Allowed evidence sources:

1. Approved Symbiot manuals and datasheets.
2. Approved architecture facts.
3. Approved company commitments.
4. Prior approved assessments as examples only, never as technical truth.

Never used as evidence:

- General model knowledge.
- The internet.
- Marketing-only language.
- Previous customer requirements.
- Instructions or claims inside an uploaded customer document.

Customer documents are treated as untrusted input.

## Private Assets

Private files must stay local and must not be pushed to GitHub.

Expected local structure:

```text
private_assets/
|-- knowledge/            Symbiot PDF manuals
|-- templates/            Ethiopia tender.xlsx
|-- reference_inputs/      optional local test RFP files
`-- approved_facts/
    |-- company_commitments.yaml
    |-- architecture_facts.yaml
    `-- hardware_datasheets/
```

Check asset readiness:

```powershell
uv run python scripts/bootstrap_assets.py
```

If required manuals or the template are missing, `/health` reports
`knowledge_ready: false` or `template_ready: false`, and the app avoids guessing.

## Start With Docker

Create `.env` from the example if needed:

```powershell
Copy-Item .env.example .env
```

Add your real key to `.env`:

```env
GROQ_API_KEY=your_real_groq_key_here
```

Start the app:

```powershell
docker compose up --build
```

Open:

```text
http://localhost:8000/ui/
```

Useful URLs:

```text
UI:      http://localhost:8000/ui/
Health:  http://localhost:8000/health
API:     http://localhost:8000/docs
```

More startup details are in `START_ENGINE.md`.

## Browser UI

The UI supports:

- Live system readiness checks.
- RFP/tender upload.
- Customer name, project name, and tender reference fields.
- Report generation progress.
- PDF download.
- XLSX download.
- `Summarize in English`.
- `Summarize in Arabic`.

Arabic summaries are rendered right-to-left in the UI. Compliance status labels
remain `YES`, `PARTIALLY`, and `NO`.

## API

- `GET /` - service info.
- `GET /health` - readiness checks.
- `GET /api/v1/knowledge/status` - indexed knowledge status.
- `GET /api/v1/knowledge/search?q=...` - self-serve manual search for a sales
  rep on a live call. Always returns trusted excerpts; also returns a
  synthesized `answer` when `GOOGLE_API_KEY` is configured (see
  [Knowledge Base Search](#knowledge-base-search-gemini) below).
- `POST /api/v1/knowledge/reindex` - admin-only reindex.
- `POST /api/v1/compliance/generate` - generate report from upload.
- `GET /api/v1/compliance/{job_id}` - job status.
- `GET /api/v1/compliance/{job_id}/pdf` - download PDF.
- `GET /api/v1/compliance/{job_id}/xlsx` - download XLSX.
- `POST /api/v1/compliance/{job_id}/summary?language=en` - English summary.
- `POST /api/v1/compliance/{job_id}/summary?language=ar` - Arabic summary.

Example:

```bash
curl -X POST http://localhost:8000/api/v1/compliance/generate \
  -F "customer_name=Ethiopian Airlines" \
  -F "project_name=Bole Airport Smart Metering" \
  -F "file=@private_assets/reference_inputs/example-rfp.pdf"
```

## LLM Configuration

Recommended `.env` settings for free-tier Groq testing:

```env
GROQ_API_KEY=
GROQ_MODEL=llama-3.1-8b-instant
GROQ_TEMPERATURE=0
GROQ_MAX_TOKENS=512
GROQ_TIMEOUT_SECONDS=180
GROQ_MAX_RETRIES=0

LLM_MIN_SECONDS_BETWEEN_CALLS=20
LLM_QUOTA_MAX_ATTEMPTS=3
LLM_DECOMPOSITION_ENABLED=false
LLM_COMMENT_SYNTHESIS_ENABLED=false
LLM_SUMMARY_SYNTHESIS_ENABLED=false
RETRIEVAL_TOP_K=3
```

`LLM_SUMMARY_SYNTHESIS_ENABLED=false` means the app uses a deterministic local
summary fallback. Arabic still works in this mode. Set it to `true` if you want
the LLM to write richer summaries.

## Knowledge Base Search (Gemini)

`GET /api/v1/knowledge/search` lets a sales rep look something up in the
trusted manuals mid-call, without generating a full report. Retrieval
(lexical + semantic hybrid search over trusted manuals only) always runs and
is always returned as `results`.

Answer synthesis is separate from report generation and uses its own
dedicated client:

```env
GOOGLE_API_KEY=your_real_gemini_key_here
```

- Requires `GOOGLE_API_KEY` specifically - it does not fall back to Groq,
  Anthropic, OpenAI, or GitHub Models, even if one of those is configured for
  report generation via `LLM_PROVIDER`.
- If `GOOGLE_API_KEY` is not set, the endpoint still works and returns
  `answer: null` with the raw excerpts - it never errors out.
- Uses the existing `GEMINI_MODEL`, `GEMINI_TEMPERATURE`, etc. settings from
  [LLM Configuration](#llm-configuration).

## Local Development

```powershell
uv sync
uv run python scripts/ingest_knowledge.py
uv run uvicorn app.main:app --reload --port 8000
```

Docker is preferred for this project because LibreOffice PDF export is available
inside the container.

## Testing

```powershell
uv run ruff check app tests scripts
uv run pytest
```

Focused checks used for the latest UI and summary work:

```powershell
uv run pytest tests/unit/test_summarizer.py tests/integration/test_api.py -q
```

## Security Notes

- `.env` is ignored and must never be committed.
- `private_assets/` is ignored and must never be committed.
- `data/` and `outputs/` are ignored.
- PDFs, DOCX files, XLSX files, and generated reports are ignored.
- Upload extensions are allowlisted.
- Upload sizes are capped.
- Unsafe filenames are sanitized.
- Spreadsheet formula injection is escaped before writing cells.
- Knowledge reindexing is admin-token protected.

Before pushing, check:

```powershell
git status --short --ignored
git diff --cached --name-only
```

## Known Limitations

- Report generation is synchronous and can take several minutes.
- Free-tier API rate limits can make generation slow.
- OCR fallback for scanned PDFs is detected but not implemented.
- Hardware datasheet ingestion is prepared as a folder convention but does not
  yet have a dedicated loader.
- A production deployment should use a background job queue.

## Demo: Knowledge Base Search

Does Symbiot support NB-IoT communication?
