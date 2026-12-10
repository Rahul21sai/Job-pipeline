import {supportedPage, inspectOrFill} from "./assist.mjs";
import {labels, localJob, readPacket, validatePacket} from "./packet.mjs";

const $ = id => document.getElementById(id);
const keys = Object.keys(labels);
const storagePrefix = "prepared:";
let target, sourceId, packet, review, expiryTimer;
let pageChanged = false;
let revision = 0;
let busy = false;

function resetReview() {
  revision += 1;
  review = undefined;
  $("fill").disabled = true;
  $("results").replaceChildren();
}

function status(message) { $("summary").textContent = message; }

function showPacket(current) {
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
      label.append(box, value);
      li.append(label);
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
    if (!write && !current && !keys.every(key => $(key).reportValidity())) return;
    const values = write
      ? Object.fromEntries([...approved.selected].map(key => [key, approved.values[key]]))
      : current?.values || Object.fromEntries(keys.map(key => [key, $(key).value.trim()]));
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
  if (packet) void forget("The page changed. Reopen the assistant.");
  else {
    resetReview();
    showPacket();
    status("The page changed. Reopen the assistant.");
  }
});

try {
  [target] = await chrome.tabs.query({active:true,currentWindow:true});
  sourceId = localJob(target?.url);
  const stored = await chrome.storage.session.get(null);
  const expired = Object.keys(stored).filter(key => key.startsWith(storagePrefix) &&
    !validatePacket(stored[key], stored[key]?.job?.id));
  if (expired.length) await chrome.storage.session.remove(expired);
  if (sourceId) {
    $("site").textContent = "RoleTrail Autofill · " + new URL(target.url).host;
    $("source").hidden = false;
  } else if (supportedPage(target?.url)) {
    $("site").textContent = "Application host · " + new URL(target.url).hostname;
    const saved = stored[storagePrefix + target.id];
    const current = validatePacket(saved, saved?.job?.id);
    if (!pageChanged && current?.target === target.url) {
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
    $("site").textContent = "Open RoleTrail Autofill or a supported Greenhouse, Lever or Ashby application.";
  }
} catch {
  $("site").textContent = "This tab cannot be read. Use the employer form directly.";
}
