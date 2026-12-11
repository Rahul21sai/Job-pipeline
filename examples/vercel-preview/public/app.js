"use strict";

const openings = [
  {id: "fern-17", company: "Fernlight Example Labs", title: "Backend Engineer I", market: "India local", location: "Bengaluru · hybrid", source: "Employer board", skills: "Java, SQL, REST APIs", state: "Employer listing", evidence: "The fictional employer names Bengaluru and asks for one year of Java backend work.", next: "Compare a Java project with the API and database requirements."},
  {id: "palm-42", company: "Paper Palm Example AI", title: "Applied AI Engineer", market: "India-eligible remote", location: "Remote · India eligible", source: "Employer board", skills: "Python, retrieval, evaluations", state: "Employer listing", evidence: "The fictional listing explicitly includes candidates working from India. It describes model evaluation and retrieval work.", next: "Review the evaluation responsibilities and check experience requirements."},
  {id: "cedar-8", company: "Cedar Loom Example Staffing", title: "Platform Engineer", market: "India local", location: "Hyderabad · hybrid", source: "Recruitment agency", skills: "Python, Linux, Kubernetes", state: "Agency lead", evidence: "The fictional agency describes a six-month contract. The client and employer requisition are undisclosed.", next: "Ask the agency to confirm the client, contract terms and current vacancy."},
  {id: "violet-5", company: "Violet Quay Example Systems", title: "Machine Learning Engineer", market: "US-restricted remote", location: "Remote · United States only", source: "Employer board", skills: "Python, PyTorch, pipelines", state: "Employer listing", evidence: "The sample description restricts remote employment to residents of the United States.", next: "Consider this listing only if its stated location terms fit."},
  {id: "indigo-94", company: "Indigo Finch Example Works", title: "Full Stack Engineer", market: "Country unclear", location: "Remote · country unspecified", source: "Social post", skills: "TypeScript, React, SQL", state: "Research lead", evidence: "The fictional hiring post mentions a remote opening. An employer posting and eligible payroll countries are still needed.", next: "Find the official opening before adding it to an application shortlist."}
];

const list = document.querySelector("#list");
const detail = document.querySelector("#detail");
const content = document.querySelector("#content");
const query = document.querySelector("#q");
const market = document.querySelector("#market");
const source = document.querySelector("#source");
let selectedId = openings[0].id;

function node(tag, text, className) {
  const el = document.createElement(tag);
  el.textContent = text;
  if (className) el.className = className;
  return el;
}

function fillOptions(select, field) {
  const values = [...new Set(openings.map(job => job[field]))].sort();
  for (const value of values) select.add(new Option(value, value));
}

function showDetails(job) {
  if (!job) {
    content.replaceChildren(node("p", "Choose a matching listing to inspect its evidence."));
    return;
  }
  const facts = document.createElement("dl");
  const pairs = [["Market", job.location], ["Skills", job.skills], ["Source", job.source], ["Evidence", job.evidence], ["Next action", job.next]];
  for (const [label, value] of pairs) facts.append(node("dt", label), node("dd", value));
  content.replaceChildren(node("span", job.company, "org"), node("h3", job.title), node("span", job.state, job.state === "Employer listing" ? "tag" : "tag lead"), facts);
}

function selectJob(job) {
  selectedId = job.id;
  for (const button of list.querySelectorAll("button")) button.setAttribute("aria-pressed", String(button.dataset.id === job.id));
  showDetails(job);
  if (window.matchMedia("(max-width: 760px)").matches) detail.focus();
}

function render() {
  const term = query.value.trim().toLowerCase();
  const matches = openings.filter(job => (!market.value || job.market === market.value) && (!source.value || job.source === source.value) && [job.title, job.company, job.skills, job.location].join(" ").toLowerCase().includes(term));
  const selected = matches.find(job => job.id === selectedId) || matches[0];
  selectedId = selected ? selected.id : "";
  list.replaceChildren();
  for (const job of matches) {
    const row = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "pick";
    button.dataset.id = job.id;
    button.setAttribute("aria-controls", "detail");
    button.setAttribute("aria-pressed", String(job.id === selectedId));
    button.append(node("span", job.company, "org"), node("span", job.title, "title"), node("span", job.location + " · " + job.source, "meta"));
    button.addEventListener("click", () => selectJob(job));
    row.append(button);
    list.append(row);
  }
  document.querySelector("#empty").hidden = matches.length > 0;
  document.querySelector("#count").textContent = matches.length + (matches.length === 1 ? " listing" : " listings");
  showDetails(selected);
}

fillOptions(market, "market");
fillOptions(source, "source");
query.addEventListener("input", render);
market.addEventListener("change", render);
source.addEventListener("change", render);
document.querySelector("#filters").addEventListener("submit", event => event.preventDefault());
document.querySelector("#filters").addEventListener("reset", () => setTimeout(render, 0));
render();
