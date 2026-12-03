import os
from pathlib import Path
import time

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel, Field

from backend.academic_search import AcademicSource, discover_academic_sources
from backend.research_pipeline import (
    PipelineStage,
    ReferenceItem,
    StructuredReport,
    build_reference_items,
    render_markdown_report,
    run_gemini_structured_analysis,
)

ROOT_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = ROOT_DIR / "frontend"

load_dotenv(ROOT_DIR / ".env", override=True)

PLACEHOLDER_API_KEYS = {
    "PASTE_YOUR_GEMINI_API_KEY_HERE",
    "YOUR_GEMINI_API_KEY",
    "YOUR_API_KEY",
}

app = FastAPI(
    title="RESEARCHX API",
    description="Multi-Agent AI Academic Research Assistant",
    version="0.2.0",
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
    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=30000,
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )


class ResearchRequest(BaseModel):
    topic: str = Field(min_length=5, max_length=500)
    depth: str = Field(default="standard", pattern="^(quick|standard|deep)$")


class DiscoverySummary(BaseModel):
    total_sources: int
    papers_count: int
    theses_count: int
    sources_queried: dict[str, str]


class ResearchResponse(BaseModel):
    topic: str
    depth: str
    answer: str
    model: str
    papers: list[AcademicSource]
    references: list[ReferenceItem]
    report: StructuredReport
    discovery_summary: DiscoverySummary
    pipeline_stages: list[PipelineStage]


def _sanitize_error_text(message: str) -> str:
    """Remove the configured API key if it appears anywhere in an error message."""
    if api_key and api_key in message:
        return message.replace(api_key, "[REDACTED]")
    return message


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
        "version": "0.2.0",
        "gemini_configured": bool(client),
        "model": model_name,
        "academic_sources": ["OpenAlex", "Crossref", "Semantic Scholar"],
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

    stages: list[PipelineStage] = []

    # Agent 1: Academic Discovery Agent (OpenAlex papers & theses, Crossref, Semantic Scholar)
    t0 = time.time()
    discovery = discover_academic_sources(request.topic, request.depth)
    stages.append(
        PipelineStage(
            agent="Academic Discovery Agent",
            status="completed",
            detail=f"Found {discovery.total_sources} sources ({discovery.papers_count} papers, {discovery.theses_count} theses)",
            duration_ms=int((time.time() - t0) * 1000),
        )
    )

    # Agent 2: Deterministic APA Citation Builder
    t1 = time.time()
    references = build_reference_items(discovery.sources)
    stages.append(
        PipelineStage(
            agent="Citation & APA Formatter",
            status="completed",
            detail=f"Formatted {len(references)} verified APA references",
            duration_ms=int((time.time() - t1) * 1000),
        )
    )

    # Agent 3: Gemini Synthesis, Gap Analysis & Advisory Agent
    t2 = time.time()
    try:
        structured_report, used_model, attempted_models, sanitized_count = run_gemini_structured_analysis(
            client=client,
            primary_model=model_name,
            topic=request.topic,
            depth=request.depth,
            discovery=discovery,
            sanitize_fn=_sanitize_error_text,
        )
    except HTTPException:
        raise
    except Exception as exc:
        _raise_gemini_http_error(exc, [model_name])
    stages.append(
        PipelineStage(
            agent="Synthesis, Gap & Advisory Agent",
            status="completed",
            detail=f"Completed using {used_model}",
            duration_ms=int((time.time() - t2) * 1000),
        )
    )

    # Agent 4: Citation Verifier & Markdown Report Assembler
    t3 = time.time()
    full_markdown = render_markdown_report(
        topic=request.topic,
        report=structured_report,
        sources=discovery.sources,
        references=references,
    )
    stages.append(
        PipelineStage(
            agent="Verification & Report Assembler",
            status="completed",
            detail=(
                f"Verified citations ({sanitized_count} ungrounded citation marker(s) flagged)"
                if sanitized_count
                else "All inline citations verified against retrieved sources"
            ),
            duration_ms=int((time.time() - t3) * 1000),
        )
    )

    return ResearchResponse(
        topic=request.topic,
        depth=request.depth,
        answer=full_markdown,
        model=used_model,
        papers=discovery.sources,
        references=references,
        report=structured_report,
        discovery_summary=DiscoverySummary(
            total_sources=discovery.total_sources,
            papers_count=discovery.papers_count,
            theses_count=discovery.theses_count,
            sources_queried=discovery.sources_status,
        ),
        pipeline_stages=stages,
    )


@app.get("/")
def home():
    return FileResponse(FRONTEND_DIR / "index.html")


app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")
