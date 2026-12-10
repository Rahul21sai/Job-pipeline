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
    prepare.disabled = busy || dirty || !Object.values(savedValues).some(Boolean);
  }

  function clearPacket() {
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
      headers: {"Content-Type": "application/json"},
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
    byId("job-review").hidden = !supported;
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
      message("profile-status", "Contact profile saved on this computer.");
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
      description.textContent = value;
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
      message("packet-status", "These details expired. Prepare autofill again to continue.");
    }, Math.max(0, packet.expires_at - Date.now()));
  }

  prepare.addEventListener("click", async () => {
    if (!supported || prepare.disabled) return;
    clearPacket();
    fieldset.disabled = busy = true;
    updateControls();
    message("packet-status", "Preparing contact details…");
    try {
      displayPacket(await api("packet", {job: opening.dataset.job}));
    } catch (error) {
      clearPacket();
      message("packet-status", error.message, true);
    } finally {
      fieldset.disabled = busy = false;
      updateControls();
    }
  });

  addEventListener("pagehide", clearPacket);
  loadProfile();
})();
