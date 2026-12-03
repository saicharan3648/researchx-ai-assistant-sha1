from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from html import unescape
import os
import re
from typing import Any

from pydantic import BaseModel, Field
import requests

USER_AGENT = "RESEARCHX/2.0 (mailto:researchx@example.com)"
REQUEST_TIMEOUT_SECONDS = 12


class AcademicSource(BaseModel):
    index: int = 0
    title: str
    authors: list[str] = Field(default_factory=list)
    year: int | None = None
    venue: str | None = None
    publication_type: str
    raw_type: str | None = None
    abstract: str | None = None
    doi: str | None = None
    url: str | None = None
    pdf_url: str | None = None
    citation_count: int | None = None
    source_database: str
    apa_citation: str = ""


class DiscoveryResult(BaseModel):
    sources: list[AcademicSource] = Field(default_factory=list)
    total_sources: int = 0
    papers_count: int = 0
    theses_count: int = 0
    sources_status: dict[str, str] = Field(default_factory=dict)


def _normalize_doi(raw_doi: str | None) -> str | None:
    if not raw_doi:
        return None
    cleaned = raw_doi.strip()
    for prefix in ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "http://dx.doi.org/", "doi:"):
        if cleaned.lower().startswith(prefix):
            cleaned = cleaned[len(prefix):].strip()
    return cleaned or None


def _doi_url(doi: str | None) -> str | None:
    return f"https://doi.org/{doi}" if doi else None


def _normalize_title_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", title.lower())


def _clean_whitespace(text: str | None) -> str | None:
    if not text:
        return None
    collapsed = re.sub(r"\s+", " ", text).strip()
    return collapsed or None


def _strip_jats_xml(raw_abstract: str | None) -> str | None:
    if not raw_abstract:
        return None
    without_tags = re.sub(r"<[^>]+>", " ", raw_abstract)
    cleaned = _clean_whitespace(unescape(without_tags))
    if not cleaned:
        return None
    return re.sub(r"\s+([.,;:!?])", r"\1", cleaned)


def _reconstruct_openalex_abstract(inverted_index: dict[str, list[int]] | None) -> str | None:
    if not inverted_index or not isinstance(inverted_index, dict):
        return None
    max_pos = -1
    for positions in inverted_index.values():
        if positions:
            max_pos = max(max_pos, max(positions))
    if max_pos < 0 or max_pos > 5000:
        return None
    words = [""] * (max_pos + 1)
    for token, positions in inverted_index.items():
        for pos in positions:
            if 0 <= pos <= max_pos:
                words[pos] = token
    return _clean_whitespace(" ".join(w for w in words if w))


def _classify_publication_type(raw_type: str | None, source_type: str | None = None, venue: str | None = None) -> str:
    """Strictly classify publication types without mislabeling ordinary papers as theses."""
    rt = (raw_type or "").strip().lower()
    st = (source_type or "").strip().lower()
    v = (venue or "").strip().lower()

    if rt in ("dissertation", "thesis"):
        return "Thesis / Dissertation"
    if rt in ("preprint", "posted-content"):
        return "Preprint"
    if rt in ("proceedings-article", "conference-paper", "conference"):
        return "Conference Paper"
    if rt in ("book-chapter", "book", "monograph", "reference-book", "edited-book"):
        return "Book / Chapter"
    if rt in ("review", "review-article"):
        return "Review Paper"
    if rt in ("journal-article", "article"):
        if st == "conference" or "proceedings" in v:
            return "Conference Paper"
        if st == "repository" and any(repo in v for repo in ("arxiv", "biorxiv", "medrxiv", "ssrn", "zenodo", "preprint")):
            return "Preprint"
        if st == "journal" or rt == "journal-article":
            return "Journal Paper"
        return "Academic Paper"
    if rt == "report":
        return "Technical Report"
    return "Academic Publication"


def _format_apa_author(name: str) -> str:
    parts = [p for p in name.strip().split() if p]
    if not parts:
        return ""
    if "," in name:
        return name.strip()
    if len(parts) == 1:
        return parts[0]
    surname = parts[-1]
    initials = " ".join(f"{p[0].upper()}." for p in parts[:-1] if p[0].isalpha())
    return f"{surname}, {initials}" if initials else surname


def format_apa_citation(source: AcademicSource) -> str:
    """Deterministically generate an APA 7th-style citation from verified metadata only."""
    formatted_authors = [_format_apa_author(a) for a in source.authors if a.strip()]
    if not formatted_authors:
        author_part = "Unknown author"
    elif len(formatted_authors) == 1:
        author_part = formatted_authors[0]
    elif len(formatted_authors) <= 20:
        author_part = ", ".join(formatted_authors[:-1]) + f", & {formatted_authors[-1]}"
    else:
        author_part = ", ".join(formatted_authors[:19]) + f", ... {formatted_authors[-1]}"

    year_part = f"({source.year})" if source.year else "(n.d.)"
    title_part = source.title.rstrip(".")
    if source.publication_type == "Thesis / Dissertation":
        title_part = f"{title_part} [Doctoral dissertation or thesis]"

    parts = [f"{author_part} {year_part}.", f"{title_part}."]
    if source.venue:
        parts.append(f"{source.venue.rstrip('.')}.")

    link = _doi_url(source.doi) or source.url
    if link:
        parts.append(link)
    return " ".join(parts)


def _fetch_openalex(query: str, per_page: int, filter_expr: str | None = None, label: str = "OpenAlex") -> tuple[list[AcademicSource], str]:
    params: dict[str, Any] = {
        "search": query,
        "per-page": per_page,
        "select": "id,doi,title,publication_year,type,authorships,primary_location,cited_by_count,abstract_inverted_index,open_access",
    }
    if filter_expr:
        params["filter"] = filter_expr

    try:
        resp = requests.get(
            "https://api.openalex.org/works",
            params=params,
            headers={"User-Agent": USER_AGENT},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        if resp.status_code != 200:
            return [], f"{label}: HTTP {resp.status_code}"
        items = resp.json().get("results") or []
        results: list[AcademicSource] = []
        for item in items:
            title = _clean_whitespace(item.get("title"))
            if not title:
                continue
            primary_loc = item.get("primary_location") or {}
            source_obj = primary_loc.get("source") or {}
            venue = _clean_whitespace(source_obj.get("display_name"))
            source_type = source_obj.get("type")
            raw_type = item.get("type")
            doi = _normalize_doi(item.get("doi"))
            oa_url = (item.get("open_access") or {}).get("oa_url")
            landing_url = primary_loc.get("landing_page_url")
            url = landing_url or _doi_url(doi) or oa_url or item.get("id")
            pdf_url = primary_loc.get("pdf_url") or (oa_url if oa_url and ".pdf" in oa_url.lower() else None)
            authors = [
                a.get("author", {}).get("display_name", "").strip()
                for a in (item.get("authorships") or [])
                if a.get("author", {}).get("display_name")
            ]
            abstract = _reconstruct_openalex_abstract(item.get("abstract_inverted_index"))
            results.append(
                AcademicSource(
                    title=title,
                    authors=authors,
                    year=item.get("publication_year"),
                    venue=venue,
                    publication_type=_classify_publication_type(raw_type, source_type, venue),
                    raw_type=raw_type,
                    abstract=abstract,
                    doi=doi,
                    url=url,
                    pdf_url=pdf_url,
                    citation_count=item.get("cited_by_count"),
                    source_database="OpenAlex",
                )
            )
        return results, f"ok ({len(results)} retrieved)"
    except Exception as exc:
        return [], f"error ({type(exc).__name__})"


def _extract_crossref_year(item: dict[str, Any]) -> int | None:
    for key in ("published-print", "published-online", "issued", "created"):
        parts = (item.get(key) or {}).get("date-parts") or []
        if parts and parts[0] and isinstance(parts[0][0], int):
            return parts[0][0]
    return None


def _fetch_crossref(query: str, rows: int, filter_expr: str | None = None, label: str = "Crossref") -> tuple[list[AcademicSource], str]:
    params: dict[str, Any] = {"query": query, "rows": rows}
    if filter_expr:
        params["filter"] = filter_expr

    try:
        resp = requests.get(
            "https://api.crossref.org/works",
            params=params,
            headers={"User-Agent": USER_AGENT},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        if resp.status_code != 200:
            return [], f"{label}: HTTP {resp.status_code}"
        items = (resp.json().get("message") or {}).get("items") or []
        results: list[AcademicSource] = []
        for item in items:
            raw_titles = item.get("title") or []
            title = _clean_whitespace(raw_titles[0] if raw_titles else None)
            if not title:
                continue
            doi = _normalize_doi(item.get("DOI"))
            containers = item.get("container-title") or []
            venue = _clean_whitespace(containers[0] if containers else None)
            if not venue and item.get("publisher"):
                venue = _clean_whitespace(item.get("publisher"))
            raw_type = item.get("type")
            authors = []
            for author in item.get("author") or []:
                full_name = f"{author.get('given', '')} {author.get('family', '')}".strip()
                if full_name:
                    authors.append(full_name)
                elif author.get("name"):
                    authors.append(str(author["name"]).strip())
            url = item.get("URL") or _doi_url(doi)
            results.append(
                AcademicSource(
                    title=title,
                    authors=authors,
                    year=_extract_crossref_year(item),
                    venue=venue,
                    publication_type=_classify_publication_type(raw_type, None, venue),
                    raw_type=raw_type,
                    abstract=_strip_jats_xml(item.get("abstract")),
                    doi=doi,
                    url=url,
                    citation_count=item.get("is-referenced-by-count"),
                    source_database="Crossref",
                )
            )
        return results, f"ok ({len(results)} retrieved)"
    except Exception as exc:
        return [], f"error ({type(exc).__name__})"


def _fetch_semantic_scholar(query: str, limit: int) -> tuple[list[AcademicSource], str]:
    headers = {"User-Agent": USER_AGENT}
    s2_key = (os.getenv("SEMANTIC_SCHOLAR_API_KEY") or "").strip()
    if s2_key:
        headers["x-api-key"] = s2_key

    try:
        resp = requests.get(
            "https://api.semanticscholar.org/graph/v1/paper/search",
            params={
                "query": query,
                "limit": limit,
                "fields": "title,authors,year,venue,publicationVenue,abstract,externalIds,url,citationCount,publicationTypes,openAccessPdf",
            },
            headers=headers,
            timeout=8,
        )
        if resp.status_code == 429:
            return [], "rate-limited (429), skipped"
        if resp.status_code != 200:
            return [], f"HTTP {resp.status_code}, skipped"
        items = resp.json().get("data") or []
        results: list[AcademicSource] = []
        for item in items:
            title = _clean_whitespace(item.get("title"))
            if not title:
                continue
            pub_types = item.get("publicationTypes") or []
            raw_type = pub_types[0] if pub_types else None
            venue_obj = item.get("publicationVenue") or {}
            venue = _clean_whitespace(venue_obj.get("name") or item.get("venue"))
            venue_type = venue_obj.get("type")
            if raw_type == "JournalArticle":
                pub_label = "Journal Paper"
            elif raw_type == "Conference":
                pub_label = "Conference Paper"
            elif raw_type == "Review":
                pub_label = "Review Paper"
            else:
                pub_label = _classify_publication_type(raw_type, venue_type, venue)
            doi = _normalize_doi((item.get("externalIds") or {}).get("DOI"))
            pdf_url = (item.get("openAccessPdf") or {}).get("url")
            authors = [a.get("name", "").strip() for a in (item.get("authors") or []) if a.get("name")]
            results.append(
                AcademicSource(
                    title=title,
                    authors=authors,
                    year=item.get("year"),
                    venue=venue,
                    publication_type=pub_label,
                    raw_type=raw_type,
                    abstract=_clean_whitespace(item.get("abstract")),
                    doi=doi,
                    url=item.get("url") or _doi_url(doi),
                    pdf_url=pdf_url,
                    citation_count=item.get("citationCount"),
                    source_database="Semantic Scholar",
                )
            )
        return results, f"ok ({len(results)} retrieved)"
    except Exception as exc:
        return [], f"unavailable ({type(exc).__name__}), skipped"


def _merge_sources(existing: AcademicSource, incoming: AcademicSource) -> AcademicSource:
    """Merge duplicate records across databases, preferring richer verified metadata."""
    databases = [db.strip() for db in existing.source_database.split("+")]
    if incoming.source_database not in databases:
        databases.append(incoming.source_database)

    best_abstract = existing.abstract
    if incoming.abstract and (not best_abstract or len(incoming.abstract) > len(best_abstract)):
        best_abstract = incoming.abstract

    best_type = existing.publication_type
    if best_type == "Academic Publication" and incoming.publication_type != "Academic Publication":
        best_type = incoming.publication_type

    best_citations = existing.citation_count
    if incoming.citation_count is not None:
        best_citations = max(best_citations or 0, incoming.citation_count)

    return AcademicSource(
        title=existing.title if len(existing.title) >= len(incoming.title) else incoming.title,
        authors=existing.authors or incoming.authors,
        year=existing.year or incoming.year,
        venue=existing.venue or incoming.venue,
        publication_type=best_type,
        raw_type=existing.raw_type or incoming.raw_type,
        abstract=best_abstract,
        doi=existing.doi or incoming.doi,
        url=existing.url or incoming.url,
        pdf_url=existing.pdf_url or incoming.pdf_url,
        citation_count=best_citations,
        source_database=" + ".join(databases),
    )


def _score_source(source: AcademicSource, query_tokens: set[str]) -> float:
    title_tokens = set(re.findall(r"[a-z0-9]{3,}", source.title.lower()))
    abstract_tokens = set(re.findall(r"[a-z0-9]{3,}", (source.abstract or "").lower()))
    overlap = len(query_tokens & title_tokens) * 3.0 + len(query_tokens & abstract_tokens) * 1.0
    if source.abstract:
        overlap += 2.5
    if source.doi:
        overlap += 1.0
    if source.citation_count:
        overlap += min(source.citation_count, 200) / 50.0
    if source.year and source.year >= 2021:
        overlap += 1.0
    return overlap


def discover_academic_sources(topic: str, depth: str = "standard") -> DiscoveryResult:
    """Query OpenAlex, Crossref, and optionally Semantic Scholar in parallel for papers & theses."""
    limits = {"quick": 6, "standard": 10, "deep": 14}
    target_total = limits.get(depth, 10)
    thesis_quota = 2 if depth == "quick" else 3

    with ThreadPoolExecutor(max_workers=4) as executor:
        fut_oa_papers = executor.submit(
            _fetch_openalex,
            topic,
            max(8, target_total),
            "type:article|preprint|review|book-chapter",
            "OpenAlex (Papers)",
        )
        fut_oa_theses = executor.submit(
            _fetch_openalex,
            topic,
            5,
            "type:dissertation",
            "OpenAlex (Theses)",
        )
        fut_crossref = executor.submit(
            _fetch_crossref,
            topic,
            max(6, target_total - 2),
            None,
            "Crossref",
        )
        fut_s2 = executor.submit(_fetch_semantic_scholar, topic, 6)

        oa_papers, oa_papers_status = fut_oa_papers.result()
        oa_theses, oa_theses_status = fut_oa_theses.result()
        cr_items, cr_status = fut_crossref.result()
        s2_items, s2_status = fut_s2.result()

    merged: list[AcademicSource] = []
    doi_index: dict[str, int] = {}
    title_index: dict[str, int] = {}

    for item in [*oa_papers, *oa_theses, *cr_items, *s2_items]:
        tkey = _normalize_title_key(item.title)
        if not tkey:
            continue
        match_idx: int | None = None
        if item.doi and item.doi.lower() in doi_index:
            match_idx = doi_index[item.doi.lower()]
        elif tkey in title_index:
            match_idx = title_index[tkey]

        if match_idx is not None:
            merged[match_idx] = _merge_sources(merged[match_idx], item)
            if merged[match_idx].doi:
                doi_index[merged[match_idx].doi.lower()] = match_idx
            title_index[_normalize_title_key(merged[match_idx].title)] = match_idx
        else:
            idx = len(merged)
            merged.append(item)
            if item.doi:
                doi_index[item.doi.lower()] = idx
            title_index[tkey] = idx

    query_tokens = set(re.findall(r"[a-z0-9]{3,}", topic.lower()))
    theses = [s for s in merged if s.publication_type == "Thesis / Dissertation"]
    non_theses = [s for s in merged if s.publication_type != "Thesis / Dissertation"]

    theses.sort(key=lambda s: _score_source(s, query_tokens), reverse=True)
    non_theses.sort(key=lambda s: _score_source(s, query_tokens), reverse=True)

    selected_theses = theses[:thesis_quota]
    remaining_slots = max(0, target_total - len(selected_theses))
    selected = non_theses[:remaining_slots] + selected_theses
    if len(selected) < target_total:
        extra_theses = theses[len(selected_theses) : len(selected_theses) + (target_total - len(selected))]
        selected.extend(extra_theses)

    selected.sort(key=lambda s: _score_source(s, query_tokens), reverse=True)
    for idx, src in enumerate(selected, start=1):
        src.index = idx
        src.apa_citation = format_apa_citation(src)

    theses_count = sum(1 for s in selected if s.publication_type == "Thesis / Dissertation")
    papers_count = len(selected) - theses_count

    return DiscoveryResult(
        sources=selected,
        total_sources=len(selected),
        papers_count=papers_count,
        theses_count=theses_count,
        sources_status={
            "OpenAlex (Papers)": oa_papers_status,
            "OpenAlex (Theses)": oa_theses_status,
            "Crossref": cr_status,
            "Semantic Scholar": s2_status,
        },
    )
