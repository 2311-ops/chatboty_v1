# Start Engine

Quick steps to start and test the Symbiot Technical Sales Compliance Agent.

## 1. Open The Project

```powershell
cd D:\Projects\chatboty
```

## 2. Check The Environment File

Make sure `.env` exists.

If it does not exist:

```powershell
Copy-Item .env.example .env
```

Then open `.env` and add your real API key:

```env
GROQ_API_KEY=your_real_groq_key_here
```

Recommended current settings:

```env
GROQ_MODEL=llama-3.1-8b-instant
LLM_MIN_SECONDS_BETWEEN_CALLS=20
LLM_DECOMPOSITION_ENABLED=false
LLM_COMMENT_SYNTHESIS_ENABLED=false
LLM_SUMMARY_SYNTHESIS_ENABLED=false
RETRIEVAL_TOP_K=3
```

Do not commit `.env`.

## 3. Check Private Assets

The app needs private manuals and the Excel template locally under:

```text
private_assets/
  knowledge/
  templates/
  approved_facts/
```

These files are private and must not be pushed to GitHub.

Optional check:

```powershell
uv run python scripts/bootstrap_assets.py
```

## 4. Start The App With Docker

```powershell
docker compose up --build
```

Leave this terminal open while using the app.

## 5. Open The UI

Go to:

```text
http://localhost:8000/ui/
```

If `/ui/` gives trouble, also try:

```text
http://localhost:8000/ui
```

## 6. Check Health

Open this in the browser:

```text
http://localhost:8000/health
```

The important fields should be healthy:

```text
knowledge_ready: true
template_ready: true
model_configured: true
libreoffice_ready: true
database_ready: true
```

## 7. Generate A Compliance Report

In the UI:

1. Upload the RFP/tender file.
2. Fill customer name and project name.
3. Click `Generate compliance report`.
4. Wait until the report finishes.
5. Download the PDF or XLSX.

It can take several minutes because the app checks each requirement against trusted evidence and calls the AI model with rate limiting.

## 8. Generate The Summary

After the compliance report is completed:

1. Click `Summarize in English` for an English technical sales summary.
2. Click `Summarize in Arabic` for an Arabic technical sales summary.
3. Wait for the summary panel to appear.
4. Review the explanation of YES, PARTIALLY, and NO items, including pros, cons, blockers, and applicability reasons.

## 9. Watch Logs

In the Docker terminal, watch for errors while generating:

```text
ERROR
Traceback
429
500
```

In another terminal, you can also run:

```powershell
docker compose logs -f agent
```

## 10. Stop The App

Press `Ctrl+C` in the Docker terminal, then run:

```powershell
docker compose down
```

## 11. Restart Later

Next time, start from the project folder:

```powershell
cd D:\Projects\chatboty
docker compose up
```

Use `--build` only when code or dependency files changed:

```powershell
docker compose up --build
```

## Useful Links

```text
UI:      http://localhost:8000/ui/
Health:  http://localhost:8000/health
API:     http://localhost:8000/docs
```

## Important Safety Rules

Never push these to GitHub:

```text
.env
private_assets/
data/
outputs/
*.pdf
*.docx
*.xlsx
```
