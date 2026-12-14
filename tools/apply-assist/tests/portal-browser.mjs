import assert from "node:assert/strict";
import {spawnSync} from "node:child_process";
import {existsSync} from "node:fs";
import {fileURLToPath} from "node:url";
import {test} from "node:test";
import {inspectOrFill} from "../extension/assist.mjs";
import {portalForm, reservePortal} from "../extension/portal.mjs";

const browser = process.env.CHROMIUM ||
  ["/usr/bin/google-chrome","/usr/bin/chromium","/usr/bin/chromium-browser"].find(
    p => existsSync(p) && spawnSync(p,["--version"],{timeout:3000}).status === 0
  );
const python = process.env.PYTHON || "python";
const skip = !browser ? "Set CHROMIUM to run the portal fixture" :
  spawnSync(python, ["-c", "import playwright.sync_api"]).status !== 0 ?
    "Install Python Playwright to run the portal fixture" : false;

test("Chromium submits exactly one approved native form into an offline interceptor", {skip}, () => {
  const script = fileURLToPath(new URL("portal_fixture.py",import.meta.url));
  const result = spawnSync(python, [script, browser], {
    input:JSON.stringify({portal:portalForm.toString(), reserve:reservePortal.toString(), contact:inspectOrFill.toString()}),
    encoding:"utf8", timeout:45000
  });
  assert.equal(result.status, 0, result.error?.message || result.stderr);
  assert.match(result.stdout,/one intercepted POST/);
});
