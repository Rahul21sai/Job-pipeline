/**
 * Executed in the original local tab using its existing activeTab grant.
 * No form answers or file bytes are posted to RoleTrail.
 */
export async function reservePortal(sourceUrl, reservation) {
  if (window !== window.top || location.href !== sourceUrl || location.protocol !== "http:" ||
      !["127.0.0.1", "localhost", "[::1]"].includes(location.hostname) ||
      location.pathname !== "/autofill" || location.hash ||
      [...new URL(sourceUrl).searchParams.keys()].join() !== "job" ||
      new URL(sourceUrl).searchParams.get("job") !== reservation.job) return false;
  const scripts = document.querySelectorAll('script#roletrail-autofill-packet[type="application/json"]:not([src])');
  if (scripts.length !== 1 || scripts[0].textContent.length > 8192) return false;
  const armed = JSON.parse(scripts[0].textContent || "null");
  if (armed?.schema !== "roletrail.autofill.v1" || armed.job?.id !== reservation.job ||
      armed.target !== reservation.target || armed.expires_at !== reservation.expires_at ||
      armed.expires_at <= Date.now() || armed.portal?.version_id !== reservation.version_id ||
      armed.portal?.pdf_sha256 !== reservation.pdf_sha256) return false;
  const reply = await fetch("/api/autofill/portal-reserve", {
    method:"POST", mode:"same-origin", redirect:"error", cache:"no-store",
    headers:{"Content-Type":"application/json", "X-RoleTrail":"local"},
    body:JSON.stringify(reservation), signal:AbortSignal.timeout(8000)
  });
  return reply.status === 200 && (await reply.json()).reserved === true;
}

/**
 * Serialized by chrome.scripting into the employer's top-level isolated world.
 * Limit V1 to native single-step Lever applications. Never attach, infer consent,
 * answer questions, bypass an employer challenge, or infer successful receipt.
 */
export async function portalForm(binding, token, phase, reviewedHash = "") {
  const {target, pdf_sha256:pdf, expires_at:expiry} = binding;
  const previous = globalThis.roleTrailPortalReview;
  if (phase !== "verify") globalThis.roleTrailPortalReview = undefined;
  const changed = "The form or approval changed. Review the application again.";
  const manual = "This form needs manual submission. Cancel preparation in Autofill, then use the employer page directly.";
  const blocked = error => ({error});
  const review = phase === "review";
  if (window !== window.top || !/^(?:review|verify|submit)$/.test(phase) ||
      !/^https:\/\/jobs(?:\.eu)?\.lever\.co\/[a-z0-9][a-z0-9._-]*\/[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}\/apply$/i.test(target) ||
      typeof token !== "string" || !token || !Number.isSafeInteger(expiry) ||
      !/^[a-f0-9]{64}$/.test(pdf)) return blocked(manual);
  if (!review && (previous?.token !== token || !previous || previous.digest !== reviewedHash ||
      previous.expires <= Date.now())) return blocked(changed);
  const visible = el => el.getClientRects().length &&
    !el.closest("[hidden],[inert],[aria-hidden=true]") &&
    el.checkVisibility({checkOpacity:true, checkVisibilityCSS:true});
  const sha = async bytes => Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)))
    .map(n => n.toString(16).padStart(2,"0")).join("");
  const singleLine = value => value.replace(/\s+/g," ").trim();
  function inspect() {
    if (location.href !== target || Date.now() >= expiry || globalThis.roleTrailPortalAttempted)
      return blocked(changed);
    if (document.querySelector('input[type="password"], [data-sitekey], [name*="captcha" i], iframe[title*="captcha" i], [id*="captcha" i], [class*="captcha" i], [src*="captcha" i], [src*="turnstile" i], [name*="turnstile" i]'))
      return blocked("Sign-in or verification detected. Cancel preparation in Autofill and finish manually on the employer page.");
    const candidates = Array.from(document.forms).filter(f => f.querySelector('input[type=file][name=resume]'));
    if (candidates.length !== 1) return blocked(manual);
    const form = candidates[0];
    if (form.action !== target || form.method !== "post" || form.enctype !== "multipart/form-data" ||
        !["", "_self"].includes(form.target) || form.noValidate || !visible(form) ||
        document.querySelector("base[target]") ||
        form.querySelector("iframe,[contenteditable=true],[role=combobox]:not(select),[role=listbox]:not(select)"))
      return blocked(manual);
    if (form.matches(":invalid") || form.querySelector('[aria-invalid="true"]'))
      return blocked("Complete all required fields and correct errors on the employer page first.");
    const nodes = Array.from(form.elements);
    const buttons = nodes.filter(n=>n.type === "submit" || n.type === "image");
    const submitter = buttons[0];
    if (nodes.length > 220 || buttons.length !== 1 || submitter.type !== "submit" ||
        !visible(submitter) || submitter.matches(":disabled,[aria-disabled=true],[formaction],[formmethod],[formenctype],[formtarget],[formnovalidate]") ||
        !/^(submit( (my )?application)?|apply( now)?)$/i.test(singleLine(submitter.innerText || submitter.value || "")))
      return blocked(manual);
    const rows = [], entries = [];
    let file, names = 0, emails = 0;
    for (const el of nodes) {
      if (!form.contains(el)) return blocked(manual);
      if (el.matches(":disabled,fieldset,output,button[type=button],input[type=button],input[type=reset]")) continue;
      if (el === submitter) {
        entries.push(["submit", el.name, el.value, el.innerText]);
        continue;
      }
      if (!el.matches("input,select,textarea") || !el.name ||
          !/^(hidden|text|email|tel|url|number|date|checkbox|radio|textarea|select-one|select-multiple|file)$/.test(el.type))
        return blocked(manual);
      if (el.type === "hidden") {
        if (/agree|consent|authorization|signature/i.test(el.name)) return blocked(manual);
        entries.push(["hidden",el.name,el.value]);
        continue;
      }
      const option = el.type === "radio" || el.type === "checkbox";
      if (el.type !== "file" && !visible(el) && !(option && Array.from(el.labels).some(visible)))
        return blocked(manual);
      const question = el.closest(".application-question")?.querySelector(".application-label");
      const label = singleLine(el.getAttribute("aria-label") ||
        Array.from(el.labels || [], l => l.innerText).join(" ") || question?.innerText || el.name);
      let value = el.value;
      if (el.type === "file") {
        if (el.name !== "resume" || file || el.multiple) return blocked(manual);
        file = el.files[0];
        if (!file || el.files.length !== 1 || !/\.pdf$/i.test(file.name) || !file.size ||
            file.size > 10 * 1024 * 1024)
          return blocked("Attach the approved résumé PDF to the employer form first.");
        value = file.name;
      } else if (el.type === "radio") {
        value = el.checked ? el.value : "";
      } else if (el.type === "checkbox") {
        value = el.checked ? "Checked" : "Unchecked";
      } else if (el.localName === "select") {
        value = Array.from(el.selectedOptions, o => o.text).join(", ");
      }
      const required = el.required || el.getAttribute("aria-required") === "true" || /[*✱∗]$/.test(label);
      const filled = option ? el.checked || (el.type === "radio" && nodes.some(
        n => n.type === "radio" && n.name === el.name && !n.matches(":disabled") && n.checked))
        : Boolean(el.value.trim());
      if (required && !filled) return blocked("Complete the required question on the employer form first.");
      if (el.name === "name" && el.type === "text" && filled) names++;
      if (el.name === "email" && ["email","text"].includes(el.type) &&
          /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value)) emails++;
      entries.push([el.type, el.name, label, required, value, el.value, el.checked,
        el.localName === "select" ? Array.from(el.selectedOptions, o => o.value) : null]);
      if (el.type !== "radio" || el.checked) rows.push([label, value || "Blank"]);
    }
    if (names !== 1 || emails !== 1 || !file)
      return blocked("Check the full name, email and attached résumé on a supported Lever form.");
    const data = JSON.stringify([target, pdf, expiry, entries]);
    if (data.length > 100_000) return blocked(manual);
    return {file, form, submitter, nodes, rows, data};
  }
  function sameControls(a,b) {
    return a.form === b.form && a.file === b.file && a.submitter === b.submitter &&
      a.nodes.length === b.nodes.length && a.nodes.every((node, i) => node === b.nodes[i]);
  }
  const snap = inspect();
  if (snap.error) return snap;
  if (!review && !sameControls(snap, previous)) return blocked(changed);
  if (await sha(await snap.file.arrayBuffer()) !== pdf)
    return blocked("The selected file differs from the approved résumé. Attach the exact approved PDF.");
  const digest = await sha(new TextEncoder().encode(snap.data));
  // The document can change while hashing the attachment. Repeat all checks
  // synchronously immediately before the native, validation-preserving action.
  const final = inspect();
  if (final.error || snap.data !== final.data || !sameControls(snap, final)) return blocked(changed);
  if (review) {
    const {form, file, submitter, nodes} = final;
    const expires = Math.min(expiry, Date.now() + 90_000);
    globalThis.roleTrailPortalReview = {form,file,submitter,nodes,token,digest,expires};
    // A popup may close without notifying this tab. Release references on expiry.
    setTimeout(() => {
      if (globalThis.roleTrailPortalReview?.token === token) globalThis.roleTrailPortalReview = undefined;
    }, Math.max(0, expires - Date.now()));
    return {rows:final.rows, digest, expires};
  }
  if (previous.expires <= Date.now() || digest !== previous.digest) return blocked(changed);
  if (phase === "verify") return {ready:true};
  globalThis.roleTrailPortalAttempted = true;
  HTMLFormElement.prototype.requestSubmit.call(final.form, final.submitter);
  return {attempted:true};
}
