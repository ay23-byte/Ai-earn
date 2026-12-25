#!/usr/bin/env node
/**
 * Dashboard journey for Feature 012 provider consent, in real Chromium.
 * The input is a private JSON file holding a loopback URL, a disposable test-owner
 * session and one phase: "authorize", "revoke", "preview" or "local_model".
 */
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { dirname } from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";
import chromium, { inflate, setupLambdaEnvironment } from "@sparticuz/chromium";
import { useBundledFonts } from "./bundled_fonts.mjs";

const config = JSON.parse(await readFile(process.argv[2], "utf8"));
assert.ok(config.base_url?.startsWith("http://127.0.0.1:"), "Only a loopback dashboard is allowed");
const origin = new URL(config.base_url).origin;
const external = [];
const pageErrors = [];
let tamperNext = false;
let browser;

const text = (page, id) => page.$eval("#" + id, (element) => element.textContent || "");
const state = (page) => page.evaluate(() => ({
  generateDisabled: document.getElementById("specProviderGenerateButton").disabled,
  revokeHidden: document.getElementById("specProviderRevokeButton").hidden,
  consentHidden: document.getElementById("specProviderConsentLabel").hidden,
  consentChecked: document.getElementById("specProviderConsentConfirm").checked,
}));
const messageMatches = (page, source) => page.waitForFunction(
  (pattern) => new RegExp(pattern, "i").test(document.getElementById("specProviderGenerationMessage")?.textContent || ""),
  { timeout: 20_000 }, source);
const click = (page, id) => page.$eval("#" + id, (element) => element.click());

async function launch() {
  const packageBuild = dirname(fileURLToPath(import.meta.resolve("@sparticuz/chromium")));
  const libraries = await inflate(`${packageBuild}/../bin/al2023.tar.br`);
  setupLambdaEnvironment(`${libraries}/lib`);
  const executablePath = await chromium.executablePath();
  useBundledFonts();
  const forbidden = new Set(["--disable-web-security", "--allow-running-insecure-content"]);
  // Without a GPU, painting the dashboard's effects through WebGL freezes the browser for seconds.
  const args = [...chromium.args.filter((arg) => !forbidden.has(arg)), "--disable-gpu"];
  return puppeteer.launch({ args, executablePath, headless: true, timeout: 30_000 });
}

async function open(page, id) {
  const selector = `#specSavedList [data-spec-open="${id}"]`;
  await page.waitForSelector(selector, { timeout: 20_000 });
  await page.$eval(selector, (element) => element.click());
  await page.waitForFunction(() => document.getElementById("specActiveWorkspace")?.hidden === false, { timeout: 20_000 });
}

async function loadDashboard(page) {
  await page.goto(`${origin}/app.html#/product-specifications`, { waitUntil: "domcontentloaded", timeout: 30_000 });
  await page.waitForFunction(() => typeof apiState !== "undefined" && apiState.account && apiState.csrf, { timeout: 25_000 });
}

async function authorize(page) {
  await loadDashboard(page);
  if (config.edit_specification_id) {
    await open(page, config.edit_specification_id);
    const before = await text(page, "specRevisionHash");
    await page.$eval("#specDescription", (element) => {
      element.value += " Reviewed by the owner.";
      element.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await click(page, "specSaveButton");
    await page.waitForFunction((old) => document.getElementById("specRevisionHash").textContent !== old, { timeout: 20_000 }, before);
    await loadDashboard(page);
    await page.reload({ waitUntil: "domcontentloaded" });
  }
  await open(page, config.specification_id);
  assert.deepEqual(await state(page), {
    generateDisabled: true, revokeHidden: true, consentHidden: true, consentChecked: false,
  }, "Nothing may be authorized before the disclosure is read");

  await click(page, "specProviderDisclosureButton");
  await messageMatches(page, "no network probe performed");
  const disclosure = await text(page, "specProviderDisclosure");
  for (const expected of config.disclosure_contains) assert.ok(disclosure.includes(expected), `Disclosure omits ${expected}`);
  let seen = await state(page);
  assert.ok(seen.generateDisabled && !seen.consentHidden && !seen.consentChecked, "Consent must start unconfirmed");
  await click(page, "specProviderConsentConfirm");
  assert.equal((await state(page)).generateDisabled, false);

  if (config.tamper) {
    tamperNext = true;
    await click(page, "specProviderGenerateButton");
    await page.waitForFunction(() => !/no network probe performed/i.test(
      document.getElementById("specProviderGenerationMessage").textContent), { timeout: 20_000 });
    assert.equal(tamperNext, false, "The altered request was not sent");
    assert.doesNotMatch(await text(page, "specProviderGenerationMessage"), /is persisted as/);
    assert.equal((await state(page)).revokeHidden, true, "A refused request must not look accepted");
    // The owner reviews again and confirms again; nothing is retried for them.
    await click(page, "specProviderDisclosureButton");
    await messageMatches(page, "no network probe performed");
    assert.equal((await state(page)).consentChecked, false);
    await click(page, "specProviderConsentConfirm");
  }
  await click(page, "specProviderGenerateButton");
  await messageMatches(page, "is persisted as queued");
  seen = await state(page);
  assert.ok(seen.generateDisabled && !seen.revokeHidden, "An accepted run must be revocable and not resubmittable");
  return { generation_id: /Generation ([0-9a-f]{32})/.exec(await text(page, "specProviderGenerationMessage"))[1] };
}

async function revoke(page) {
  await loadDashboard(page);
  await open(page, config.specification_id);
  await messageMatches(page, `Generation ${config.generation_id} is queued`);
  const seen = await state(page);
  assert.ok(seen.generateDisabled && !seen.revokeHidden, "A waiting run must stay revocable after a restart");
  await click(page, "specProviderRevokeButton");
  await messageMatches(page, "Provider consent revoked");
  return {};
}

async function preview(page) {
  const response = await page.goto(
    `${origin}/api/v1/workspace/generation/${config.generation_id}/preview`, { waitUntil: "load", timeout: 45_000 });
  assert.equal(response.status(), 200, (await response.text()).slice(0, 300));
  const headers = response.headers();
  assert.match(headers["content-security-policy"] || "", /sandbox/);
  assert.equal(headers["x-preview-isolation"], "linux-user-net-mount-namespace");
  return {
    artifact_sha256: headers["x-preview-artifact-sha256"],
    heading: await page.$eval("h1", (element) => element.textContent),
    rows: await page.$$eval("tbody tr", (rows) => rows.length),
    form_fields: await page.$$eval("form input[name]", (inputs) => inputs.map((input) => input.name)),
    script_ran: await page.evaluate(() => document.body.dataset.script === "ran"),
  };
}

/** The writing assistant must say why a model that is not local was refused. */
async function local_model(page) {
  await loadDashboard(page);
  const save = (model) => page.evaluate((name, endpoint) => {
    document.getElementById("aiProviderSelect").value = "ollama";
    document.getElementById("aiProviderModel").value = name;
    document.getElementById("aiProviderBaseUrl").value = endpoint;
    document.getElementById("aiProviderForm").requestSubmit();
  }, model, config.ollama_url);
  const shows = (id, source) => page.waitForFunction(
    (element, pattern) => new RegExp(pattern).test(document.getElementById(element).textContent), { timeout: 20_000 }, id, source);

  await save("Notes:120B-Cloud");
  await shows("aiProviderConfigNote", "^Not saved\\. .*Ollama cloud model.*ollama\\.com");
  await save("private-notes:latest");
  await shows("aiProviderStatus", "^Refused: local-only use not confirmed$");
  await shows("aiProviderConfigNote", "remote service, not on this computer");
  await page.evaluate((prompt) => {
    document.getElementById("aiPrompt").value = prompt;
    document.getElementById("aiChatForm").requestSubmit();
  }, config.prompt);
  await shows("aiChatOutput", "remote service, not on this computer.*was not sent");
  await page.evaluate((prompt) => {
    document.getElementById("specIdeaInput").value = prompt;
    document.getElementById("specCreateForm").requestSubmit();
  }, config.prompt);
  await shows("specGenerationProvenance", "no live AI provider was used.*Reason: .*Could not confirm that the Ollama model runs on this computer");

  await save("local-notes:4b");
  await shows("aiProviderStatus", "^Available$");
  await shows("aiProviderConfigNote", "cloud features are off, and every request allows only a local model");
  await page.evaluate(() => document.getElementById("aiChatForm").requestSubmit());
  await shows("aiChatOutput", "written on this machine");
  return {};
}

try {
  browser = await launch();
  const page = await browser.newPage();
  await page.setViewport({ width: 1440, height: 900 });
  page.on("pageerror", (error) => pageErrors.push(String(error.message || error).slice(0, 200)));
  page.on("request", (request) => {
    const raw = request.url();
    if (/^(https?|wss?|ftp):/i.test(raw) && new URL(raw).origin !== origin) {
      external.push(`${request.method()} ${new URL(raw).origin}`);
      void request.abort("blockedbyclient");
    } else if (tamperNext && request.method() === "POST" && new URL(raw).pathname.endsWith("/generation")) {
      // Consent to a disclosure the server did not issue; the real server decides.
      tamperNext = false;
      const body = JSON.parse(request.postData());
      body.provider_consent.disclosure_sha256 = "0".repeat(64);
      void request.continue({ postData: JSON.stringify(body) });
    } else {
      void request.continue();
    }
  });
  await page.setRequestInterception(true);
  await page.setCookie(
    { name: "ai_earn_session", value: config.session, url: origin, path: "/", httpOnly: true, sameSite: "Strict" },
    { name: "ai_earn_csrf", value: config.csrf, url: origin, path: "/", sameSite: "Strict" },
  );
  const result = await { authorize, revoke, preview, local_model }[config.phase](page);
  if (config.phase !== "preview") assert.deepEqual(external, [], "The dashboard contacted another host");
  assert.deepEqual(pageErrors, []);
  console.log("FEATURE_012_CONSENT_CHROMIUM_RESULT=" + JSON.stringify({ ...result, blocked_external: external }));
} catch (error) {
  console.error(error?.stack || error);
  process.exitCode = 1;
} finally {
  if (browser) await browser.close();
}
