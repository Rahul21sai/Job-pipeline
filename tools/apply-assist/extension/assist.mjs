/** Only exact, top-level ATS job/application pages. A custom domain is never inferred. */
export function supportedPage(raw) {
  let u;
  try { u = new URL(raw); } catch { return false; }
  if (u.protocol !== "https:" || u.username || u.password || u.port) return false;
  const slug = "[a-z0-9][a-z0-9._-]*";
  const uuid = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
  const rules = [
    [["boards.greenhouse.io", "job-boards.greenhouse.io", "job-boards.eu.greenhouse.io"], new RegExp("^/" + slug + "/jobs/[0-9]+/?$", "i")],
    [["jobs.lever.co", "jobs.eu.lever.co"], new RegExp("^/" + slug + "/" + uuid + "/apply/?$", "i")],
    [["jobs.ashbyhq.com"], new RegExp("^/" + slug + "/" + uuid + "/application/?$", "i")]
  ];
  return rules.some(([hosts, path]) => hosts.includes(u.hostname) && path.test(u.pathname));
}

/** Self-contained because Chromium serializes only this function into the isolated world. */
export function inspectOrFill(expectedUrl, values, write = false) {
  if (window !== window.top || location.href !== expectedUrl)
    return {error: "The application page changed. Reopen the assistant."};
  const aliases = new Map(Object.entries({
    "first name":"first", "given name":"first", "last name":"last", "family name":"last",
    "surname":"last", "full name":"full", "legal full name":"full", "email":"email",
    "email address":"email", "e-mail":"email", "e-mail address":"email", "phone":"phone",
    "phone number":"phone", "mobile number":"phone"
  }));
  const fields = ["first", "last", "full", "email", "phone"];
  const flat = text => String(text || "").toLowerCase().replace(/\s+/g, " ").replace(/\s*[*:]+\s*$/, "").trim();
  const visible = element => {
    if (element.closest("[hidden],[inert],[aria-hidden='true']")) return false;
    if (element.checkVisibility && !element.checkVisibility({checkOpacity:true, checkVisibilityCSS:true})) return false;
    for (let p=element; p; p=p.parentElement) {
      const s = getComputedStyle(p);
      if (s.display === "none" || s.visibility !== "visible" || Number(s.opacity) === 0) return false;
    }
    const rect = element.getBoundingClientRect();
    return rect.width > 2 && rect.height > 2;
  };
  function fieldKey(el) {
    if (!["text","email","tel"].includes(el.type) || !visible(el) || el.matches(":disabled") || el.readOnly) return null;
    const group = el.closest("fieldset, [role='group']");
    const legend = group?.querySelector(":scope > legend")?.textContent || "";
    const hints = [el.name, el.id, el.getAttribute("autocomplete"), group?.getAttribute("aria-label"), legend];
    if (/refer(e|r)|emergency|manager|supervisor|guardian|recruiter|previous employer|contact person|other person/i.test(hints.join(" "))) return null;
    const text = Array.from(el.labels || []).map(l => l.textContent);
    const ids = (el.getAttribute("aria-labelledby") || "").trim().split(/\s+/).filter(Boolean);
    if (ids.length) text.push(ids.map(id => document.getElementById(id)?.textContent || "").join(" "));
    if (el.hasAttribute("aria-label")) text.push(el.getAttribute("aria-label"));
    const keys = text.map(flat).filter(Boolean).map(t => t === "name" && el.autocomplete === "name" ? "full" : aliases.get(t));
    if (!keys.length || keys.some(k=>!k || k!==keys[0])) return null;
    const key = keys[0];
    if ((el.type === "email" && key !== "email") || (el.type === "tel" && key !== "phone")) return null;
    return key;
  }
  const forms = [];
  for (const f of document.forms) {
    const entries = Array.from(f.querySelectorAll("input")).filter(el => el.form === f)
      .map(el => [el, fieldKey(el)]).filter(([,key])=>key);
    if (entries.some(([,k])=>k==="email") && entries.some(([,k])=>["first","last","full"].includes(k))) forms.push(entries);
  }
  if (forms.length !== 1) return {error: forms.length ? "Multiple possible application forms. Fill this page manually." : "No supported visible contact form found. Fill the page manually."};
  const result = {};
  for (const key of fields) {
    const candidates = forms[0].filter(([,k])=>k===key).map(([el])=>el);
    const el = candidates[0];
    if (!candidates.length) {result[key] = "not found"; continue;}
    if (candidates.length !== 1) {result[key] = "ambiguous — skipped"; continue;}
    if (el.value !== "") {result[key] = "already filled — unchanged"; continue;}
    const value = typeof values?.[key] === "string" ? values[key].trim() : "";
    if (!value || value.length > 254 || /[\u0000-\u001f\u007f]/.test(value)) {result[key] = "no usable value supplied"; continue;}
    if (el.maxLength >= 0 && value.length > el.maxLength) {result[key] = "too long — skipped"; continue;}
    if (!write) {result[key] = "ready"; continue;}
    const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
    set.call(el, value);
    el.dispatchEvent(new Event("input", {bubbles:true}));
    el.dispatchEvent(new Event("change", {bubbles:true}));
    result[key] = el.isConnected && el.value === value ? "filled — review on page" : "page changed value — review manually";
  }
  return {fields: result};
}
