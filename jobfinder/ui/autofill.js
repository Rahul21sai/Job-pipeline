"use strict";

(() => {
  const byId = id => document.getElementById(id);
  const opening = document.querySelector(".opening");
  const form = byId("profile-form");
  const fieldset = byId("profile-fields");
  const inputs = [...fieldset.querySelectorAll("input")];
  const prepare = byId("prepare");
  const staged = byId("roletrail-autofill-packet");
  const supported = opening?.dataset.supported === "true";
  let savedValues = {};
  let dirty = false;
  let busy = false;
  let expiryTimer;
  const copyButtons = new Map();

  for (const input of inputs) {
    const label = input.labels[0];
    const title = label.textContent.trim();
    const field = document.createElement("div");
    field.className = "contact-field";
    label.before(field);
    const copy = document.createElement("button");
    copy.type = "button";
    copy.className = "copy";
    copy.textContent = "Copy";
    copy.setAttribute("aria-label", "Copy saved " + title.toLowerCase());
    copy.disabled = true;
    field.append(label, copy);
    copyButtons.set(input, copy);
    copy.addEventListener("click", async () => {
      const value = savedValues[input.name];
      if (!value || input.value !== value) return;
      try {
        await navigator.clipboard.writeText(value);
        message("profile-status", title + " copied.");
      } catch {
        if (input.value !== value) return;
        input.focus();
        input.select();
        message("profile-status", title + " selected. Use your browser’s Copy command.");
      }
    });
  }

  function message(id, text, error = false) {
    const element = byId(id);
    element.textContent = text;
    element.classList.toggle("error", error);
  }

  function setValues(values) {
    savedValues = values;
    for (const input of inputs) input.value = savedValues[input.name] || "";
    dirty = false;
  }

  function updateControls() {
    for (const [input, copy] of copyButtons) {
      copy.disabled = busy || !savedValues[input.name] || input.value !== savedValues[input.name];
    }
    if (prepare) prepare.disabled = busy || dirty || locked || !Object.values(savedValues).some(Boolean);
    if (portalToggle) portalToggle.disabled = busy || locked;
  }

  function clearPacket() {
    if (!prepare) return;
    clearTimeout(expiryTimer);
    staged.textContent = "";
    byId("prepared").hidden = true;
    byId("packet-fields").replaceChildren();
    byId("packet-job").textContent = "";
    message("packet-status", "");
  }

  async function api(action, data) {
    const init = data === undefined ? {} : {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-RoleTrail": "local"},
      body: JSON.stringify(data),
    };
    const response = await fetch("/api/autofill/" + action, init);
    const result = await response.json();
    if (!response.ok) {
      const detail = result.reason || result.detail;
      throw new Error(typeof detail === "string" ? detail : "Check the contact fields and try again.");
    }
    return result;
  }

  if (opening) {
    byId("review-steps").hidden = true;
    if (prepare) byId("job-review").hidden = !supported;
    byId("manual-review").hidden = supported;
  }

  async function loadProfile() {
    message("profile-status", "Loading contact profile…");
    try {
      setValues((await api("profile")).values);
      message("profile-status", "");
      fieldset.disabled = false;
      updateControls();
    } catch (error) {
      message("profile-status", error.message, true);
    }
  }

  form.addEventListener("input", () => {
    clearPacket();
    dirty = inputs.some(input => input.value !== (savedValues[input.name] || ""));
    message("profile-status", dirty ? "Save changes before preparing autofill." : "");
    updateControls();
  });

  form.addEventListener("submit", async event => {
    event.preventDefault();
    const values = Object.fromEntries(inputs
      .filter(input => input.value !== (savedValues[input.name] || ""))
      .map(input => [input.name, input.value]));
    clearPacket();
    fieldset.disabled = busy = true;
    updateControls();
    message("profile-status", "Saving contact profile…");
    try {
      setValues((await api("profile", {values})).values);
      message("profile-status", "Contact profile saved.");
    } catch (error) {
      message("profile-status", error.message, true);
    } finally {
      fieldset.disabled = busy = false;
      updateControls();
    }
  });

  function displayPacket(packet) {
    const list = byId("packet-fields");
    for (const input of inputs) {
      const value = packet.values[input.name];
      if (!value) continue;
      const term = document.createElement("dt");
      term.textContent = input.labels[0].textContent.trim();
      const description = document.createElement("dd");
      const source = document.createElement("small");
      source.textContent = "Saved contact profile";
      const edit = document.createElement("button");
      edit.type = "button";
      edit.className = "edit-field";
      edit.textContent = "Edit";
      edit.setAttribute("aria-label", "Edit saved " + term.textContent.toLowerCase());
      edit.addEventListener("click", () => {
        input.focus();
        input.select();
      });
      description.append(document.createTextNode(value), source, edit);
      const row = document.createElement("div");
      row.append(term, description);
      list.append(row);
    }
    const {company, title} = packet.job;
    const host = new URL(packet.target).hostname;
    byId("packet-job").textContent = `${title} · ${company} · ${host}`;
    staged.textContent = JSON.stringify(packet);
    byId("prepared").hidden = false;
    message("packet-status", "Ready to review in the browser extension.");
    expiryTimer = setTimeout(() => {
      clearPacket();
      refreshPortal();
      message("packet-status", "These details expired. Prepare autofill again to continue.");
    }, Math.max(0, packet.expires_at - Date.now()));
  }

  prepare?.addEventListener("click", async () => {
    if (!supported || prepare.disabled) return;
    clearPacket();
    fieldset.disabled = busy = true;
    updateControls();
    message("packet-status", "Preparing contact details…");
    try {
      const submit = !!portalToggle?.checked;
      displayPacket(await api(submit ? "portal-prepare" : "packet", {job: opening.dataset.job}));
      if (submit) await refreshPortal();
    } catch (error) {
      clearPacket();
      message("packet-status", error.message, true);
    } finally {
      fieldset.disabled = busy = false;
      updateControls();
    }
  });

  const portalToggle = byId("portal-enable");
  const portal = byId("portal-panel");
  const available = opening?.dataset.portal === "true";
  let locked = false;
  let current, revision = 0;

  function renderPortal(item) {
    const pending = item.state === "pending", prepared = item.state === "prepared";
    const confirmed = item.state === "confirmed";
    if (item.attempt !== current?.attempt || item.state !== current?.state) {
      for (const radio of portal.querySelectorAll("input[type=radio]")) radio.checked = false;
      byId("portal-receipt").value = "";
      byId("portal-ref").hidden = byId("portal-record").disabled = true;
    }
    current = item;
    locked = pending || confirmed;
    portal.hidden = !(available || locked || prepared);
    byId("portal-option").hidden = !available || locked || prepared;
    byId("portal-cancel").hidden = !prepared;
    byId("portal-result").hidden = !pending;
    byId("portal-check").hidden = !(prepared || pending);
    byId("job-review").hidden = !supported || locked || (prepared && !staged.textContent);
    byId("manual-boundary").hidden = locked || prepared || portalToggle.checked;
    if (locked || !prepared && staged.textContent && JSON.parse(staged.textContent).portal) clearPacket();
    message("portal-note", pending
      ? "Attempt pending. Check the employer page or confirmation email. Leave this unresolved if you’re unsure. Retries are blocked."
      : confirmed ? "Application recorded. Open Applications for your receipt and résumé."
      : prepared ? "Keep this tab open. In the extension, fill the form, attach your approved PDF and answer all questions. Choose Review completed form, then approve once. Return here to record the employer’s response. Cancel to start over."
      : "Requires a recent verified job and its approved PDF. You’ll check the answers in the extension before it can submit. Other forms stay manual.");
    updateControls();
  }

  async function refreshPortal() {
    if (!opening || !portal) return;
    const request = ++revision;
    try {
      const item = await api("portal-status", {job:opening.dataset.job});
      if (request === revision) renderPortal(item);
    } catch (error) {
      if (request !== revision || !available && !current?.attempt) return;
      portal.hidden = byId("portal-check").hidden = false;
      message("portal-feedback", error.message, true);
    }
  }

  async function recordPortal(outcome) {
    if (!outcome || !current?.attempt || busy) return;
    fieldset.disabled = byId("portal-result").disabled = byId("portal-cancel").disabled = busy = true;
    updateControls();
    try {
      await api("portal-resolve", {job:opening.dataset.job, attempt:current.attempt, outcome,
        checked:true, receipt:outcome === "confirmed" ? byId("portal-receipt").value.trim() : ""});
      portalToggle.checked = false;
      clearPacket();
      message("portal-feedback", "");
    } catch (error) {
      message("portal-feedback", error.message, true);
    } finally {
      await refreshPortal();
      fieldset.disabled = byId("portal-result").disabled = byId("portal-cancel").disabled = busy = false;
      updateControls();
    }
  }

  if (opening && portal) {
    const chosen = () => portal.querySelector("input[type=radio]:checked")?.value;
    portalToggle.addEventListener("change", () => {
      clearPacket();
      byId("manual-boundary").hidden = portalToggle.checked;
    });
    byId("portal-result").addEventListener("change", () => {
      byId("portal-ref").hidden = chosen() !== "confirmed";
      byId("portal-record").disabled = !chosen();
    });
    byId("portal-record").addEventListener("click", () => recordPortal(chosen()));
    byId("portal-cancel").addEventListener("click", () => recordPortal("cancelled"));
    byId("portal-check").addEventListener("click", refreshPortal);
    addEventListener("focus", refreshPortal);
    refreshPortal();
  }
  addEventListener("pagehide", clearPacket);
  loadProfile();
})();

(() => {
  const el = id => document.getElementById(id);
  if (!el("email-application")) return;
  let packet;
  const button = el("preview-email");
  const send = el("send-email");
  const check = el("email-confirm");
  const feedback = el("email-status");
  async function post(path, payload) {
    const response = await fetch("/api/application-email/" + path, {
      method: "POST", headers: {"Content-Type": "application/json", "X-RoleTrail": "local"},
      body: JSON.stringify(payload)
    });
    const result = await response.json();
    if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Check the application details.");
    return result;
  }
  function receipt(item) {
    el("email-preview").hidden = true;
    button.hidden = item.status !== "refused";
    const status = {accepted: "The sending provider accepted your application. An employer response is tracked separately.",
      accepted_review: "The provider accepted the email. Another submission already exists. Review both records in Applications.",
      reserved: "Delivery is pending.", uncertain: "The mail provider did not acknowledge delivery.",
      refused: "The sending provider refused the message. Check your SMTP settings, then preview again."};
    feedback.textContent = [status[item.status], item.message_id, item.recovery].filter(Boolean).join(" ");
    const actions = el("email-recovery");
    actions.replaceChildren();
    const link = document.createElement("a");
    link.href = "/tracker?id=" + item.app;
    link.textContent = "Open application record";
    actions.append(link);
    if (!item.recovery) return;
    const confirm = document.createElement("button");
    confirm.type = "button";
    confirm.className = "action secondary";
    confirm.textContent = "I verified provider acceptance for this Message-ID";
    actions.append(confirm);
    confirm.addEventListener("click", async () => {
      confirm.disabled = true;
      try {
        receipt(await post("confirm-acceptance", {app:item.app, message_id:item.message_id, provider_confirmed:true}));
      } catch (error) { feedback.textContent = error.message; confirm.disabled = false; }
    });
  }
  const prior = el("email-receipt");
  if (prior) receipt(JSON.parse(prior.textContent));
  button.addEventListener("click", async () => {
    button.disabled = true;
    check.checked = false;
    send.disabled = true;
    el("email-preview").hidden = true;
    try {
      packet = await post("preview", {job:document.querySelector(".opening").dataset.job});
      const fields = el("email-details");
      fields.replaceChildren();
      for (const [label, value] of Object.entries({From:packet.sender || "Configure application SMTP", To:packet.recipient, Subject:packet.subject, Attachment:packet.filename})) {
        const dt = document.createElement("dt");
        dt.textContent = label;
        const dd = document.createElement("dd");
        dd.textContent = value;
        fields.append(dt, dd);
      }
      el("email-body").textContent = packet.body;
      el("email-pdf").href = "/api/resume/versions/" + packet.version + "/download/pdf";
      el("email-preview").hidden = false;
      feedback.textContent = packet.sender ? "" : "Preview only. Enable application SMTP and configure your sender to send.";
    } catch (error) { feedback.textContent = error.message; }
    finally { button.disabled = false; }
  });
  check.addEventListener("change", () => { send.disabled = !check.checked || !packet?.sender; });
  send.addEventListener("click", async () => {
    if (!check.checked || !packet?.sender) return;
    send.disabled = check.disabled = button.disabled = true;
    try {
      receipt(await post("send", {job:document.querySelector(".opening").dataset.job, preview_id:packet.preview_id, confirmed:true}));
    } catch (error) {
      feedback.textContent = error.message + " Reopen this vacancy to check its delivery receipt before trying again.";
      el("email-preview").hidden = true;
    } finally { check.disabled = button.disabled = false; }
  });
})();

(() => {
  const el = name => document.getElementById("capture-" + name);
  const section = document.getElementById("capture");
  if (!section) return;
  const columns = document.querySelector("#autofill .columns");
  columns.before(section);
  function showCapture() {
    if (location.hash !== "#capture") return;
    section.open = true;
    section.scrollIntoView({block:"start"});
  }
  showCapture();
  addEventListener("hashchange", showCapture);

  let lead, boundUrl = "";
  const keys = ["url", "title", "company", "location", "requirements"];
  function clearDetails() {
    for (const key of keys) if (key !== "url") el(key).value = "";
    boundUrl = "";
  }
  function message(text, failed = false) {
    el("status").textContent = text;
    el("status").classList.toggle("error", failed);
  }
  function reset() {
    lead = null;
    el("snapshot").hidden = el("inbox").hidden = el("job").hidden = true;
    el("confirm").checked = false;
    el("add").disabled = true;
    message("");
  }
  function check() {
    el("add").disabled = !lead?.posting_url || !el("confirm").checked ||
      ["location", "company", "requirements"].some(name => !el(name).value.trim());
  }
  el("url").addEventListener("input", () => {
    reset();
    if (boundUrl && boundUrl !== el("url").value.trim()) {
      clearDetails();
      message("The job link changed. Enter the details for the new posting.");
    }
  });
  el("url").addEventListener("change", () => { boundUrl = el("url").value.trim(); });
  for (const key of ["title","company"]) el(key).addEventListener("input", reset);
  for (const key of ["location","requirements"]) el(key).addEventListener("input", () => {
    el("confirm").checked = false;
    check();
  });
  el("confirm").addEventListener("change", check);
  el("paste").addEventListener("input", () => {
    reset();
    el("save").disabled = Boolean(el("paste").value.trim());
  });
  el("preview").addEventListener("click", () => {
    const text = el("paste").value.trim();
    if (!text) return message("Paste the extension preview or the job description first.", true);
    reset();
    if (text.startsWith("{")) {
      let data;
      try { data = JSON.parse(text); } catch { /* Show the same correction for incomplete data. */ }
      if (data?.schema !== "roletrail.capture.v1" || keys.some(key =>
          typeof data[key] !== "string" || data[key].length > el(key).maxLength)) {
        return message("This capture is incomplete. Copy it again or enter the details manually.", true);
      }
      for (const key of keys) el(key).value = data[key];
    } else {
      clearDetails();
      el("url").value = "";
      el("requirements").value = text.slice(0, 3000);
    }
    boundUrl = el("url").value.trim();
    el("extra").open = true;
    el("paste").value = "";
    el("save").disabled = false;
    message((text.startsWith("{") || text.length <= 3000 ? "" : "Only the first 3,000 characters were kept. ") +
      "Check the title and company, then save the link for review.");
    el("url").focus();
  });

  async function save(path, payload, onSuccess) {
    el("review").disabled = el("preview").disabled = el("paste").disabled = true;
    try {
      const response = await fetch(path, {method:"POST",
        headers:{"Content-Type":"application/json","X-RoleTrail":"local"}, body:JSON.stringify(payload)});
      const result = await response.json();
      if (!response.ok) {
        const reason = result.reason || result.detail;
        message(typeof reason === "string" ? reason : "Review the posting details and try again.", true);
        return;
      }
      onSuccess(result);
    } catch {
      message("Could not confirm the save. Check the Research inbox before retrying.", true);
    } finally {
      el("review").disabled = el("preview").disabled = el("paste").disabled = false;
    }
  }
  el("save").addEventListener("click", () => {
    if (!el("url").reportValidity() || !el("title").reportValidity()) return;
    const capture = {url:el("url").value.trim(), title:el("title").value.trim(), company:el("company").value.trim()};
    reset();
    save("/api/autofill/capture", {capture}, result => {
      lead = result;
      boundUrl = capture.url;
      el("inbox").hidden = false;
      el("snapshot").hidden = !lead.posting_url;
      if (lead.posting_url) el("extra").open = true;
      el("ref").textContent = "Posting ID · " + lead.posting_id;
      const note = lead.added ? "Link saved." : "Link already in Research.";
      message(note + (lead.posting_url
        ? " Confirm the employer, location and description to add this job."
        : " Verify the official employer posting from the Research inbox. Only the link, title and employer were saved."));
    });
  });
  el("add").addEventListener("click", () => {
    check();
    if (el("add").disabled) return;
    const payload = Object.fromEntries(keys.map(key => [key, el(key).value.trim()]));
    save("/api/research/signals/" + lead.id + "/opening", {...payload, confirmed:true}, result => {
      el("job").href = "/jobs?view=all&job=" + encodeURIComponent(result.catalog_id);
      el("job").hidden = false;
      el("snapshot").hidden = true;
      el("url").value = "";
      clearDetails();
      el("confirm").checked = false;
      el("add").disabled = true;
      el("extra").open = false;
      message(result.added ? "Snapshot added to All jobs." : "Linked to the existing job. Earlier details were kept.");
      lead = null;
    });
  });
})();
