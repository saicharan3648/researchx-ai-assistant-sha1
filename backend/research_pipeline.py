from __future__ import annotations

import re
import time
from typing import Callable

from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel, Field

from backend.academic_search import AcademicSource, DiscoveryResult

FALLBACK_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.5-flash",
)


class GroundedPoint(BaseModel):
    text: str
    evidence_type: str = "AI-generated hypothesis"
    citations: list[int] = Field(default_factory=list)


class ResearchGapAnalysis(BaseModel):
    scope_note: str
    problems_addressed: list[GroundedPoint] = Field(default_factory=list)
    limitations_of_existing_approaches: list[GroundedPoint] = Field(default_factory=list)
    less_explored_topics: list[GroundedPoint] = Field(default_factory=list)
    improvement_areas: list[GroundedPoint] = Field(default_factory=list)
    research_opportunities: list[GroundedPoint] = Field(default_factory=list)


class RecommendationItem(BaseModel):
    title: str
    approach: str
    rationale: str
    technologies_and_algorithms: list[str] = Field(default_factory=list)
    potential_datasets: list[str] = Field(default_factory=list)
    suggested_experiment: str
    expected_benefits: str
    limitations: str
    supporting_citations: list[int] = Field(default_factory=list)


class AIRecommendations(BaseModel):
    directions: list[RecommendationItem] = Field(default_factory=list)
    future_research_questions: list[str] = Field(default_factory=list)


class ApproachItem(BaseModel):
    name: str
    description: str
    best_use_case: str
    trade_offs: str
    citations: list[int] = Field(default_factory=list)
    evidence_status: str = "Requires verification"


class KeyFindingsAndBestApproaches(BaseModel):
    summary: str
    effective_approaches: list[ApproachItem] = Field(default_factory=list)
    evidence_based_suggestions: list[str] = Field(default_factory=list)


class StructuredReport(BaseModel):
    overview: str
    research_gap_analysis: ResearchGapAnalysis
    ai_recommendations: AIRecommendations
    key_findings_and_best_approaches: KeyFindingsAndBestApproaches


class ReferenceItem(BaseModel):
    index: int
    apa: str
    title: str
    publication_type: str
    doi: str | None = None
    url: str | None = None


class PipelineStage(BaseModel):
    agent: str
    status: str
    detail: str
    duration_ms: int


def candidate_models(primary: str) -> list[str]:
    models: list[str] = []
    for item in (primary, *FALLBACK_MODELS):
        if item and item not in models:
            models.append(item)
    return models


def _format_sources_context(sources: list[AcademicSource]) -> str:
    if not sources:
        return (
            "NO VERIFIED ACADEMIC SOURCES WERE RETRIEVED FROM OPENALEX/CROSSREF/SEMANTIC SCHOLAR.\n"
            "Do NOT invent any paper titles, authors, years, DOIs, URLs, or numeric citations [1].\n"
            "Mark empirical claims with [Requires verification]."
        )

    blocks: list[str] = []
    for src in sources:
        authors_str = ", ".join(src.authors[:6]) + (" et al." if len(src.authors) > 6 else "")
        if not authors_str:
            authors_str = "Unknown author"
        abstract_str = src.abstract or "Abstract not provided by source metadata."
        if len(abstract_str) > 1200:
            abstract_str = abstract_str[:1200].rstrip() + "..."
        blocks.append(
            f"[{src.index}] Title: {src.title}\n"
            f"Type: {src.publication_type}\n"
            f"Authors: {authors_str}\n"
            f"Year: {src.year or 'n.d.'}\n"
            f"Venue/Source: {src.venue or 'Not specified'}\n"
            f"DOI: {src.doi or 'None'}\n"
            f"Citations: {src.citation_count if src.citation_count is not None else 'Unknown'}\n"
            f"Database: {src.source_database}\n"
            f"Abstract: {abstract_str}"
        )
    return "\n\n---\n\n".join(blocks)


def _build_analysis_prompt(topic: str, depth: str, discovery: DiscoveryResult) -> str:
    depth_guidance = {
        "quick": "Keep explanations concise and high-signal (2-3 items per gap category, 2-3 recommendation directions, 3 future research questions, 2-3 best approaches).",
        "standard": "Provide thorough academic depth (3-4 items per gap category, 3-4 recommendation directions, 4 future research questions, 3-4 best approaches).",
        "deep": "Provide comprehensive doctoral-level synthesis (4-5 items per gap category, 4-5 recommendation directions, 5 future research questions, 4-5 best approaches).",
    }[depth]

    sources_block = _format_sources_context(discovery.sources)
    max_idx = len(discovery.sources)
    citation_rule = (
        f"Valid citation indices are strictly [1] through [{max_idx}]. NEVER cite any number outside 1..{max_idx}."
        if max_idx > 0
        else "Because 0 sources were retrieved, citations arrays must be empty [] and do not output [1], [2], etc."
    )

    return f"""You are the RESEARCHX Academic Analysis & Advisory Multi-Agent System.
Analyze the research topic and ONLY the verified academic sources retrieved below.

Topic: {topic}
Requested depth: {depth}
Depth guidance: {depth_guidance}

VERIFIED RETRIEVED SOURCES:
{sources_block}

STRICT GROUNDING & ACCURACY RULES:
1. {citation_rule}
2. NEVER invent paper titles, authors, years, DOIs, URLs, statistics, or quotes.
3. In `overview`, explain the topic clearly in Markdown paragraphs/bullets, citing retrieved papers inline like [1] or [2] wherever a claim is supported by those retrieved sources. Any factual claim not directly supported by the retrieved abstracts/metadata MUST include `[Requires verification]`.
4. In `research_gap_analysis`:
   - `scope_note`: Explicitly state that gap observations are scoped to the {max_idx} retrieved sources above (and must not be interpreted as proof that a topic is globally unexplored).
   - For each item in `problems_addressed`, `limitations_of_existing_approaches`, `less_explored_topics`, `improvement_areas`, and `research_opportunities`:
     - Set `evidence_type` strictly to `"Source-supported"` (ONLY when directly supported by retrieved sources and `citations` is non-empty) or `"AI-generated hypothesis"`.
     - Never claim a gap is "completely unexplored" globally; phrase as under-represented in the retrieved literature unless strong evidence exists.
5. In `ai_recommendations`:
   - Provide concrete `directions`: each with `title`, `approach`, `rationale` (explaining why it is useful and referencing supporting papers `[n]` where applicable), `technologies_and_algorithms`, `potential_datasets` (if suggesting a dataset not explicitly named in retrieved abstracts, append ` [Verify availability & suitability]`), `suggested_experiment`, `expected_benefits`, `limitations`, and `supporting_citations`.
   - Provide 3 to 5 `future_research_questions`.
6. In `key_findings_and_best_approaches`:
   - `summary`: Summarize the strongest empirical/methodological findings across the retrieved papers (and mark unverified generalizations `[Requires verification]`).
   - `effective_approaches`: List the most effective methods/approaches, their `best_use_case`, `trade_offs`, `citations`, and `evidence_status` (`"Source-supported"` or `"Requires verification"`).
   - `evidence_based_suggestions`: Provide actionable, evidence-based guidelines for achieving stronger research results (baselines, evaluation metrics, ablations, dataset hygiene, reproducibility).
"""


def _filter_citations(citations: list[int], max_idx: int) -> list[int]:
    valid: list[int] = []
    for c in citations:
        if isinstance(c, int) and 1 <= c <= max_idx and c not in valid:
            valid.append(c)
    return valid


def _sanitize_inline_citations(text: str, max_idx: int) -> str:
    def _replace_group(match: re.Match[str]) -> str:
        raw_nums = [int(part.strip()) for part in match.group(1).split(",") if part.strip().isdigit()]
        tokens: list[str] = []
        for num in raw_nums:
            if 1 <= num <= max_idx:
                tok = f"[{num}]"
                if tok not in tokens:
                    tokens.append(tok)
            else:
                if "[Requires verification]" not in tokens:
                    tokens.append("[Requires verification]")
        return " ".join(tokens) if tokens else match.group(0)

    return re.sub(r"\[(\d+(?:\s*,\s*\d+)*)\]", _replace_group, text)


def verify_and_normalize_report(report: StructuredReport, max_idx: int) -> tuple[StructuredReport, int]:
    """Verify inline and structured citations against retrieved source indices."""
    sanitized_count = 0

    def _clean_text(t: str) -> str:
        nonlocal sanitized_count
        cleaned = _sanitize_inline_citations(t, max_idx)
        if cleaned != t:
            sanitized_count += 1
        return cleaned

    report.overview = _clean_text(report.overview)

    gap = report.research_gap_analysis
    gap.scope_note = _clean_text(gap.scope_note)
    for bucket in (
        gap.problems_addressed,
        gap.limitations_of_existing_approaches,
        gap.less_explored_topics,
        gap.improvement_areas,
        gap.research_opportunities,
    ):
        for point in bucket:
            point.text = _clean_text(point.text)
            point.citations = _filter_citations(point.citations, max_idx)
            if point.citations and "source" in point.evidence_type.lower():
                point.evidence_type = "Source-supported"
            else:
                point.evidence_type = "AI-generated hypothesis"

    recs = report.ai_recommendations
    for item in recs.directions:
        item.title = _clean_text(item.title)
        item.approach = _clean_text(item.approach)
        item.rationale = _clean_text(item.rationale)
        item.suggested_experiment = _clean_text(item.suggested_experiment)
        item.expected_benefits = _clean_text(item.expected_benefits)
        item.limitations = _clean_text(item.limitations)
        item.supporting_citations = _filter_citations(item.supporting_citations, max_idx)

    recs.future_research_questions = [_clean_text(q) for q in recs.future_research_questions[:5]]

    kf = report.key_findings_and_best_approaches
    kf.summary = _clean_text(kf.summary)
    for app in kf.effective_approaches:
        app.name = _clean_text(app.name)
        app.description = _clean_text(app.description)
        app.best_use_case = _clean_text(app.best_use_case)
        app.trade_offs = _clean_text(app.trade_offs)
        app.citations = _filter_citations(app.citations, max_idx)
        app.evidence_status = "Source-supported" if app.citations else "Requires verification"
    kf.evidence_based_suggestions = [_clean_text(s) for s in kf.evidence_based_suggestions]

    return report, sanitized_count


def render_markdown_report(
    topic: str,
    report: StructuredReport,
    sources: list[AcademicSource],
    references: list[ReferenceItem],
) -> str:
    """Render a full Markdown report combining all sections and verified APA references."""
    lines: list[str] = [f"# {topic}", "", "## Research Overview", report.overview.strip(), ""]

    if sources:
        lines.append("## Retrieved Academic Papers & Theses")
        for src in sources:
            authors = ", ".join(src.authors[:4]) + (" et al." if len(src.authors) > 4 else "")
            meta_parts = [src.publication_type]
            if src.year:
                meta_parts.append(str(src.year))
            if src.venue:
                meta_parts.append(src.venue)
            if src.citation_count is not None:
                meta_parts.append(f"{src.citation_count} citations")
            link = f"https://doi.org/{src.doi}" if src.doi else (src.url or "")
            lines.append(
                f"- **[{src.index}] {src.title}** ({' · '.join(meta_parts)})"
                + (f" — {authors}" if authors else "")
                + (f" — {link}" if link else "")
            )
        lines.append("")

    gap = report.research_gap_analysis
    lines.extend(["## Research Gap Analysis", f"*{gap.scope_note}*", ""])
    gap_sections = [
        ("Problems Addressed by Existing Research", gap.problems_addressed),
        ("Limitations of Existing Approaches", gap.limitations_of_existing_approaches),
        ("Topics Receiving Less Attention", gap.less_explored_topics),
        ("Potential Areas for Improvement", gap.improvement_areas),
        ("Opportunities for New Research", gap.research_opportunities),
    ]
    for heading, items in gap_sections:
        if items:
            lines.append(f"### {heading}")
            for pt in items:
                cites = " " + " ".join(f"[{c}]" for c in pt.citations) if pt.citations else ""
                lines.append(f"- **[{pt.evidence_type}]** {pt.text}{cites}")
            lines.append("")

    recs = report.ai_recommendations
    lines.append("## AI Research Recommendations")
    for idx, rec in enumerate(recs.directions, start=1):
        cites = " " + " ".join(f"[{c}]" for c in rec.supporting_citations) if rec.supporting_citations else ""
        lines.extend([
            f"### {idx}. {rec.title}{cites}",
            f"- **Approach:** {rec.approach}",
            f"- **Why it matters:** {rec.rationale}",
            f"- **Technologies & algorithms:** {', '.join(rec.technologies_and_algorithms) or 'Not specified'}",
            f"- **Potential datasets:** {', '.join(rec.potential_datasets) or 'Requires domain dataset selection'}",
            f"- **Suggested experiment:** {rec.suggested_experiment}",
            f"- **Expected benefits:** {rec.expected_benefits}",
            f"- **Limitations:** {rec.limitations}",
            "",
        ])

    if recs.future_research_questions:
        lines.append("### Future Research Questions")
        for i, q in enumerate(recs.future_research_questions, start=1):
            lines.append(f"{i}. {q}")
        lines.append("")

    kf = report.key_findings_and_best_approaches
    lines.extend(["## Key Findings and Best Approaches", kf.summary.strip(), ""])
    for app in kf.effective_approaches:
        cites = " " + " ".join(f"[{c}]" for c in app.citations) if app.citations else ""
        lines.append(
            f"- **{app.name}** ({app.evidence_status}){cites}: {app.description} "
            f"*Best for:* {app.best_use_case}. *Trade-offs:* {app.trade_offs}"
        )
    if kf.evidence_based_suggestions:
        lines.extend(["", "### Evidence-Based Suggestions for Stronger Results"])
        for sug in kf.evidence_based_suggestions:
            lines.append(f"- {sug}")
    lines.append("")

    lines.append("## References (APA)")
    if references:
        for ref in references:
            lines.append(f"[{ref.index}] {ref.apa}")
    else:
        lines.append("No verified academic references were retrieved for this query.")

    return "\n".join(lines).strip()


def run_gemini_structured_analysis(
    client: genai.Client,
    primary_model: str,
    topic: str,
    depth: str,
    discovery: DiscoveryResult,
    sanitize_fn: Callable[[str], str],
) -> tuple[StructuredReport, str, list[str], int]:
    """Run Gemini structured analysis with fast 503/404 model fallback."""
    prompt = _build_analysis_prompt(topic, depth, discovery)
    models_to_try = candidate_models(primary_model)
    attempted_models: list[str] = []
    last_exc: Exception | None = None

    for candidate in models_to_try:
        attempted_models.append(candidate)
        try:
            response = client.models.generate_content(
                model=candidate,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=StructuredReport,
                    temperature=0.3,
                ),
            )
            raw_text = getattr(response, "text", None)
            if not raw_text or not raw_text.strip():
                raise ValueError("Gemini returned an empty structured response.")
            parsed = StructuredReport.model_validate_json(raw_text)
            verified, sanitized_count = verify_and_normalize_report(parsed, len(discovery.sources))
            return verified, candidate, attempted_models, sanitized_count
        except genai_errors.APIError as exc:
            last_exc = exc
            print(
                f"Gemini APIError on model {candidate}: "
                f"code={exc.code}, status={exc.status}, message={sanitize_fn(exc.message or str(exc))}"
            )
            if exc.code in (404, 503):
                continue
            raise
        except Exception as exc:
            last_exc = exc
            print(
                f"Gemini structured analysis failed on model {candidate}: "
                f"{type(exc).__name__}: {sanitize_fn(str(exc))}"
            )
            # Retry with next model if schema/output parsing hit a transient model quirk
            if candidate != models_to_try[-1]:
                continue
            raise

    if last_exc is not None:
        raise last_exc
    raise RuntimeError("No Gemini model succeeded.")


def build_reference_items(sources: list[AcademicSource]) -> list[ReferenceItem]:
    return [
        ReferenceItem(
            index=src.index,
            apa=src.apa_citation,
            title=src.title,
            publication_type=src.publication_type,
            doi=src.doi,
            url=(f"https://doi.org/{src.doi}" if src.doi else src.url),
        )
        for src in sources
    ]


def timed_stage(agent: str, fn: Callable[[], object]) -> tuple[object, PipelineStage]:
    t0 = time.time()
    result = fn()
    elapsed_ms = int((time.time() - t0) * 1000)
    return result, PipelineStage(agent=agent, status="completed", detail="", duration_ms=elapsed_ms)
