const topicInput = document.getElementById("topic");
const depthInput = document.getElementById("depth");
const researchBtn = document.getElementById("researchBtn");
const copyBtn = document.getElementById("copyBtn");
const errorBox = document.getElementById("errorBox");
const resultSection = document.getElementById("resultSection");
const answerBox = document.getElementById("answer");
const resultTopic = document.getElementById("resultTopic");
const resultMeta = document.getElementById("resultMeta");
const apiStatusText = document.getElementById("apiStatusText");

function showError(message) {
  errorBox.textContent = message;
  errorBox.classList.remove("hidden");
}

function extractErrorDetail(data, rawText, statusCode) {
  if (data && typeof data.detail === "string" && data.detail.trim()) {
    return data.detail;
  }
  if (data && Array.isArray(data.detail) && data.detail.length > 0) {
    return data.detail
      .map((item) => item?.msg || JSON.stringify(item))
      .join("; ");
  }
  if (data && typeof data.message === "string" && data.message.trim()) {
    return data.message;
  }
  if (rawText && rawText.trim()) {
    return rawText.trim();
  }
  return `The research request failed (HTTP ${statusCode}).`;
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
        apiStatusText.textContent = `Gemini ready · ${data.model}`;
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

    if (!data || typeof data.answer !== "string") {
      throw new Error("Received an invalid response format from the RESEARCHX server.");
    }

    resultTopic.textContent = data.topic;
    resultMeta.textContent = `Generated with ${data.model} · ${new Date().toLocaleString()}`;
    answerBox.textContent = data.answer;
    resultSection.classList.remove("hidden");
    resultSection.scrollIntoView({behavior: "smooth", block: "start"});
  } catch (error) {
    showError(error.message || "Unable to connect to the RESEARCHX server.");
  } finally {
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
      copyBtn.textContent = "Copy result";
    }, 1500);
  } catch {
    showError("Unable to copy to clipboard in this browser context.");
  }
});

topicInput.addEventListener("keydown", (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key === "Enter") researchBtn.click();
});

checkApiHealth();
