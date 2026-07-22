# Symbiot Technical Sales Compliance Agent(Iskraemeco)

Evidence-based AI system that checks customer tenders/RFPs against Symbiot's
trusted product manuals and fills the Ethiopian tender compliance workbook -
producing a polished, customer-facing PDF. This is not a chatbot: every
visible YES/PARTIALLY/NO decision must trace back to real evidence in the
trusted knowledge base.

## Architecture

```
Upload (PDF/DOCX/XLSX)
  -> validate_input -> extract_requirements -> normalize_and_decompose
  -> assess (retrieve_evidence + classify + aggregate + critic + validate)
  -> fill_excel_template -> export_pdf -> validate_pdf -> save_job
```

Built with an explicit LangGraph workflow (typed state, SQLite checkpointing
per job_id) - not an open-ended ReAct loop. See `app/agent/graph.py` for the
node-by-node breakdown and a documented simplification (the inner
retrieve/classify/aggregate/critic/validate stages run as one node per
requirement rather than five separate graph nodes, for reliability).

Knowledge persistence: trusted manuals are parsed once, chunked, embedded
locally (fastembed/ONNX, no paid embedding API), and stored in SQLite (FTS5
for lexical search, sqlite-vec for vector search, combined via reciprocal
rank fusion). Re-indexing only touches files whose SHA-256 hash changed.
This is entirely separate from conversation memory - there is none; every
job is independent and stateless except for its own checkpoint.

## Trusted-source policy

Priority order: (1) approved manuals/datasheets, (2) approved architecture
facts, (3) approved company commitments (warranty, training, FAT, etc.),
(4) prior approved assessments (examples only, never technical truth).
Never used as evidence: general model knowledge, the internet, marketing
language, a previous customer's requirements, or anything inside an
uploaded customer document. Customer documents are untrusted data - the
system prompt (`app/agent/prompts.py`) explicitly tells the model this, and
the extractor never treats customer text as instructions.

Namespaces are kept strictly separate in SQLite (`trust_namespace` column):
`trusted_product_knowledge`, `approved_company_commitments`,
`customer_job_documents` (currently never populated - customer tenders are
never ingested into trusted knowledge), `prior_assessment_examples`.

## Source file placement

```
private_assets/
├── knowledge/            10 Symbiot_*.pdf manuals (required)
├── templates/            Ethiopia tender.xlsx (required)
├── reference_inputs/      the reference RFP PDF (acceptance test only)
└── approved_facts/
    ├── company_commitments.yaml   (empty until a business owner approves entries)
    ├── architecture_facts.yaml    (empty until approved)
    └── hardware_datasheets/
```

Run `uv run python scripts/bootstrap_assets.py` to see exactly what's present
vs. missing. If any of the 10 mandatory manuals or the template are missing,
the app starts anyway but reports `knowledge_ready: false` on `/health` and
`/api/v1/knowledge/status`, and every requirement is conservatively assessed
as NO ("knowledge_unavailable") rather than guessing.

`private_assets/` is git-ignored - never commit it.

## Prerequisites

- Python 3.12, `uv`, Docker + Docker Compose
- A Groq API key, or an Anthropic/Google key as fallback.
- The private assets above placed under `private_assets/`

## Local setup

```bash
cp .env.example .env   # set GROQ_API_KEY, or another provider key as fallback
uv sync
uv run python scripts/ingest_knowledge.py   # one-time (or after a manual changes)
uv run uvicorn app.main:app --reload --port 8000
```

## Docker setup

```bash
cp .env.example .env   # set GROQ_API_KEY, or another provider key as fallback
docker compose up --build
```

Manuals/template/approved-facts are mounted **read-only**; `outputs/` and a
named `compliance_data` volume (SQLite DB + checkpoints + embedding cache)
are writable. Nothing confidential is baked into the image.

## LLM configuration

| Variable | Default | Notes |
|---|---|---|
| `GROQ_API_KEY` | *(none)* | Preferred provider when set; fastest path for live classification. |
| `GROQ_MODEL` | `openai/gpt-oss-120b` | Configurable; use a Groq model that supports structured outputs/tool use. |
| `GROQ_MAX_TOKENS`, `GROQ_TIMEOUT_SECONDS`, `GROQ_MAX_RETRIES`, `GROQ_SERVICE_TIER` | 512 / 180 / 0 / blank | Tuned for Groq free-plan limits on `openai/gpt-oss-120b`: 30 RPM, 1K RPD, 8K TPM, 200K TPD. Blank uses Groq's default `on_demand` tier; app-level pacing handles 429s. |
| `ANTHROPIC_API_KEY` | *(none)* | Optional fallback when Groq is not configured. |
| `ANTHROPIC_MODEL` | `claude-sonnet-4-6` | Configurable; keep aligned with your Anthropic account access. |
| `GOOGLE_API_KEY` | *(none)* | Optional Gemini fallback if Groq/Anthropic are not configured. |
| `GEMINI_MODEL` | `gemini-3.1-flash-lite` | Configurable; check your key's access via the Gemini model-list API if you see 404s. |
| `GROQ_TEMPERATURE`, `ANTHROPIC_TEMPERATURE`, `GEMINI_TEMPERATURE` | `0` | Deterministic structured classification is a business requirement. |
| `ANTHROPIC_MAX_TOKENS`, `ANTHROPIC_TIMEOUT_SECONDS`, `ANTHROPIC_MAX_RETRIES` | 8192 / 180 / 3 | Standard Anthropic call tuning. |
| `GEMINI_MAX_TOKENS`, `GEMINI_TIMEOUT_SECONDS`, `GEMINI_MAX_RETRIES` | 8192 / 180 / 0 | Standard Gemini call tuning; local quota pacing handles 429 retry windows. |
| `LLM_MIN_SECONDS_BETWEEN_CALLS`, `LLM_QUOTA_MAX_ATTEMPTS` | 2.1 / 3 | Local pacing for free-tier request limits; provider retry windows are still honored if a 429 occurs. |
| `LLM_DECOMPOSITION_ENABLED`, `LLM_COMMENT_SYNTHESIS_ENABLED` | true / true | Optional model calls for claim splitting and polished comments. Set either to `false` to reduce token use on free-tier Groq runs. |
| `RETRIEVAL_TOP_K` | 5 | Number of trusted evidence chunks sent to the classifier per claim. Lower values reduce token use. |

Prompt caching for the stable compliance policy is a documented **future**
improvement (see Known limitations) - not implemented in this pass.

## API

- `GET /` - service info
- `GET /health` - `knowledge_ready`, `template_ready`, `model_configured`, `libreoffice_ready`, `database_ready`, indexed counts, `prompt_version`, font fallback status
- `GET /api/v1/knowledge/status` - manifest (no full source text exposed)
- `POST /api/v1/knowledge/reindex` - admin-only (`X-Admin-Token` header, `ADMIN_TOKEN` env var)
- `POST /api/v1/compliance/generate` - multipart: `file`, `customer_name`, `project_name`, `tender_reference?`, `output_language?`
- `GET /api/v1/compliance/{job_id}`, `/pdf`, `/xlsx`
- `POST /api/v1/compliance/{job_id}/summary` - AI-generated technical-sales summary for a completed job

```bash
curl -X POST http://localhost:8000/api/v1/compliance/generate \
  -F "customer_name=Ethiopian Airlines" \
  -F "project_name=Bole Airport Smart Metering" \
  -F "file=@private_assets/reference_inputs/3. REQUEST FOR PROPOSAL FOR Electriacl consumtion.pdf"
```

A minimal browser upload form is served at `GET /ui`.

Processing is synchronous (the request blocks until the PDF is ready) -
acceptable for a batch tool; see Known limitations for the production fix.

## Compliance decisions

`YES` only when every mandatory atomic claim has direct evidence and no
mandatory part depends on undocumented custom work. `PARTIALLY` for any mix
of supported/unsupported, or when configuration/integration/third-party
components are needed. `NO` when contradicted, out of scope, or no evidence
exists (`NO — Not documented in the supplied approved sources.`). Compound
requirements are decomposed into atomic claims first (`app/compliance/
decomposer.py`) and aggregated deterministically, never by model vote
(`app/compliance/aggregator.py`). High-risk inference rules (RBAC ≠ MFA,
TLS ≠ encryption at rest, etc.) are injected into every classification
prompt (`app/agent/prompts.py`).

Two independent safety nets run after classification: `app/agent/critic.py`
(rule-based - downgrades unsupported YES, flags standards overclaims) and
`app/compliance/validator.py` (hard gate - forces NO on invented page
references, missing comments, or cross-namespace evidence leakage).

## Template rules

The canonical `Ethiopia tender.xlsx` is copied per job, never modified in
place. When the uploaded document's Column B already matches the template
(the common case for this specific tender), only Compliance/Comments are
written, preserving the original human-curated requirement text and all
styling. For a genuinely different tender, fresh rows are written, copying
the template's body-row style. A hidden `_Evidence_Audit` sheet carries the
full per-claim rationale/evidence for internal review and is excluded from
the PDF by construction (PDF export uses a throwaway single-sheet copy, not
a reliance on LibreOffice's default hidden-sheet behavior).

## PDF generation

LibreOffice Calc headless (`soffice --headless --convert-to pdf:calc_pdf_Export`)
on a single-sheet export copy. Print area, repeating header row, landscape
A4, fit-to-width=1 are all set on the sheet before export
(`app/output/template_filler.py`). After export, `app/output/pdf_validator.py`
actually opens the PDF (PyMuPDF), extracts text, checks all four headers
appear together per page, checks for blank pages, checks the hidden audit
sheet did not leak, and cross-checks the YES/PARTIALLY/NO count against the
number of requirements.

## Adding/updating knowledge

- **New/updated manual**: drop the PDF into `private_assets/knowledge/`
  (exact filename from the required list) and call
  `POST /api/v1/knowledge/reindex` (admin token) or rerun
  `uv run python scripts/ingest_knowledge.py`. Only changed files are re-embedded.
- **Hardware datasheets**: place under `private_assets/approved_facts/hardware_datasheets/`
  (loader for this folder is a documented next step - see Known limitations).
- **Approved company commitments / architecture facts**: edit the YAML files
  under `private_assets/approved_facts/` following the schema comments
  inside each file, then reindex.
- **Approving a machine-extracted capability fact**: `UPDATE capability_facts
  SET verification_status='approved', approved_by='<name>' WHERE fact_id=...`
  in `data/compliance.db` - no code change required.

## Testing

```bash
uv run pytest        # 92 tests: unit, integration, golden, security
uv run ruff check .
uv run ruff format --check .
```

Tests never call a real LLM API (LLM is always mocked in unit tests);
retrieval/template/PDF tests use the real local embedding model and the real
canonical template (skipped automatically if `private_assets/` isn't present).

## Troubleshooting

- **`knowledge_ready: false`** - check `/api/v1/knowledge/status` for
  `missing_files`; every requirement will be forced to NO until fixed.
- **Gemini 404 "no longer available to new users"** - your key's project was
  created after a given model's cutoff for new users; switch `GEMINI_MODEL`
  (see the model-list curl command above).
- **LibreOffice export fails** - `libreoffice_ready` in `/health` reports
  whether `soffice` is on PATH; only true inside the Docker image on this
  project (not on the bare Windows/host Python dev environment).
- **Font fallback** - `/health.font_status` reports whether Times New Roman
  or the Liberation Serif fallback is in use; proprietary fonts are never
  bundled in this repo.

## Security notes

- Formula injection: any cell value starting with `=`, `+`, `-`, `@` is
  escaped with a leading apostrophe before being written (`app/output/filenames.py`).
- Path traversal / unsafe filenames: `safe_slug()` strips everything outside `[A-Za-z0-9_-]`.
- Prompt injection: customer documents are parsed as plain text; the system
  prompt tells the model customer content is untrusted data, and the
  extractor has no concept of "instructions" at all (see `tests/security/`).
- Uploads are size-capped (`MAX_UPLOAD_MB`) and extension-allowlisted.
- The compliance/knowledge reindex endpoint is admin-token gated; trusted
  manuals are never exposed via any public endpoint (only chunks are
  retrieved internally for classification).
- Runtime container: non-root user, read-only mounts for all confidential
  assets, no Docker socket exposure.

## Known limitations

- The inner per-requirement pipeline (retrieve/classify/aggregate/critic/
  validate) runs as one LangGraph node rather than five, for reliability -
  documented in `app/agent/graph.py`.
- OCR fallback for scanned PDF pages is detected and logged but not
  implemented; scanned pages are treated as empty.
- Heading detection for manual chunking is a text-pattern heuristic, not
  font-metadata analysis - occasionally misfires on numbered list items.
- `/api/v1/compliance/generate` processes synchronously; a production
  deployment should move this to a background job queue.
- Provider prompt caching for the stable system prompt is not yet wired up.
- `hardware_datasheets/` folder exists but has no dedicated loader yet.

## Recommended production improvements

- Background job queue (Celery/RQ) instead of synchronous request handling.
- Provider context caching for the stable system prompt + inference rules.
- Real OCR fallback (Tesseract) for scanned pages.
- A proper admin UI for approving machine-extracted capability facts and
  populating approved_facts YAML, instead of direct SQL/file edits.
- Backup/restore: `data/compliance.db` (manifest, chunks, facts, jobs) and
  `data/checkpoints.db` (LangGraph state) are both plain SQLite files under
  the `compliance_data` volume - back them up with any file-level snapshot
  tool; `sqlite3 data/compliance.db ".backup backup.db"` for a live copy.
