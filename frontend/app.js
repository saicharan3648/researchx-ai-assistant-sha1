const topicInput = document.getElementById("topic");
const depthInput = document.getElementById("depth");
const researchBtn = document.getElementById("researchBtn");
const copyBtn = document.getElementById("copyBtn");
const copyRefsBtn = document.getElementById("copyRefsBtn");
const loadingBanner = document.getElementById("loadingBanner");
const errorBox = document.getElementById("errorBox");
const resultSection = document.getElementById("resultSection");
const answerBox = document.getElementById("answer");
const resultTopic = document.getElementById("resultTopic");
const resultMeta = document.getElementById("resultMeta");
const apiStatusText = document.getElementById("apiStatusText");

const discoveryStrip = document.getElementById("discoveryStrip");
const pipelineStrip = document.getElementById("pipelineStrip");
const overviewContent = document.getElementById("overviewContent");
const keyFindingsContainer = document.getElementById("keyFindingsContainer");
const papersContainer = document.getElementById("papersContainer");
const gapsContainer = document.getElementById("gapsContainer");
const recommendationsContainer = document.getElementById("recommendationsContainer");
const referencesContainer = document.getElementById("referencesContainer");
const papersTabCount = document.getElementById("papersTabCount");
const refsTabCount = document.getElementById("refsTabCount");

let latestResponse = null;
let currentPaperFilter = "all";

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function safeExternalUrl(url) {
  if (!url) return "";
  const trimmed = String(url).trim();
  if (/^https?:\/\//i.test(trimmed)) return trimmed;
  return "";
}

function showError(message) {
  errorBox.textContent = message;
  errorBox.classList.remove("hidden");
}

function extractErrorDetail(data, rawText, statusCode) {
  if (data && typeof data.detail === "string" && data.detail.trim()) {
    return data.detail;
  }
  if (data && Array.isArray(data.detail) && data.detail.length > 0) {
    return data.detail.map((item) => item?.msg || JSON.stringify(item)).join("; ");
  }
  if (data && typeof data.message === "string" && data.message.trim()) {
    return data.message;
  }
  if (rawText && rawText.trim()) {
    return rawText.trim();
  }
  return `The research request failed (HTTP ${statusCode}).`;
}

function formatInlineTokens(escapedText) {
  let html = escapedText.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
  html = html.replace(/\[Requires verification\]/gi, '<span class="verify-pill">Requires verification</span>');
  html = html.replace(/\[(\d+(?:\s*,\s*\d+)*)\]/g, (_, group) =>
    group
      .split(",")
      .map((part) => part.trim())
      .filter(Boolean)
      .map((num) => `<button type="button" class="cite-chip" data-cite-index="${num}">[${num}]</button>`)
      .join(" ")
  );
  return html;
}

function formatRichProse(rawText) {
  const lines = String(rawText || "").split(/\r?\n/);
  const parts = [];
  let inList = false;

  const closeList = () => {
    if (inList) {
      parts.push("</ul>");
      inList = false;
    }
  };

  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (!line) {
      closeList();
      continue;
    }
    const escaped = escapeHtml(line);
    if (line.startsWith("### ")) {
      closeList();
      parts.push(`<h4>${formatInlineTokens(escapeHtml(line.slice(4)))}</h4>`);
    } else if (line.startsWith("## ") || line.startsWith("# ")) {
      closeList();
      const title = line.replace(/^#{1,3}\s+/, "");
      parts.push(`<h3>${formatInlineTokens(escapeHtml(title))}</h3>`);
    } else if (/^[-*]\s+/.test(line)) {
      if (!inList) {
        parts.push("<ul>");
        inList = true;
      }
      parts.push(`<li>${formatInlineTokens(escapeHtml(line.replace(/^[-*]\s+/, "")))}</li>`);
    } else {
      closeList();
      parts.push(`<p>${formatInlineTokens(escaped)}</p>`);
    }
  }
  closeList();
  return parts.join("") || "<p>No overview returned.</p>";
}

function renderCiteChips(citations) {
  if (!Array.isArray(citations) || citations.length === 0) return "";
  return citations
    .map((num) => `<button type="button" class="cite-chip" data-cite-index="${Number(num)}">[${Number(num)}]</button>`)
    .join("");
}

function getTypeBadgeClass(pubType) {
  const t = String(pubType || "").toLowerCase();
  if (t.includes("thesis") || t.includes("dissertation")) return "type-thesis";
  if (t.includes("journal") || t.includes("review")) return "type-journal";
  if (t.includes("conference")) return "type-conference";
  if (t.includes("preprint")) return "type-preprint";
  return "type-other";
}

function activateTab(tabName) {
  document.querySelectorAll("#reportTabs .tab-btn").forEach((btn) => {
    const active = btn.dataset.tab === tabName;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", active ? "true" : "false");
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    panel.classList.toggle("hidden", panel.id !== `tab-${tabName}`);
  });
}

function jumpToReference(refIndex) {
  activateTab("references");
  const target = document.getElementById(`ref-item-${refIndex}`);
  if (target) {
    target.scrollIntoView({behavior: "smooth", block: "center"});
    target.classList.add("highlighted");
    setTimeout(() => target.classList.remove("highlighted"), 1800);
  }
}

function renderSummaryStrips(data) {
  const summary = data.discovery_summary || {};
  const queried = summary.sources_queried || {};
  const dbBadges = Object.entries(queried)
    .map(([name, status]) => `<span class="summary-pill">${escapeHtml(name)}: ${escapeHtml(status)}</span>`)
    .join("");

  discoveryStrip.innerHTML = `
    <span class="summary-pill accent">${summary.total_sources || 0} verified sources</span>
    <span class="summary-pill">${summary.papers_count || 0} academic papers</span>
    <span class="summary-pill">${summary.theses_count || 0} theses / dissertations</span>
    ${dbBadges}
  `;

  const stages = data.pipeline_stages || [];
  pipelineStrip.innerHTML = stages
    .map(
      (st) =>
        `<span class="pipeline-pill"><strong>${escapeHtml(st.agent)}:</strong> ${escapeHtml(st.detail)} (${(
          Number(st.duration_ms || 0) / 1000
        ).toFixed(2)}s)</span>`
    )
    .join("");
}

function renderOverviewAndFindings(report) {
  overviewContent.innerHTML = formatRichProse(report.overview);

  const kf = report.key_findings_and_best_approaches || {};
  const approaches = Array.isArray(kf.effective_approaches) ? kf.effective_approaches : [];
  const suggestions = Array.isArray(kf.evidence_based_suggestions) ? kf.evidence_based_suggestions : [];

  const approachesHtml = approaches
    .map((item) => {
      const badgeClass = item.evidence_status === "Source-supported" ? "badge-supported" : "badge-verify";
      return `
        <div class="point-item">
          <div class="point-meta">
            <strong>${escapeHtml(item.name)}</strong>
            <span class="evidence-badge ${badgeClass}">${escapeHtml(item.evidence_status)}</span>
            ${renderCiteChips(item.citations)}
          </div>
          <div>${formatInlineTokens(escapeHtml(item.description))}</div>
          <div class="paper-meta" style="margin-top:8px;margin-bottom:0">
            <strong>Best use case:</strong> ${formatInlineTokens(escapeHtml(item.best_use_case))}<br/>
            <strong>Trade-offs:</strong> ${formatInlineTokens(escapeHtml(item.trade_offs))}
          </div>
        </div>
      `;
    })
    .join("");

  const suggestionsHtml = suggestions.length
    ? `<div class="section-card">
         <h4>Evidence-Based Suggestions for Better Research Results</h4>
         <ul class="question-list">${suggestions
           .map((s) => `<li>${formatInlineTokens(escapeHtml(s))}</li>`)
           .join("")}</ul>
       </div>`
    : "";

  keyFindingsContainer.innerHTML = `
    <div class="section-card">
      <div class="eyebrow" style="margin-bottom:6px">BEST RESEARCH RESULTS</div>
      <h3>Key Findings and Best Approaches</h3>
      <div class="rich-answer" style="padding:0;border:0;background:transparent">${formatRichProse(kf.summary)}</div>
      <div class="point-list">${approachesHtml || '<div class="point-item">No approaches synthesized.</div>'}</div>
    </div>
    ${suggestionsHtml}
  `;
}

function matchesPaperFilter(paper, filter) {
  const pubType = String(paper.publication_type || "").toLowerCase();
  if (filter === "all") return true;
  if (filter === "theses") return pubType.includes("thesis") || pubType.includes("dissertation");
  if (filter === "preprints") return pubType.includes("preprint");
  return !pubType.includes("thesis") && !pubType.includes("dissertation") && !pubType.includes("preprint");
}

function renderPapers(papers) {
  const list = (papers || []).filter((p) => matchesPaperFilter(p, currentPaperFilter));
  if (!list.length) {
    papersContainer.innerHTML = `
      <div class="section-card">
        <p style="margin:0;color:var(--muted);font-size:13px">No retrieved publications match this filter.</p>
      </div>
    `;
    return;
  }

  papersContainer.innerHTML = list
    .map((p) => {
      const authors = Array.isArray(p.authors) && p.authors.length
        ? escapeHtml(p.authors.slice(0, 6).join(", ") + (p.authors.length > 6 ? " et al." : ""))
        : "Authors not listed in source metadata";
      const year = p.year ? escapeHtml(p.year) : "n.d.";
      const venue = p.venue ? escapeHtml(p.venue) : "Venue not listed";
      const cites = p.citation_count !== null && p.citation_count !== undefined
        ? `${escapeHtml(p.citation_count)} citations`
        : "Citation count unavailable";
      const sourceUrl = safeExternalUrl(p.url);
      const pdfUrl = safeExternalUrl(p.pdf_url);
      const doiUrl = p.doi ? `https://doi.org/${encodeURIComponent(p.doi).replace(/%2F/gi, "/")}` : "";
      const openLink = sourceUrl || doiUrl;

      return `
        <article class="paper-card">
          <div class="paper-top">
            <div class="paper-badges">
              <span class="ref-num">[${Number(p.index)}]</span>
              <span class="type-badge ${getTypeBadgeClass(p.publication_type)}">${escapeHtml(p.publication_type)}</span>
              <span class="db-badge">${escapeHtml(p.source_database)}</span>
            </div>
            ${p.doi ? `<span class="doi-text">DOI: ${escapeHtml(p.doi)}</span>` : ""}
          </div>
          <h3 class="paper-title">
            ${openLink ? `<a href="${escapeHtml(openLink)}" target="_blank" rel="noopener noreferrer">${escapeHtml(p.title)}</a>` : escapeHtml(p.title)}
          </h3>
          <div class="paper-meta">
            <strong>Authors:</strong> ${authors}<br/>
            <strong>Published:</strong> ${year} · <strong>Venue / Repository:</strong> ${venue} · <strong>Citations:</strong> ${cites}
          </div>
          ${
            p.abstract
              ? `<div class="paper-abstract">${escapeHtml(p.abstract)}</div>`
              : `<div class="paper-abstract muted-abs">Abstract not provided by source metadata.</div>`
          }
          <div class="paper-actions">
            ${openLink ? `<a class="secondary-btn" href="${escapeHtml(openLink)}" target="_blank" rel="noopener noreferrer">Open original source ↗</a>` : ""}
            ${pdfUrl ? `<a class="secondary-btn" href="${escapeHtml(pdfUrl)}" target="_blank" rel="noopener noreferrer">Open PDF ↗</a>` : ""}
            <button type="button" class="secondary-btn copy-apa-single" data-apa-index="${Number(p.index)}">Copy APA</button>
          </div>
        </article>
      `;
    })
    .join("");
}

function renderGapBucket(title, items) {
  if (!Array.isArray(items) || !items.length) return "";
  const rows = items
    .map((pt) => {
      const isSupported = pt.evidence_type === "Source-supported";
      const badgeClass = isSupported ? "badge-supported" : "badge-hypothesis";
      return `
        <div class="point-item">
          <div class="point-meta">
            <span class="evidence-badge ${badgeClass}">${escapeHtml(pt.evidence_type)}</span>
            ${renderCiteChips(pt.citations)}
          </div>
          <div>${formatInlineTokens(escapeHtml(pt.text))}</div>
        </div>
      `;
    })
    .join("");

  return `
    <div class="section-card">
      <h4>${escapeHtml(title)}</h4>
      <div class="point-list">${rows}</div>
    </div>
  `;
}

function renderGapAnalysis(gap) {
  gapsContainer.innerHTML = `
    <div class="scope-banner">
      <strong>Scope &amp; Evidence Standard:</strong> ${formatInlineTokens(escapeHtml(gap.scope_note || ""))}
    </div>
    ${renderGapBucket("Problems Addressed by Existing Research", gap.problems_addressed)}
    ${renderGapBucket("Limitations of Existing Approaches", gap.limitations_of_existing_approaches)}
    ${renderGapBucket("Topics Receiving Less Attention", gap.less_explored_topics)}
    ${renderGapBucket("Potential Areas for Improvement", gap.improvement_areas)}
    ${renderGapBucket("Opportunities for New Research", gap.research_opportunities)}
  `;
}

function renderRecommendations(recs) {
  const directions = Array.isArray(recs.directions) ? recs.directions : [];
  const questions = Array.isArray(recs.future_research_questions) ? recs.future_research_questions : [];

  const directionCards = directions
    .map((rec, idx) => {
      const techs = (rec.technologies_and_algorithms || [])
        .map((t) => `<span class="chip">${escapeHtml(t)}</span>`)
        .join("");
      const datasets = (rec.potential_datasets || [])
        .map((d) => `<span class="chip">${formatInlineTokens(escapeHtml(d))}</span>`)
        .join("");
      return `
        <article class="rec-card">
          <div class="point-meta">
            <span class="ref-num">Direction ${idx + 1}</span>
            ${renderCiteChips(rec.supporting_citations)}
          </div>
          <h3>${escapeHtml(rec.title)}</h3>
          <p style="margin:0 0 10px;font-size:13px;line-height:1.65;color:#d6e1f1">${formatInlineTokens(escapeHtml(rec.approach))}</p>
          <div class="rec-grid">
            <div class="rec-box"><strong>Why This Is Useful</strong>${formatInlineTokens(escapeHtml(rec.rationale))}</div>
            <div class="rec-box"><strong>Suggested Experiment</strong>${formatInlineTokens(escapeHtml(rec.suggested_experiment))}</div>
            <div class="rec-box"><strong>Expected Benefits</strong>${formatInlineTokens(escapeHtml(rec.expected_benefits))}</div>
            <div class="rec-box"><strong>Limitations &amp; Risks</strong>${formatInlineTokens(escapeHtml(rec.limitations))}</div>
          </div>
          <div class="rec-grid" style="margin-top:10px">
            <div class="rec-box"><strong>Technologies &amp; Algorithms</strong><div class="chip-row">${techs || '<span class="chip">Not specified</span>'}</div></div>
            <div class="rec-box"><strong>Potential Datasets</strong><div class="chip-row">${datasets || '<span class="chip">Requires domain dataset selection</span>'}</div></div>
          </div>
        </article>
      `;
    })
    .join("");

  const questionsCard = `
    <div class="section-card">
      <div class="eyebrow" style="margin-bottom:6px">NEXT STEPS</div>
      <h3>Future Research Questions</h3>
      <ol class="question-list">
        ${questions.map((q) => `<li>${formatInlineTokens(escapeHtml(q))}</li>`).join("")}
      </ol>
    </div>
  `;

  recommendationsContainer.innerHTML = `${directionCards}${questionsCard}`;
}

function renderReferences(references) {
  if (!Array.isArray(references) || !references.length) {
    referencesContainer.innerHTML = `
      <div class="section-card">
        <p style="margin:0;color:var(--muted);font-size:13px">No verified academic references were retrieved for this query.</p>
      </div>
    `;
    return;
  }

  const rows = references
    .map((ref) => {
      const link = safeExternalUrl(ref.url);
      return `
        <div class="ref-item" id="ref-item-${Number(ref.index)}">
          <span class="ref-num">[${Number(ref.index)}]</span>
          <div style="flex:1">
            <div>${escapeHtml(ref.apa)}</div>
            <div style="margin-top:6px;display:flex;flex-wrap:wrap;gap:8px;align-items:center">
              <span class="type-badge ${getTypeBadgeClass(ref.publication_type)}">${escapeHtml(ref.publication_type)}</span>
              ${link ? `<a href="${escapeHtml(link)}" target="_blank" rel="noopener noreferrer">Open source ↗</a>` : ""}
            </div>
          </div>
        </div>
      `;
    })
    .join("");

  referencesContainer.innerHTML = `
    <div class="section-card">
      <div class="eyebrow" style="margin-bottom:6px">VERIFIED BIBLIOGRAPHY</div>
      <h3>References (APA Style)</h3>
      <div class="ref-list">${rows}</div>
    </div>
  `;
}

function renderFullResult(data) {
  latestResponse = data;
  currentPaperFilter = "all";
  document.querySelectorAll("#paperFilters .filter-pill").forEach((pill) => {
    pill.classList.toggle("active", pill.dataset.filter === "all");
  });

  resultTopic.textContent = data.topic;
  resultMeta.textContent = `Generated with ${data.model} · Depth: ${data.depth} · ${new Date().toLocaleString()}`;
  answerBox.textContent = data.answer;

  const papers = data.papers || [];
  const references = data.references || [];
  papersTabCount.textContent = String(papers.length);
  refsTabCount.textContent = String(references.length);

  renderSummaryStrips(data);
  renderOverviewAndFindings(data.report);
  renderPapers(papers);
  renderGapAnalysis(data.report.research_gap_analysis);
  renderRecommendations(data.report.ai_recommendations);
  renderReferences(references);

  document.querySelectorAll(".section-jump").forEach((el) => el.classList.remove("disabled"));
  activateTab("overview");
  resultSection.classList.remove("hidden");
  resultSection.scrollIntoView({behavior: "smooth", block: "start"});
}

async function checkApiHealth() {
  try {
    const response = await fetch("/api/health");
    if (!response.ok) {
      throw new Error(`HTTP ${response.status}`);
    }
    const data = await response.json();
    if (data.gemini_configured) {
      if (apiStatusText) {
        apiStatusText.textContent = `Academic AI ready · ${data.model}`;
      }
    } else {
      if (apiStatusText) {
        apiStatusText.textContent = "API key missing";
      }
      if (data.config_error) {
        showError(data.config_error);
      }
    }
  } catch {
    if (apiStatusText) {
      apiStatusText.textContent = "Server unreachable";
    }
  }
}

document.getElementById("reportTabs").addEventListener("click", (event) => {
  const btn = event.target.closest(".tab-btn");
  if (!btn) return;
  activateTab(btn.dataset.tab);
});

document.getElementById("paperFilters").addEventListener("click", (event) => {
  const pill = event.target.closest(".filter-pill");
  if (!pill || !latestResponse) return;
  currentPaperFilter = pill.dataset.filter;
  document.querySelectorAll("#paperFilters .filter-pill").forEach((el) => {
    el.classList.toggle("active", el === pill);
  });
  renderPapers(latestResponse.papers);
});

document.addEventListener("click", async (event) => {
  const citeBtn = event.target.closest("[data-cite-index]");
  if (citeBtn) {
    jumpToReference(Number(citeBtn.dataset.citeIndex));
    return;
  }

  const jumpLink = event.target.closest(".section-jump");
  if (jumpLink && !jumpLink.classList.contains("disabled")) {
    const tab = jumpLink.dataset.jumpTab;
    if (tab) activateTab(tab);
    return;
  }

  const copyApaBtn = event.target.closest(".copy-apa-single");
  if (copyApaBtn && latestResponse) {
    const idx = Number(copyApaBtn.dataset.apaIndex);
    const ref = (latestResponse.references || []).find((r) => r.index === idx);
    if (!ref) return;
    try {
      await navigator.clipboard.writeText(ref.apa);
      copyApaBtn.textContent = "Copied!";
      setTimeout(() => {
        copyApaBtn.textContent = "Copy APA";
      }, 1400);
    } catch {
      showError("Unable to copy APA citation in this browser context.");
    }
  }
});

researchBtn.addEventListener("click", async () => {
  const topic = topicInput.value.trim();
  errorBox.classList.add("hidden");
  if (topic.length < 5) {
    showError("Please enter a research topic with at least 5 characters.");
    topicInput.focus();
    return;
  }
  if (topic.length > 500) {
    showError("Please keep your research topic under 500 characters.");
    topicInput.focus();
    return;
  }

  researchBtn.disabled = true;
  researchBtn.querySelector("span").textContent = "Researching...";
  loadingBanner.classList.remove("hidden");
  resultSection.classList.add("hidden");

  try {
    const response = await fetch("/api/research", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({topic, depth: depthInput.value})
    });
    const rawText = await response.text();
    let data = null;
    try {
      data = rawText ? JSON.parse(rawText) : null;
    } catch {
      data = null;
    }

    if (!response.ok) {
      throw new Error(extractErrorDetail(data, rawText, response.status));
    }

    if (!data || !data.report) {
      throw new Error("Received an invalid response format from the RESEARCHX server.");
    }

    renderFullResult(data);
  } catch (error) {
    showError(error.message || "Unable to connect to the RESEARCHX server.");
  } finally {
    loadingBanner.classList.add("hidden");
    researchBtn.disabled = false;
    researchBtn.querySelector("span").textContent = "Start research";
  }
});

copyBtn.addEventListener("click", async () => {
  if (!answerBox.textContent) return;
  try {
    await navigator.clipboard.writeText(answerBox.textContent);
    copyBtn.textContent = "Copied!";
    setTimeout(() => {
      copyBtn.textContent = "Copy full report";
    }, 1500);
  } catch {
    showError("Unable to copy to clipboard in this browser context.");
  }
});

copyRefsBtn.addEventListener("click", async () => {
  const refs = latestResponse?.references || [];
  if (!refs.length) {
    showError("No APA references available to copy.");
    return;
  }
  const text = refs.map((r) => `[${r.index}] ${r.apa}`).join("\n");
  try {
    await navigator.clipboard.writeText(text);
    copyRefsBtn.textContent = "Copied APA!";
    setTimeout(() => {
      copyRefsBtn.textContent = "Copy APA refs";
    }, 1500);
  } catch {
    showError("Unable to copy APA references in this browser context.");
  }
});

topicInput.addEventListener("keydown", (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key === "Enter") researchBtn.click();
});

checkApiHealth();
