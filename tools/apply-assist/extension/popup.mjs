import {supportedPage, inspectOrFill, captureTarget, readJob} from "./assist.mjs";
import {labels, localJob, readPacket, validatePacket} from "./packet.mjs";

import {portalForm, reservePortal} from "./portal.mjs";

const $ = id => document.getElementById(id);
const keys = Object.keys(labels);
const storagePrefix = "prepared:";
let target, sourceId, packet, review, expiryTimer;
let portalReview, portalTimer;
let pageChanged = false;
let revision = 0;
let busy = false;

function resetReview() {
  resetPortal();
  revision += 1;
  review = undefined;
  $("fill").disabled = true;
  $("results").replaceChildren();
}

function status(message) { $("summary").textContent = message; }

function showPacket(current) {
  $("portal").hidden = Boolean(sourceId) || !current || !currentPortal(current);
  $("job").hidden = $("posting").hidden = $("forget").hidden = !current;
  $("job").textContent = current ? current.job.title + " · " + current.job.company : "";
  $("posting").textContent = current?.target || "";
  $("open").hidden = !current || !sourceId;
  $("open").disabled = !current || !sourceId;
}

function showManual() {
  $("details").hidden = false;
  $("profile").open = true;
  $("guidance").textContent = "Enter the details you want to place on this application. The site may save edits as you fill.";
}

function usePacket(current) {
  packet = current;
  showPacket(current);
  clearTimeout(expiryTimer);
  expiryTimer = setTimeout(() => forget("Prepared details expired."), current.expires_at - Date.now());
}

async function forget(message) {
  clearTimeout(expiryTimer);
  packet = undefined;
  resetReview();
  showPacket();
  for (const key of keys) {
    $(key).value = "";
    $(key).readOnly = false;
  }
  if (!sourceId && supportedPage(target?.url)) showManual();
  status(message);
  if (target && !sourceId) await chrome.storage.session.remove(storagePrefix + target.id);
}

async function sameTab() {
  const now = await chrome.tabs.get(target.id);
  return !pageChanged && now.url === target.url;
}

function display(answer, values, write) {
  $("results").replaceChildren();
  const message = review ? "Select the fields you want to fill. The site may save edits as you fill."
    : write ? "Check the result on the employer page." : "No fields are ready to fill.";
  status(answer.error || message);
  for (const [key, result] of Object.entries(answer.fields || {})) {
    if (!Object.hasOwn(labels, key)) continue;
    const li = document.createElement("li");
    if (result === "ready" && review) {
      const label = document.createElement("label");
      const box = document.createElement("input");
      box.type = "checkbox";
      const value = document.createElement("span");
      value.textContent = labels[key] + " · " + values[key];
      box.addEventListener("change", () => {
        if (!review) return;
        if (box.checked) review.selected.add(key);
        else review.selected.delete(key);
        $("fill").disabled = !review.selected.size;
      });
      const source = document.createElement("small");
      const original = packet?.values[key];
      source.textContent = !packet ? "Entered in this popup"
        : values[key] === original ? "Saved contact profile · " + labels[key]
        : original ? "Edited here · Profile has “" + original + "”" : "Entered here · No saved value";
      const edit = document.createElement("button");
      edit.type = "button";
      edit.className = "edit";
      edit.textContent = "Edit " + labels[key].toLowerCase();
      edit.addEventListener("click", () => {
        resetReview();
        $("profile").open = true;
        $(key).readOnly = false;
        $(key).focus();
        status("This correction applies to the current popup only. Preview again to select fields.");
      });
      label.append(box, value);
      li.append(label, source, edit);
    } else {
      li.textContent = labels[key] + " — " + result;
    }
    $("results").append(li);
  }
}

async function run(write) {
  if (busy || !supportedPage(target?.url) || (write && !review?.selected.size)) return;
  const approved = review;
  const current = packet;
  resetReview();
  const started = revision;
  busy = true;
  $("preview").disabled = true;
  try {
    if (!await sameTab() || started !== revision) throw new Error("The tab changed.");
    if (current && (!validatePacket(current, current.job.id) || current.target !== target.url)) {
      await forget("Prepared details expired or belong to another posting.");
      return;
    }
    if (!write && !keys.every(key => $(key).reportValidity())) return;
    const values = write
      ? Object.fromEntries([...approved.selected].map(key => [key, approved.values[key]]))
      : Object.fromEntries(keys.map(key => [key, $(key).value.trim()]));
    if (!write && current && !validatePacket({...current, values}, current.job.id)) {
      status("Check your edited contact details, then preview again.");
      return;
    }
    const token = write ? approved.token : crypto.randomUUID();
    const [result] = await chrome.scripting.executeScript({
      target:write ? {tabId:target.id,documentIds:[approved.documentId]} : {tabId:target.id,frameIds:[0]},
      world:"ISOLATED", func:inspectOrFill, args:[target.url, values, write, token, current?.expires_at || null]
    });
    if (started !== revision) return;
    const answer = result?.result || {error:"Could not read this application."};
    if (!write && result?.documentId && Object.values(answer.fields || {}).includes("ready")) {
      review = {documentId:result.documentId, selected:new Set(), values, token};
    }
    display(answer, values, write);
  } catch {
    if (started === revision) status("The page changed or access is unavailable. Reopen the assistant or fill manually.");
  } finally {
    busy = false;
    $("preview").disabled = false;
  }
}

$("import").addEventListener("click", async () => {
  if (!sourceId || busy) return;
  busy = true;
  $("import").disabled = true;
  clearTimeout(expiryTimer);
  packet = undefined;
  showPacket();
  status("");
  const started = revision;
  try {
    if (!await sameTab() || started !== revision) throw new Error("The tab changed.");
    const [response] = await chrome.scripting.executeScript({
      target:{tabId:target.id,frameIds:[0]}, world:"ISOLATED", func:readPacket, args:[target.url]
    });
    if (started !== revision) return;
    const current = validatePacket(JSON.parse(response?.result || "null"), sourceId);
    if (!current) {
      status("Prepare fresh details for this posting in RoleTrail, then try again.");
      return;
    }
    if (current.portal) {
      if (!response.documentId) throw new Error();
      current.source = {tabId:target.id, documentId:response.documentId, url:target.url};
    }
    usePacket(current);
    status("Verify the posting and employer address before opening the form.");
  } catch {
    status("Could not read prepared details. Return to the RoleTrail Autofill screen and prepare them again.");
  } finally {
    busy = false;
    $("import").disabled = false;
  }
});

$("open").addEventListener("click", async () => {
  if (busy || !sourceId || !packet) return;
  busy = true;
  $("open").disabled = $("forget").disabled = true;
  const current = packet;
  let employer;
  try {
    if (!await sameTab() || current !== packet || !validatePacket(current, sourceId)) {
      await forget("The source tab changed or the prepared details expired.");
      return;
    }
    employer = await chrome.tabs.create({active:false, url:"about:blank"});
    if (!await sameTab() || current !== packet || !validatePacket(current, sourceId)) throw new Error("Prepared details changed.");
    await chrome.storage.session.set({[storagePrefix + employer.id]:current});
    if (!await sameTab() || current !== packet || !validatePacket(current, sourceId)) throw new Error("Prepared details changed.");
    await chrome.tabs.update(employer.id, {url:current.target, active:true});
  } catch {
    if (employer?.id != null) {
      await Promise.allSettled([chrome.storage.session.remove(storagePrefix + employer.id), chrome.tabs.remove(employer.id)]);
    }
    status("Could not open the employer form. Reopen the assistant or use the employer link manually.");
  } finally {
    busy = false;
    $("open").disabled = !packet;
    $("forget").disabled = false;
  }
});

for (const key of keys) $(key).addEventListener("input", () => {
  resetReview();
  status("Preview your updated details.");
});
$("preview").addEventListener("click", () => run(false));
$("fill").addEventListener("click", () => run(true));
$("forget").addEventListener("click", () => forget("Prepared details removed."));
chrome.tabs.onUpdated.addListener((id, change) => {
  if (id !== target?.id || !("url" in change || change.status === "loading")) return;
  pageChanged = true;
  $("capture").hidden = true;
  $("copy-manual").value = "";
  for (const key of captureKeys) $("capture-" + key).value = "";
  if (packet) void forget("The page changed. Reopen the assistant.");
  else {
    resetReview();
    showPacket();
    status("The page changed. Reopen the assistant.");
  }
});

function resetPortal(message = "") {
  clearTimeout(portalTimer);
  portalReview = undefined;
  $("portal-confirm").hidden = true;
  $("portal-check").checked = false;
  $("portal-submit").disabled = true;
  $("portal-fields").replaceChildren();
  $("portal-job").textContent = $("portal-url").textContent = $("portal-file").textContent = "";
  $("portal-status").textContent = message;
}

function portalBinding(current) {
  return {target:current.target, expires_at:current.expires_at, ...current.portal};
}

function currentPortal(current) {
  return !pageChanged && current === packet && current?.portal &&
    current.target === target.url && validatePacket(current, current.job.id) &&
    localJob(current.source?.url) === current.job.id && Number.isInteger(current.source.tabId) &&
    current.source.tabId !== target.id && typeof current.source.documentId === "string" &&
    Boolean(current.source.documentId);
}

async function checkForm(current, phase, approved) {
  if (!currentPortal(current) || !await sameTab() || !currentPortal(current))
    throw new Error();
  const [response] = await chrome.scripting.executeScript({
    target:phase === "review" ? {tabId:target.id,frameIds:[0]}
      : {tabId:target.id,documentIds:[approved.documentId]},
    world:"ISOLATED", func:portalForm,
    args:[portalBinding(current), approved.token, phase, approved.digest || ""]
  });
  if (!response?.documentId || !response.result) throw new Error();
  return {...response.result, documentId:response.documentId};
}

$("portal-preview").addEventListener("click", async () => {
  if (busy || !currentPortal(packet)) return;
  const current = packet;
  resetReview();
  const start = revision;
  busy = $("portal-preview").disabled = true;
  $("portal-status").textContent = "Checking the form and matching the attached PDF…";
  try {
    const token = crypto.randomUUID();
    const result = await checkForm(current, "review", {token});
    if (!currentPortal(current) || start !== revision) return;
    if (result.error) return resetPortal(result.error);
    if (!result.rows?.length || !Number.isSafeInteger(result.expires) ||
        !/^[a-f0-9]{64}$/.test(result.digest)) throw new Error();
    $("portal-job").textContent = current.job.company + " · " + current.job.title;
    $("portal-url").textContent = current.target;
    for (const [field,value] of result.rows) {
      const dt = document.createElement("dt"), dd = document.createElement("dd");
      dt.textContent = field;
      dd.textContent = value;
      $("portal-fields").append(dt,dd);
    }
    $("portal-file").textContent = "PDF verified · Approved version " + current.portal.version_id +
      ". Check all answers on the employer page. This action cannot be undone.";
    $("portal-status").textContent = "";
    $("portal-confirm").hidden = false;
    portalReview = {token, documentId:result.documentId, digest:result.digest, expires:result.expires};
    portalTimer = setTimeout(() => resetPortal("The review expired. Review the form again."),
      Math.max(0, result.expires - Date.now()));
  } catch {
    if (start === revision) resetPortal("Unable to verify this form. Check it on the employer page.");
  } finally {
    busy = $("portal-preview").disabled = false;
  }
});

$("portal-check").addEventListener("change", () => {
  $("portal-submit").disabled = busy || !portalReview || !$("portal-check").checked;
});
$("portal-submit").addEventListener("click", async () => {
  const approved = portalReview, current = packet;
  if (busy || !approved || !currentPortal(current) || !$("portal-check").checked ||
      $("portal-submit").disabled || Date.now() >= approved.expires) return;
  busy = $("portal-preview").disabled = true;
  resetReview();
  const start = revision;
  const stillApproved = () => start === revision && currentPortal(current) && Date.now() < approved.expires;
  let reserving = false;
  $("portal-status").textContent = "Rechecking this application…";
  try {
    const verified = await checkForm(current, "verify", approved);
    if (!verified.ready || !stillApproved()) throw new Error();
    const {tabId, documentId, url} = current.source;
    const reservation = {...portalBinding(current), job:current.job.id, form_sha256:approved.digest};
    reserving = true;
    const [reply] = await chrome.scripting.executeScript({
      target:{tabId, documentIds:[documentId]}, world:"ISOLATED", func:reservePortal, args:[url,reservation]
    });
    if (reply?.result !== true || !stillApproved()) throw new Error();
    const result = await checkForm(current, "submit", approved);
    if (!result.attempted) throw new Error();
    await forget("Submit requested once. Check the employer’s confirmation, then return to Autofill to record the result.");
  } catch {
    if (reserving) {
      await forget("Check the employer page and RoleTrail Autofill before retrying. No automatic retry will run.");
    } else if (start === revision) {
      resetPortal("The application changed or expired. Review the completed form again.");
    }
  } finally {
    busy = $("portal-preview").disabled = false;
  }
});

const captureKeys = ["url", "title", "company", "location", "requirements"];
let capturedUrl = "";
function changedCapture() {
  const posting = captureTarget($("capture-url").value);
  $("capture-id").textContent = posting ? "Posting ID · " + posting.id : "Save as a research link for verification.";
  $("capture-status").textContent = "";
  $("copy-manual").value = "";
  $("copy-manual").hidden = $("local-import").hidden = true;
}
function populateCapture(info = {}) {
  capturedUrl = info.url || "";
  for (const key of captureKeys) $("capture-" + key).value = info[key] || "";
  $("capture-fields").hidden = false;
  changedCapture();
}
for (const key of captureKeys.slice(1)) $("capture-" + key).addEventListener("input", changedCapture);
$("capture-url").addEventListener("input", () => {
  const url = $("capture-url").value.trim();
  if (capturedUrl && capturedUrl !== url) {
    populateCapture({url});
    capturedUrl = "";
    $("capture-status").textContent = "The job link changed. Enter the new posting details.";
  } else changedCapture();
});
$("capture-url").addEventListener("change", () => { capturedUrl = $("capture-url").value.trim(); });
$("paste-job").addEventListener("click", () => {
  populateCapture(captureTarget(target?.url) || {});
  $("capture-status").textContent = "Paste the public URL, title and relevant job text.";
  $("capture-url").focus();
});
$("read-job").addEventListener("click", async () => {
  const posting = captureTarget(target?.url);
  if (busy || pageChanged || !posting) return;
  busy = $("read-job").disabled = $("paste-job").disabled = true;
  $("capture-fields").hidden = true;
  changedCapture();
  $("capture-status").textContent = "Reading posting…";
  try {
    if (!await sameTab()) throw new Error();
    const [response] = await chrome.scripting.executeScript({
      target:{tabId:target.id,frameIds:[0]}, world:"ISOLATED", func:readJob, args:[target.url]
    });
    if (!await sameTab() || !response?.result?.title) throw new Error();
    populateCapture({...response.result, url:posting.url});
    $("capture-status").textContent = response.result.requirements
      ? "Check the extracted details. The description may be shortened."
      : "Paste the job description to complete this preview.";
  } catch {
    if (!pageChanged) {
      populateCapture(posting);
      $("capture-status").textContent = "Could not read a single public listing. Enter the details manually.";
    }
  } finally {
    busy = $("read-job").disabled = $("paste-job").disabled = false;
  }
});
$("copy-job").addEventListener("click", async () => {
  if (pageChanged || busy || $("capture-fields").hidden) return;
  if (!["capture-url", "capture-title"].every(id => $(id).reportValidity())) return;
  const fields = Object.fromEntries(captureKeys.map(key => [key, $("capture-" + key).value.trim()]));
  let url;
  try {
    url = new URL(fields.url);
    if (url.protocol !== "https:" || url.username || url.password || url.port ||
        !url.hostname.includes(".") || /(?:^|\.)localhost$|\.local$|\.\d+$/.test(url.hostname) ||
        !fields.title) throw new Error();
  } catch {
    $("capture-status").textContent = "Provide a job title and a public HTTPS address.";
    return;
  }
  // Keep only narrowly scoped public job IDs. Show changed URLs before copying.
  const clean = new URL(url.origin + url.pathname);
  for (const [key, value] of url.searchParams) {
    if (/^(?:jk|jobid|job_id|gh_jid|currentJobId)$/i.test(key) && /^[a-z0-9_-]{1,80}$/i.test(value))
      clean.searchParams.set(key, value);
  }
  if (url.href !== clean.href) {
    capturedUrl = $("capture-url").value = clean.href;
    changedCapture();
    $("capture-status").textContent = "Extra link parameters removed. Check this address and choose Copy again.";
    return;
  }
  const payload = JSON.stringify({schema:"roletrail.capture.v1", ...fields});
  $("local-import").hidden = false;
  try {
    await navigator.clipboard.writeText(payload);
    if (!pageChanged) $("capture-status").textContent = "Copied. Paste in RoleTrail under Autofill → Capture a job. The link below uses port 8765.";
  } catch {
    if (pageChanged) return;
    $("copy-manual").value = payload;
    $("copy-manual").hidden = false;
    $("copy-manual").focus();
    $("copy-manual").select();
    $("capture-status").textContent = "Use your browser’s Copy command, then paste in RoleTrail under Autofill → Capture a job.";
  }
});

try {
  [target] = await chrome.tabs.query({active:true,currentWindow:true});
  sourceId = localJob(target?.url);
  const stored = await chrome.storage.session.get(null);
  const expired = Object.keys(stored).filter(key => key.startsWith(storagePrefix) &&
    !validatePacket(stored[key], stored[key]?.job?.id));
  if (expired.length) await chrome.storage.session.remove(expired);
  if (!sourceId && !pageChanged) {
    $("capture").hidden = false;
    $("capture").open = !supportedPage(target?.url);
    if (!captureTarget(target?.url)) {
      $("read-job").hidden = true;
      $("capture-note").textContent = "Use a public listing link and paste the description. This page will not be read.";
    }
  }
  if (sourceId) {
    $("site").textContent = "RoleTrail Autofill · " + new URL(target.url).host;
    $("source").hidden = false;
  } else if (supportedPage(target?.url)) {
    $("site").textContent = "Application host · " + new URL(target.url).hostname;
    const saved = stored[storagePrefix + target.id];
    const current = validatePacket(saved, saved?.job?.id);
    if (!pageChanged && current?.target === target.url) {
      if (current.portal) current.source = saved.source;
      usePacket(current);
      $("details").hidden = false;
      $("guidance").textContent = "Preview the available fields and select what you want to fill.";
      for (const key of keys) {
        $(key).value = current.values[key];
        $(key).readOnly = true;
      }
    } else {
      if (saved) {
        await chrome.storage.session.remove(storagePrefix + target.id);
        status("Prepared details expired or belong to another posting. You can enter details manually.");
      }
      showManual();
    }
  } else {
    if (target && stored[storagePrefix + target.id]) await chrome.storage.session.remove(storagePrefix + target.id);
    $("site").textContent = "Use a public posting for capture. Open a supported employer form to fill contact fields.";
  }
} catch {
  $("site").textContent = "This tab cannot be read. Use the employer form directly.";
}
