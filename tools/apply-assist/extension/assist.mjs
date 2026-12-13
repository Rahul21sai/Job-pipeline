/** Only exact, top-level ATS job/application pages. A custom domain is never inferred. */
export function supportedPage(raw) {
  let u;
  try { u = new URL(raw); } catch { return false; }
  if (u.protocol !== "https:" || u.username || u.password || u.port) return false;
  const slug = "[a-z0-9][a-z0-9._-]*";
  const uuid = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
  const rules = [
    [["boards.greenhouse.io", "boards.eu.greenhouse.io", "job-boards.greenhouse.io", "job-boards.eu.greenhouse.io"], new RegExp("^/" + slug + "/jobs/[0-9]+/?$", "i")],
    [["jobs.lever.co", "jobs.eu.lever.co"], new RegExp("^/" + slug + "/" + uuid + "/apply/?$", "i")],
    [["jobs.ashbyhq.com"], new RegExp("^/" + slug + "/" + uuid + "/application/?$", "i")]
  ];
  return rules.some(([hosts, path]) => hosts.includes(u.hostname) && path.test(u.pathname));
}

/** Self-contained because Chromium serializes only this function into the isolated world. */
export function inspectOrFill(expectedUrl, values, write = false, token = null, expiresAt = null) {
  if (window !== window.top || location.href !== expectedUrl)
    return {error: "The application page changed. Reopen the assistant."};
  if (expiresAt !== null && Date.now() >= expiresAt)
    return {error: "Prepared details expired. Prepare them again in RoleTrail."};
  const saved = globalThis.roleTrailFormReview;
  globalThis.roleTrailFormReview = undefined;
  if (write && token && saved?.token !== token)
    return {error: "The application review expired. Preview the fields again."};
  const aliases = new Map(Object.entries({
    "first name":"first", "given name":"first", "last name":"last", "family name":"last",
    "surname":"last", "full name":"full", "legal full name":"full", "email":"email",
    "email address":"email", "e-mail":"email", "e-mail address":"email", "phone":"phone",
    "phone number":"phone", "mobile number":"phone", "mobile phone":"phone", "mobile phone number":"phone",
    "linkedin profile":"linkedin", "linkedin profile url":"linkedin", "linkedin url":"linkedin", "linkedin":"linkedin",
    "github profile":"github", "github profile url":"github", "github url":"github", "github":"github",
    "portfolio":"portfolio", "portfolio url":"portfolio", "portfolio website":"portfolio",
    "personal website":"portfolio", "website":"portfolio", "website url":"portfolio",
    "city":"city", "current city":"city", "city of residence":"city"
  }));
  const fields = ["first", "last", "full", "email", "phone", "linkedin", "github", "portfolio", "city"];
  const flat = text => String(text || "").toLowerCase().replace(/\s+/g, " ").replace(/(?:\s*[*✱∗:])+\s*$/, "").trim();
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
    if (!["text","email","tel","url"].includes(el.type) || !visible(el) ||
        el.matches(":disabled") || el.readOnly || el.getAttribute("aria-disabled") === "true" ||
        el.getAttribute("aria-readonly") === "true") return null;
    const hints = [el.name, el.id, el.getAttribute("autocomplete")];
    for (let group = el.closest("fieldset, [role='group']"); group;
        group = group.parentElement?.closest("fieldset, [role='group']")) {
      hints.push(group.getAttribute("aria-label"), group.querySelector(":scope > legend")?.textContent);
    }
    if (/refer(e|r)|emergency|manager|supervisor|guardian|recruiter|previous employer|contact person|other person|beneficiar|dependen|billing|shipping|confirm|password|security|relocat|preferred.location|birth|my.company/i.test(hints.join(" "))) return null;
    const text = Array.from(el.labels || []).map(l => l.textContent);
    const ids = (el.getAttribute("aria-labelledby") || "").trim().split(/\s+/).filter(Boolean);
    if (ids.length) text.push(ids.map(id => document.getElementById(id)?.textContent || "").join(" "));
    if (el.hasAttribute("aria-label")) text.push(el.getAttribute("aria-label"));
    const keys = text.map(flat).filter(Boolean).map(t => t === "name" && el.autocomplete === "name" ? "full" : aliases.get(t));
    if (!keys.length || keys.some(k=>!k || k!==keys[0])) return null;
    const key = keys[0];
    if (["combobox","listbox"].includes(el.getAttribute("role")) || el.hasAttribute("aria-autocomplete") ||
        el.hasAttribute("list")) return null;
    if (key === "city" && (el.type !== "text" ||
        (el.autocomplete && !["address-level2","on","off"].includes(el.autocomplete)))) return null;
    if (el.type === "url" && !["linkedin","github","portfolio"].includes(key)) return null;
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
  const reviewed = new Map();
  for (const key of fields) {
    if (write && token && !Object.hasOwn(values, key)) continue;
    const candidates = forms[0].filter(([,k])=>k===key).map(([el])=>el);
    const el = candidates[0];
    if (!candidates.length) {result[key] = "not found"; continue;}
    if (candidates.length !== 1) {result[key] = "ambiguous — skipped"; continue;}
    if (el.value !== "") {result[key] = "already filled — unchanged"; continue;}
    const value = typeof values?.[key] === "string" ? values[key].trim() : "";
    if (!value || value.length > 254 || /[\u0000-\u001f\u007f]/.test(value)) {result[key] = "no usable value supplied"; continue;}
    if (["linkedin","github","portfolio"].includes(key)) {
      let url;
      try { url = new URL(value); } catch { /* handled by the eligibility check below */ }
      const invalid = !url || !["http:","https:"].includes(url.protocol) || url.username || url.password || /\s/.test(value) ||
        (key === "linkedin" && (!/^(?:[a-z]{2}\.|www\.)?linkedin\.com$/.test(url.hostname) || !/^\/in\/[a-z0-9_%.-]+\/?$/i.test(url.pathname))) ||
        (key === "github" && (!/^(www\.)?github\.com$/.test(url.hostname) || !/^\/[a-z0-9][a-z0-9-]*\/?$/i.test(url.pathname)));
      if (invalid) {result[key] = "enter a profile or portfolio URL"; continue;}
    }
    if (key === "email" && !/^[^\s@]+@[^\s@]+$/.test(value)) {result[key] = "enter an email address"; continue;}
    if (el.maxLength >= 0 && value.length > el.maxLength) {result[key] = "too long — skipped"; continue;}
    if (!write) {reviewed.set(key, {el, form:el.form}); result[key] = "ready"; continue;}
    if (location.href !== expectedUrl || (expiresAt !== null && Date.now() >= expiresAt))
      return {fields:result, error:"The page changed or the prepared details expired. Check the employer form."};
    if (token) {
      const approved = saved.fields.get(key);
      if (approved?.el !== el || approved?.form !== el.form || !el.isConnected || fieldKey(el) !== key) {
        result[key] = "field changed — preview again";
        continue;
      }
      const matches = Array.from(el.form.querySelectorAll("input")).filter(candidate => candidate.form === el.form && fieldKey(candidate) === key);
      if (matches.length !== 1) {result[key] = "ambiguous — skipped"; continue;}
    }
    const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
    set.call(el, value);
    el.dispatchEvent(new Event("input", {bubbles:true}));
    el.dispatchEvent(new Event("change", {bubbles:true}));
    result[key] = el.isConnected && el.value === value ? "filled — review on page" : "page changed value — review manually";
  }
  if (!write && token) globalThis.roleTrailFormReview = {token, fields:reviewed};
  return {fields: result};
}

/** Strip tracking and referral parameters. Do not inject into portals, inboxes or arbitrary tabs. */
export function captureTarget(raw) {
  let url;
  try { url = new URL(raw); } catch { return null; }
  if (url.protocol !== "https:" || url.username || url.password || url.port ||
      url.pathname.length > 1500 || /%|\\|\/\/|\.\./.test(url.pathname) ||
      url.pathname.split("/").some(part => part && !/^[a-zA-Z0-9][\w.-]{0,150}$/.test(part))) return null;
  const {hostname:host, pathname:path} = url;
  const rules = [
    [/^(?:job-)?boards(?:\.eu)?\.greenhouse\.io$/, /^\/[\w.-]+\/jobs\/(\d{1,18})\/?$/],
    [/^(?:jobs(?:\.eu)?\.lever\.co|jobs\.ashbyhq\.com)$/, /^\/[\w.-]+\/([a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})\/?$/i],
    [/^[a-z0-9-]+\.wd\d+\.myworkdayjobs\.com$/, /^\/(?:[a-z]{2}-[A-Z]{2}\/)?[\w.-]+\/job\/(?:[\w.-]+\/){0,3}[\w.-]*_([a-zA-Z-]{0,10}\d[a-zA-Z0-9-]{1,70})\/?$/],
    [/^(?:www\.)?amazon\.jobs$/, /^\/(?:[a-z]{2}\/)?jobs\/(\d{4,18})(?:\/[\w-]+)?\/?$/]
  ];
  for (const [domain, route] of rules) {
    const match = domain.test(host) && path.match(route);
    if (match) return {url:url.origin + path, id:match[1]};
  }
  return null;
}

/** Runs only after a click on an allowed employer posting. Never serialize a page or form. */
export function readJob(expectedUrl) {
  if (window !== window.top || location.href !== expectedUrl || document.querySelector("input[type=password]"))
    return null;
  const skip = "form,input,textarea,button,select,option,script,style,iframe,noscript,template,dialog,[contenteditable],[role=form],[role=textbox],[hidden],[inert],[aria-hidden=true]";
  function visible(el) {
    return !el.closest(skip) && (!el.checkVisibility ||
      el.checkVisibility({checkOpacity:true, checkVisibilityCSS:true})) &&
      getComputedStyle(el).visibility === "visible" && el.getClientRects().length > 0;
  }
  function read(selectors, limit) {
    for (const selector of selectors) {
      const elements = document.querySelectorAll(selector);
      if (elements.length !== 1 || !visible(elements[0])) continue;
      const walker = document.createTreeWalker(elements[0], NodeFilter.SHOW_TEXT);
      const parts = [];
      let remaining = limit;
      for (let n = walker.nextNode(), i = 0; n && remaining > 0 && i < 1500; n = walker.nextNode(), i++) {
        if (!visible(n.parentElement)) continue;
        const text = n.nodeValue.slice(0, remaining).replace(/\s+/g," ").trim();
        if (!text) continue;
        if (parts.length) remaining--;
        parts.push(text.slice(0, remaining));
        remaining -= text.length;
      }
      if (parts.length) return parts.join(" ");
    }
    return "";
  }
  const title = read(['[data-automation-id="jobPostingHeader"]','[itemprop="title"]',
    ".posting-headline h2", ".app-title", "main h1", "h1"], 420);
  if (!title) return null;
  const company = read(['[itemprop="hiringOrganization"] [itemprop="name"]', ".company-name",
    '[data-automation-id="companyName"]', ".companyName"], 200);
  const locationText = read(['[itemprop="jobLocation"]', '[data-automation-id="locations"] dd',
    ".posting-categories .location", ".job__location", ".location"], 300);
  const requirements = read(['[data-automation-id="jobPostingDescription"]',
    '[itemprop="description"]', ".job__description", ".section-wrapper.page-full-width",
    ".job-description", "#job_description", "#content", ".posting-page .content"], 3000);
  return {title, company, location:locationText, requirements};
}
