import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from google import genai
from google.genai import errors as genai_errors
from pydantic import BaseModel, Field

ROOT_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = ROOT_DIR / "frontend"

load_dotenv(ROOT_DIR / ".env", override=True)

PLACEHOLDER_API_KEYS = {
    "PASTE_YOUR_GEMINI_API_KEY_HERE",
    "YOUR_GEMINI_API_KEY",
    "YOUR_API_KEY",
}
FALLBACK_MODELS = ("gemini-3.6-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite")

app = FastAPI(
    title="RESEARCHX API",
    description="AI-powered research assistant - Phase 1",
    version="0.1.0",
)

api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
model_name = (os.getenv("GEMINI_MODEL") or "gemini-3.6-flash").strip() or "gemini-3.6-flash"

config_error: str | None = None
if not api_key:
    config_error = "Gemini API key is missing. Add GEMINI_API_KEY to the root .env file."
    client = None
elif api_key.upper() in PLACEHOLDER_API_KEYS or api_key.upper().startswith("PASTE_"):
    config_error = "GEMINI_API_KEY in .env is still a placeholder value. Replace it with a valid Gemini API key."
    client = None
else:
    client = genai.Client(api_key=api_key)


class ResearchRequest(BaseModel):
    topic: str = Field(min_length=5, max_length=500)
    depth: str = Field(default="standard", pattern="^(quick|standard|deep)$")


class ResearchResponse(BaseModel):
    topic: str
    answer: str
    model: str


def _sanitize_error_text(message: str) -> str:
    """Remove the configured API key if it appears anywhere in an error message."""
    if api_key and api_key in message:
        return message.replace(api_key, "[REDACTED]")
    return message


def _candidate_models(primary: str) -> list[str]:
    """Return ordered list of models starting with primary, followed by fallbacks."""
    models: list[str] = []
    for candidate in (primary, *FALLBACK_MODELS):
        if candidate and candidate not in models:
            models.append(candidate)
    return models


def _extract_response_text(response: object) -> str:
    """Safely extract text from a Gemini response, surfacing block reasons if empty."""
    try:
        text = getattr(response, "text", None)
    except ValueError as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Gemini returned an unreadable response: {_sanitize_error_text(str(exc))}",
        ) from exc

    if text and text.strip():
        return text

    candidates = getattr(response, "candidates", None) or []
    if candidates:
        finish_reason = getattr(candidates[0], "finish_reason", None)
        if finish_reason:
            raise HTTPException(
                status_code=502,
                detail=f"Gemini returned an empty response (finish reason: {finish_reason}).",
            )
    return "The model returned an empty response."


def _raise_gemini_http_error(exc: Exception, attempted_models: list[str]) -> None:
    """Translate Gemini SDK or network exceptions into clear, sanitized HTTP errors."""
    models_note = (
        f" (models tried: {', '.join(attempted_models)})"
        if len(attempted_models) > 1
        else f" (model: {attempted_models[0]})"
    )

    if isinstance(exc, genai_errors.APIError):
        status_code = exc.code if isinstance(exc.code, int) and 400 <= exc.code <= 599 else 502
        status_label = exc.status or "API_ERROR"
        detail_msg = _sanitize_error_text(exc.message or str(exc))
        raise HTTPException(
            status_code=status_code,
            detail=f"Gemini API error [{status_code} {status_label}]{models_note}: {detail_msg}",
        ) from exc

    detail_msg = _sanitize_error_text(str(exc) or type(exc).__name__)
    raise HTTPException(
        status_code=502,
        detail=f"Gemini request failed ({type(exc).__name__}){models_note}: {detail_msg}",
    ) from exc


@app.get("/api/health")
def health():
    payload = {
        "status": "ok",
        "service": "RESEARCHX",
        "gemini_configured": bool(client),
        "model": model_name,
    }
    if config_error:
        payload["config_error"] = config_error
    return payload


@app.post("/api/research", response_model=ResearchResponse)
def research(request: ResearchRequest):
    if client is None:
        raise HTTPException(
            status_code=503,
            detail=config_error or "Gemini API key is missing. Add GEMINI_API_KEY to the root .env file.",
        )

    depth_instructions = {
        "quick": "Give a concise overview with the most important points.",
        "standard": "Give a well-structured explanation with headings, examples, benefits, challenges, and a conclusion.",
        "deep": "Give a detailed research-style response with background, key concepts, current applications, benefits, limitations, risks, future directions, and a conclusion. Clearly identify claims that need external verification.",
    }

    prompt = f"""
You are RESEARCHX, a careful research assistant.

Research topic: {request.topic}

Research depth: {request.depth}
Instructions: {depth_instructions[request.depth]}

Rules:
- Use clear, professional language.
- Structure the answer with useful Markdown headings and bullet points.
- Distinguish established facts from predictions or opinions.
- Do not invent citations, URLs, statistics, or publication details.
- You do not have web-search tools in this Phase 1 prototype. Be transparent
  when information may be incomplete or may need checking against current sources.
- End with 3 suggested follow-up research questions.
"""

    models_to_try = _candidate_models(model_name)
    attempted_models: list[str] = []
    last_exc: Exception | None = None

    for candidate_model in models_to_try:
        attempted_models.append(candidate_model)
        try:
            response = client.models.generate_content(
                model=candidate_model,
                contents=prompt,
            )
            answer = _extract_response_text(response)
            return ResearchResponse(
                topic=request.topic,
                answer=answer,
                model=candidate_model,
            )
        except HTTPException:
            raise
        except genai_errors.APIError as exc:
            last_exc = exc
            print(
                f"Gemini APIError on model {candidate_model}: "
                f"code={exc.code}, status={exc.status}, message={_sanitize_error_text(exc.message or str(exc))}"
            )
            # Only fall back on unavailable/overloaded or deprecated/not-found models.
            if exc.code in (404, 503):
                continue
            _raise_gemini_http_error(exc, attempted_models)
        except Exception as exc:
            last_exc = exc
            print(
                f"Gemini request failed on model {candidate_model}: "
                f"{type(exc).__name__}: {_sanitize_error_text(str(exc))}"
            )
            _raise_gemini_http_error(exc, attempted_models)

    if last_exc is not None:
        _raise_gemini_http_error(last_exc, attempted_models)
    raise HTTPException(status_code=502, detail="Gemini could not complete the request.")


@app.get("/")
def home():
    return FileResponse(FRONTEND_DIR / "index.html")


app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")
