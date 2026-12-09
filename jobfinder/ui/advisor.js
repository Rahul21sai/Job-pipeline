"use strict";

const $ = id => document.getElementById(id);
const decisionLabels = { apply: "Worth applying", verify: "Verify first", skip: "Low priority" };
const checkLabels = { pass: "Meets check", fail: "Falls short", review: "Verify", info: "For context" };
const istDay = new Intl.DateTimeFormat("en-IN", { dateStyle: "medium", timeZone: "Asia/Kolkata" });
let selectedId = "";
let activeResult = null;
let reviewRequest;
let searchRequest;
let compareRequest;

function node(tag, text, className) {
  const item = document.createElement(tag);
  if (text) item.textContent = text;
  if (className) item.className = className;
  return item;
}

async function json(url, options = {}) {
  const response = await fetch(url, { cache: "no-store", ...options });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "Could not complete the request.");
  }
  return response.json();
}

function selectedFromUrl() {
  const id = new URLSearchParams(location.search).get("job_id") || "";
  return /^\d{1,19}$/.test(id) ? id : "";
}

function roleUrl(id) {
  return `/advisor?job_id=${encodeURIComponent(id)}`;
}

function link(id, value) {
  const element = $(id);
  try {
    const target = new URL(value);
    if (!["http:", "https:"].includes(target.protocol) || target.username || target.password) throw Error();
    element.href = target.href;
    element.hidden = false;
  } catch {
    element.removeAttribute("href");
    element.hidden = true;
  }
}

function selectedLink() {
  for (const element of $("job-results").querySelectorAll("a")) {
    if (element.dataset.job === selectedId) element.setAttribute("aria-current", "page");
    else element.removeAttribute("aria-current");
  }
}

async function searchJobs(query = "") {
  searchRequest?.abort();
  const controller = new AbortController();
  searchRequest = controller;
  const resultList = $("job-results");
  const status = $("job-list-status");
  resultList.replaceChildren();
  status.textContent = "Finding saved jobs…";
  try {
    const params = new URLSearchParams({ q: query });
    const jobs = await json(`/api/advisor/jobs?${params}`, { signal: controller.signal });
    for (const job of jobs) {
      const row = node("li");
      const action = node("a", "", "job-result");
      action.href = roleUrl(job.id);
      action.dataset.job = String(job.id);
      action.append(
        node("strong", job.title),
        node("span", [job.company, job.location].filter(Boolean).join(" · "), "advisor-muted")
      );
      action.addEventListener("click", event => {
        if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        if (selectedId !== action.dataset.job) history.pushState(null, "", action.href);
        loadReview(action.dataset.job, true);
      });
      row.append(action);
      resultList.append(row);
    }
    selectedLink();
    status.textContent = jobs.length ? "" : "No saved jobs match this search.";
  } catch (error) {
    if (error.name !== "AbortError") status.textContent = "Saved jobs could not be loaded.";
  }
}

function showFact(container, label, value) {
  const fact = node("div");
  fact.append(node("dt", label), node("dd", value));
  container.append(fact);
}

function localDay(value) {
  if (!value) return "Unknown";
  const date = new Date(value.length === 10 ? `${value}T12:00:00Z` : value);
  return Number.isNaN(date.getTime()) ? "Unknown" : istDay.format(date);
}

function showPrompts(prompts) {
  $("evidence-prompts").hidden = !prompts.length;
  $("gap-prompts").replaceChildren(...prompts.map(prompt => node("li", prompt)));
}

function showReview(result) {
  const { job, evaluation } = result;
  const decision = $("decision");
  decision.textContent = job.is_active ? (decisionLabels[evaluation.decision] || "Review") : "Closed or expired";
  decision.dataset.state = evaluation.decision;
  $("job-title").textContent = job.title;
  $("job-detail").textContent = [job.company, job.location, job.market_label].filter(Boolean).join(" · ");
  const workbench = $("workbench-link");
  workbench.hidden = !job.workbench_url;
  if (job.workbench_url) workbench.href = job.workbench_url;
  else workbench.removeAttribute("href");
  $("posting-link").textContent = job.is_active ? "Open posting ↗" : "View original posting ↗";
  link("posting-link", job.url);
  link("source-link", job.source_url);
  $("source-credit").hidden = $("source-link").hidden;
  $("source-link").textContent = job.source_label;

  const facts = $("job-facts");
  facts.replaceChildren();
  showFact(facts, "Profile fit", `${evaluation.score} / 100`);
  showFact(facts, "Employer publication", localDay(job.freshness.employer_published));
  showFact(facts, "First observed", localDay(job.freshness.first_observed));
  showFact(facts, "Last observed", localDay(job.freshness.last_observed));

  const checks = $("review-checks");
  checks.replaceChildren();
  for (const check of evaluation.checks) {
    const row = node("li");
    const badge = node("span", checkLabels[check.status] || check.status, "review-badge");
    badge.dataset.state = check.status;
    const reason = node("div");
    reason.append(node("strong", check.label), node("p", check.detail));
    row.append(badge, reason);
    checks.append(row);
  }
  showPrompts(evaluation.gap_prompts);
  $("review-placeholder").hidden = true;
  $("review-content").hidden = false;
  $("resume-section").hidden = !job.is_active;
}

async function loadReview(id, focus = false) {
  reviewRequest?.abort();
  compareRequest?.abort();
  const changed = selectedId !== id;
  selectedId = id;
  activeResult = null;
  $("review-content").hidden = true;
  $("resume-section").hidden = true;
  $("review-error").hidden = true;
  $("comparison-results").hidden = true;
  $("compare-status").textContent = "";
  $("compare-button").disabled = false;
  if (changed) $("resume-compare").reset();
  selectedLink();
  const placeholder = $("review-placeholder");
  placeholder.hidden = false;
  placeholder.textContent = id ? "Reading saved job…" : "Select a job to see which requirements you meet and what to verify.";
  if (!id) return;

  const controller = new AbortController();
  reviewRequest = controller;
  try {
    activeResult = await json(`/api/advisor/jobs/${encodeURIComponent(id)}`, { signal: controller.signal });
    showReview(activeResult);
    if (focus) $("job-title").focus();
  } catch (error) {
    if (error.name !== "AbortError") {
      placeholder.hidden = true;
      $("review-error").textContent = error.message;
      $("review-error").hidden = false;
    }
  }
}

function renderComparison(data) {
  const results = $("comparison-results");
  results.replaceChildren();
  results.hidden = false;
  if (!data?.keywords.length) {
    results.append(node("p", "No terms were available. Enter keywords from the employer's posting."));
    return;
  }
  const versions = node("div", "", "review-versions");
  for (const [label, version] of [["Before", data.before], ["After", data.after]]) {
    const panel = node("div");
    panel.append(node("h3", version ? `${label} · ${version.percentage}%` : label));
    if (version) {
      panel.append(
        node("p", version.matched.length ? `Visible terms · ${version.matched.join(", ")}` : "No terms are visible."),
        node("p", version.missing.length ? `Uncovered terms · ${version.missing.join(", ")}` : "Every term is visible."),
      );
    } else panel.append(node("p", "No text supplied."));
    versions.append(panel);
  }
  results.append(
    node("p", data.source === "supplied" ? "Using your supplied terms." : "Using terms identified in the saved job description."),
    versions
  );
  if (data.delta !== null) {
    const delta = `${data.delta > 0 ? "+" : ""}${data.delta}`;
    results.append(node("p", `Change in coverage · ${delta} percentage points`));
    if (data.added.length) results.append(node("p", `Now visible · ${data.added.join(", ")}`));
    if (data.removed.length) results.append(node("p", `Removed · ${data.removed.join(", ")}`));
  }
}

$("job-search").addEventListener("submit", event => {
  event.preventDefault();
  searchJobs($("job-query").value.trim());
});

$("resume-compare").addEventListener("submit", async event => {
  event.preventDefault();
  const status = $("compare-status");
  const button = $("compare-button");
  const before = $("resume-before").value.trim();
  const after = $("resume-after").value.trim();
  const terms = $("resume-keywords").value.split(/[\n,]+/).map(term => term.trim()).filter(Boolean);
  if (!activeResult || !selectedId) return;
  if (!before && !after) {
    status.textContent = "Paste résumé text to compare.";
    return;
  }
  if (terms.length > 30 || terms.some(term => term.length > 100)) {
    status.textContent = "Use up to 30 terms, each 100 characters or fewer.";
    return;
  }
  compareRequest?.abort();
  const controller = new AbortController();
  compareRequest = controller;
  status.textContent = "Comparing text…";
  button.disabled = true;
  try {
    const response = await json(`/api/advisor/jobs/${encodeURIComponent(selectedId)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ resume_before: before || null, resume_after: after || null, keywords: terms }),
      signal: controller.signal,
    });
    renderComparison(response.resume_coverage);
    showPrompts(response.evaluation.gap_prompts);
    status.textContent = "Comparison complete.";
  } catch (error) {
    if (error.name !== "AbortError") status.textContent = error.message;
  } finally {
    if (compareRequest === controller) button.disabled = false;
  }
});

window.addEventListener("popstate", () => loadReview(selectedFromUrl()));
searchJobs();
loadReview(selectedFromUrl());
