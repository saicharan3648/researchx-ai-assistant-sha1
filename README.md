# RESEARCHX — Phase 1

AI research assistant starter built with Python, FastAPI, Google Gemini, HTML, CSS and JavaScript.

## Phase 1 features
- Research topic input
- Quick, standard and deep response modes
- Gemini API integration on the backend
- Responsive dark dashboard
- Copy generated response
- API health endpoint

> This is an LLM-powered research prototype, not yet a multi-agent system. Web research, source citations, RAG, LangGraph agents and MySQL are planned for later phases.

## Requirements
- Python 3.10+
- A Gemini API key from Google AI Studio

## Windows setup (PowerShell)

```powershell
cd path\to\RESEARCHX

py -m venv .venv
.\.venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
pip install -r requirements.txt

Copy-Item .env.example .env
notepad .env
```

Add your Gemini API key to `.env` and save it.

## Run the application

```powershell
uvicorn backend.main:app --reload
```

Open:
- App: http://127.0.0.1:8000
- API health: http://127.0.0.1:8000/api/health
- API docs: http://127.0.0.1:8000/docs

## Troubleshooting
- `GEMINI_API_KEY` missing: confirm `.env` is in the project root, not inside `backend`.
- Model not found: change `GEMINI_MODEL` in `.env` to a model currently available to your Gemini API key.
- Quota or permission error: check the Gemini API project, billing/quota and key restrictions.
- Port in use: run `uvicorn backend.main:app --reload --port 8001` and open port 8001.

Never commit `.env` or share your API key.
