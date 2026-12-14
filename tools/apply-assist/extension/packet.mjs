import {supportedPage} from "./assist.mjs";

export const limits = {first:100, last:100, full:200, email:254, phone:64, linkedin:254, github:254, portfolio:254, city:100};
export const labels = {first:"First name", last:"Last name", full:"Full name", email:"Email", phone:"Phone",
  linkedin:"LinkedIn profile", github:"GitHub profile", portfolio:"Portfolio", city:"City"};

export function localJob(raw) {
  let url;
  try { url = new URL(raw); } catch { return null; }
  if (url.protocol !== "http:" || !["127.0.0.1", "localhost", "[::1]"].includes(url.hostname) ||
      url.username || url.password || url.pathname !== "/autofill" || url.hash ||
      [...url.searchParams.keys()].join() !== "job") return null;
  const id = url.searchParams.get("job");
  return id && id.length <= 254 && !/[\u0000-\u001f\u007f]/.test(id) ? id : null;
}

// Chromium injects this function without module scope, so recheck the origin here.
export function readPacket(expectedUrl) {
  if (window !== window.top || location.href !== expectedUrl ||
      location.protocol !== "http:" || !["127.0.0.1", "localhost", "[::1]"].includes(location.hostname) ||
      location.pathname !== "/autofill") return null;
  const scripts = document.querySelectorAll("#roletrail-autofill-packet");
  const script = scripts[0];
  if (scripts.length !== 1 || script.localName !== "script" || script.getAttribute("type") !== "application/json" ||
      script.hasAttribute("src") || script.textContent.length > 8192) return null;
  return script.textContent;
}

export function validatePacket(packet, expectedId, now = Date.now()) {
  const record = value => value !== null && typeof value === "object" && !Array.isArray(value);
  const clean = (value, length) => typeof value === "string" && value.length <= length &&
    value.trim() === value && !/[\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/.test(value);
  if (!record(packet) || packet.schema !== "roletrail.autofill.v1" ||
      !Number.isSafeInteger(packet.expires_at) || packet.expires_at <= now || packet.expires_at > now + 30 * 60_000 ||
      !record(packet.job) || !record(packet.values) || !supportedPage(packet.target)) return null;
  const {id, company, title} = packet.job;
  if (!clean(id, 254) || !id || id !== expectedId || !clean(company, 254) || !company || !clean(title, 254) || !title) return null;
  const target = new URL(packet.target);
  if (target.href !== packet.target || target.search || target.hash || target.pathname.endsWith("/")) return null;
  const values = {};
  for (const [key, max] of Object.entries(limits)) {
    const value = packet.values[key];
    if (!clean(value, max)) return null;
    if (value && ["linkedin","github","portfolio"].includes(key) && !profileUrl(key, value)) return null;
    if (value && key === "email" && !/^[^\s@]+@[^\s@]+$/.test(value)) return null;
    values[key] = value;
  }
  const result = {schema:packet.schema, target:target.href, job:{id, company, title}, values, expires_at:packet.expires_at};
  if (packet.portal !== undefined) {
    const portal = packet.portal;
    if (!record(portal) || !["jobs.lever.co","jobs.eu.lever.co"].includes(target.hostname) ||
        !Number.isSafeInteger(portal.version_id) || portal.version_id <= 0 ||
        typeof portal.pdf_sha256 !== "string" || !/^[a-f0-9]{64}$/.test(portal.pdf_sha256)) return null;
    result.portal = {version_id:portal.version_id, pdf_sha256:portal.pdf_sha256};
  }
  return result;
}

function profileUrl(key, value) {
  let url;
  try { url = new URL(value); } catch { return false; }
  if (!["http:","https:"].includes(url.protocol) || url.username || url.password || /\s/.test(value)) return false;
  if (key === "portfolio") return true;
  if (key === "linkedin") return /^(?:[a-z]{2}\.|www\.)?linkedin\.com$/.test(url.hostname) && /^\/in\/[a-z0-9_%.-]+\/?$/i.test(url.pathname);
  return /^(www\.)?github\.com$/.test(url.hostname) && /^\/[a-z0-9][a-z0-9-]*\/?$/i.test(url.pathname);
}
