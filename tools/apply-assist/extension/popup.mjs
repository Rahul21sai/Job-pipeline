import {supportedPage, inspectOrFill} from "./assist.mjs";
const $ = id => document.getElementById(id);
const labels = {first:"First name", last:"Last name", full:"Full name", email:"Email", phone:"Phone"};
let target, verifiedDocument, approvedKeys = [], formRevision = 0;
const reset = () => { verifiedDocument = undefined; approvedKeys = []; $("fill").disabled = true; };
function display(output) {
  $("results").replaceChildren();
  $("summary").textContent = output.error || "Review the field statuses below.";
  for (const [k,v] of Object.entries(output.fields || {})) {
    const li = document.createElement("li"); li.textContent = labels[k] + " — " + v; $("results").append(li);
  }
}
async function run(write) {
  if (!target || (write && !verifiedDocument)) return;
  const doc = verifiedDocument, allowed = [...approvedKeys], revision = formRevision;
  reset(); $("preview").disabled = true;
  try {
    const now = await chrome.tabs.get(target.id);
    if (now.url !== target.url || !supportedPage(now.url)) throw new Error("The tab changed. Reopen the assistant.");
    if (!Object.keys(labels).every(k => $(k).reportValidity())) return;
    const values = Object.fromEntries(Object.keys(labels).filter(k => !write || allowed.includes(k)).map(k => [k,$(k).value]));
    const [r] = await chrome.scripting.executeScript({
      target:write ? {tabId:target.id,documentIds:[doc]} : {tabId:target.id,frameIds:[0]},
      func:inspectOrFill, args:[target.url,values,write]
    });
    if (revision !== formRevision) return;
    const answer = r?.result || {error:"Could not read this application."};
    display(answer);
    const ready = Object.keys(answer.fields || {}).filter(k => answer.fields[k] === "ready");
    if (!write && r?.documentId && ready.length) {
      verifiedDocument = r.documentId; approvedKeys = ready; $("fill").disabled = false;
    }
  } catch { display({error:"The page changed or access is unavailable. Reopen the assistant or fill manually."}); }
  finally { $("preview").disabled = false; }
}
for (const key of Object.keys(labels)) $(key).addEventListener("input", () => { formRevision += 1; reset(); display({error:"Preview your updated details."}); });
$("preview").addEventListener("click", () => run(false));
$("fill").addEventListener("click", () => run(true));
try {
  [target] = await chrome.tabs.query({active:true,currentWindow:true});
  if (!supportedPage(target?.url)) $("site").textContent="Open a supported Greenhouse, Lever or Ashby application page in this tab.";
  else { $("site").textContent = "Application host · " + new URL(target.url).hostname; $("details").hidden=false; }
} catch { $("site").textContent = "This tab cannot be read. Use the employer form directly."; }
