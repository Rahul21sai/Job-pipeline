(function () {
  "use strict";
  const state = JSON.parse(document.getElementById("initial").textContent);
  const el = (id) => document.getElementById(id);
  const link = (href, label) => {
    const a = document.createElement("a");
    a.href = href;
    a.textContent = label;
    return a;
  };
  const jobLink = (key) => "/resume?" + new URLSearchParams({job: key});
  const date = (value) => new Date(value).toLocaleString(undefined, {dateStyle:"medium", timeStyle:"short"});
  const download = (version, kind) => "/api/resume/versions/" + version + "/download/" + kind;
  const pdfStatus = (item) => item.pdf_problem || "One A4 page. All draft words were recovered from the PDF in reading order.";
  let version = state.latest;
  let busy = false;
  function notice(text, error = false) {
    el("notice").textContent = text;
    el("notice").className = text ? ("notice" + (error ? " error" : "")) : "";
  }
  function row(container, info, action) {
    const line = document.createElement("div");
    line.className = "row";
    const text = document.createElement("span");
    text.textContent = info;
    line.append(text);
    if (action) line.append(action);
    container.append(line);
  }
  function inspect(entry) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "link";
    button.textContent = "View version " + entry.id;
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        const data = await request("/api/resume/versions/" + entry.id);
        el("archive-title").textContent = (data.approved_at ? "Approved résumé" : "Draft résumé") + " · version " + entry.id;
        el("archive-source").textContent = data.source.company + " · " + data.source.title + " · " + date(data.created_at);
        el("archive-draft").textContent = data.draft;
        el("archive-jd").textContent = data.jd;
        el("archive-pdf").textContent = pdfStatus(data);
        const downloads = el("archive-downloads");
        downloads.replaceChildren();
        if (data.approved_at) {
          if (!data.pdf_problem) downloads.append(link(download(entry.id, "pdf"), "Download PDF"));
          downloads.append(link(download(entry.id, "txt"), "Download text"));
        }
        el("archive").showModal();
      } catch (error) { notice(error.message, true); }
      finally { button.disabled = false; }
    });
    return button;
  }
  if (!state.job) {
    el("hub").hidden = false;
    el("context").textContent = "Choose a captured job to start, or return to a saved version.";
    if (!state.recent.length) el("recent").textContent = "Your first saved draft will appear here.";
    for (const entry of state.recent) {
      const title = entry.source.title + " · " + entry.source.company;
      const actions = document.createElement("div");
      actions.append(inspect(entry), link(jobLink(entry.job_key), "Open studio"));
      row(el("recent"), title + " · " + (entry.approved_at ? "Approved" : "Draft") + " · " + date(entry.created_at), actions);
    }
    return;
  }
  const job = state.job;
  el("studio").hidden = false;
  el("heading").textContent = job.title;
  el("context").textContent = [job.company, job.location, job.source].filter(Boolean).join(" · ");
  el("jd").value = state.default_jd;
  if (job.description_is_summary) el("jd-hint").textContent = "The capture contains a summary. Paste the complete employer description for more useful coverage.";
  const inputsChanged = () => !!version && (el("master").value !== version.master || el("jd").value !== version.jd);
  const draftChanged = () => !!version && el("draft").value !== version.draft;
  function controls() {
    const changed = inputsChanged() || draftChanged();
    for (const id of ["master","jd","draft"]) el(id).readOnly = busy;
    el("reuse").disabled = busy || !!el("master").value.trim();
    el("prepare").disabled = busy || !el("master").value.trim() || !el("jd").value.trim();
    el("save").disabled = busy || !draftChanged() || inputsChanged();
    el("reviewed").disabled = busy || changed || !version || !!version.approved_at;
    el("approve").disabled = el("reviewed").disabled || !el("reviewed").checked;
    el("downloads").hidden = changed;
    if (version) el("layout").textContent = changed
      ? "Save your changes to check PDF readability." : pdfStatus(version);
    if (changed) el("reviewed").checked = false;
  }
  function show(next) {
    version = next;
    el("review").hidden = false;
    el("master").value = next.master;
    el("jd").value = next.jd;
    el("draft").value = next.draft;
    const number = next.terms.length;
    el("version").textContent = (next.approved_at ? "Approved" : "Draft") + " · version " + next.id;
    el("score").textContent = number
      ? "Master " + next.before + "% (" + next.before_count + "/" + number + ") → Draft " + next.after + "% (" + next.after_count + "/" + number + ")"
      : "No recognized skill terms to score.";
    const list = el("evidence");
    list.replaceChildren();
    for (const [term, line] of Object.entries(next.evidence)) {
      const item = document.createElement("li");
      item.textContent = term + (line ? " · line " + line : "");
      list.append(item);
    }
    if (!list.childElementCount) list.textContent = "No matching terms.";
    el("missing").textContent = next.missing.join(", ") || (number ? "None." : "Unscored.");
    el("reviewed").checked = !!next.approved_at;
    const downloads = el("downloads");
    downloads.replaceChildren();
    if (next.approved_at) {
      if (!next.pdf_problem) downloads.append(link(download(next.id, "pdf"), "Download one-page PDF"));
      downloads.append(link(download(next.id, "txt"), "Download UTF-8 text"));
      downloads.append(link("/autofill?" + new URLSearchParams({job:job.catalog_id}), "Prepare application autofill"));
      downloads.append(link("/tracker?" + new URLSearchParams({catalog_key:job.catalog_id}), "Open application tracker"));
    }
    const history = state.history.filter((entry) => entry.id !== next.id);
    state.history = [next, ...history];
    el("history-section").hidden = false;
    el("history").replaceChildren();
    for (const entry of state.history) {
      const approved = entry.approved_at ? " · Approved " + date(entry.approved_at) : " · Draft";
      row(el("history"), "Version " + entry.id + " · " + date(entry.created_at) + approved, inspect(entry));
    }
    controls();
  }
  async function request(path, payload) {
    const config = payload === undefined ? {} : {method:"POST", headers:{"Content-Type":"application/json", "X-RoleTrail":"local"}, body:JSON.stringify(payload)};
    const response = await fetch(path, config);
    if (!response.ok) {
      let detail = "";
      try { detail = (await response.json()).detail; } catch (_) { /* Response may be empty. */ }
      throw new Error(typeof detail === "string" && detail || "The request failed. Your text is still in the editor.");
    }
    return response.json();
  }
  async function perform(fn) {
    if (busy) return;
    busy = true;
    controls();
    notice("Saving locally…");
    try { await fn(); }
    catch (error) { notice(error.message || "The local service could not be reached.", true); }
    finally { busy = false; controls(); }
  }
  const save = async (suggest) => {
    const item = await request("/api/resume/versions", {
      job: job.catalog_id, base_id: version ? version.id : null,
      master:el("master").value, jd:el("jd").value, draft:suggest ? null : el("draft").value,
    });
    show(item);
    el("review").scrollIntoView({block:"start"});
    notice("Version " + item.id + " is saved on this computer.");
  };
  el("prepare").addEventListener("click", () => perform(() => save(true)));
  el("save").addEventListener("click", () => perform(() => save(false)));
  el("approve").addEventListener("click", () => perform(async () => {
    show(await request("/api/resume/versions/" + version.id + "/approve", {reviewed: true}));
    notice("This version is approved and ready to download.");
  }));
  el("reuse").addEventListener("click", () => perform(async () => {
    el("master").value = (await request("/api/resume/master")).master;
    notice("Master loaded. Check the facts before preparing the draft.");
  }));
  for (const id of ["master","jd","draft","reviewed"]) el(id).addEventListener("input", () => {
    controls();
    if (id === "reviewed") return;
    if (inputsChanged()) notice("Source material changed. Prepare a new draft to update the review.");
    else if (draftChanged()) notice("Save your edits to update the coverage and PDF layout.");
    else notice("");
  });
  if (version) show(version);
  controls();
})();
