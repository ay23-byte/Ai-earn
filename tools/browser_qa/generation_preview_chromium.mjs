#!/usr/bin/env node
/**
 * Real Chromium acceptance for an authenticated, persisted Feature 012 generation.
 * The input contains only a local preview URL and a disposable test-owner session.
 * Generated-app scripts are intentionally blocked by the production preview CSP.
 */
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { dirname } from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";
import chromium, { inflate, setupLambdaEnvironment } from "@sparticuz/chromium";
import { useBundledFonts } from "./bundled_fonts.mjs";

const configPath = process.argv[2];
assert.ok(configPath, "Expected a private JSON browser configuration path");
const config = JSON.parse(await readFile(configPath, "utf8"));
assert.ok(config.preview_url?.startsWith("http://127.0.0.1:"), "Preview must be local loopback only");
assert.ok(config.session && config.session.length >= 32, "Missing disposable owner session");
const origin = new URL(config.preview_url).origin;
const externalRequests = [];
const pageErrors = [];
let browser;

async function launch() {
  const packageBuild = dirname(fileURLToPath(import.meta.resolve("@sparticuz/chromium")));
  const libraries = await inflate(`${packageBuild}/../bin/al2023.tar.br`);
  setupLambdaEnvironment(`${libraries}/lib`);
  const executablePath = await chromium.executablePath();
  useBundledFonts();
  const forbidden = new Set(["--disable-web-security", "--allow-running-insecure-content"]);
  const args = chromium.args.filter((arg) => !forbidden.has(arg));
  assert.ok(!args.some((arg) => forbidden.has(arg)), "Unsafe Chromium flags are forbidden");
  return puppeteer.launch({ args, executablePath, headless: true, timeout: 30_000 });
}

try {
  browser = await launch();
  const page = await browser.newPage();
  page.on("request", (request) => {
    const raw = request.url();
    if (/^https?:/i.test(raw) && new URL(raw).origin !== origin) {
      externalRequests.push(`${request.method()} ${new URL(raw).origin}`);
      void request.abort("blockedbyclient");
    } else {
      void request.continue();
    }
  });
  page.on("pageerror", (error) => pageErrors.push(String(error.message || error).slice(0, 160)));
  await page.setRequestInterception(true);
  await page.setCookie({
    name: "ai_earn_session",
    value: config.session,
    url: origin,
    path: "/",
    httpOnly: true,
    sameSite: "Strict",
  });
  const response = await page.goto(config.preview_url, { waitUntil: "domcontentloaded", timeout: 45_000 });
  const previewBody = response ? await response.text() : "";
  assert.equal(response?.status(), 200, `Authenticated preview API must return the generated product; body=${previewBody.slice(0, 400)}`);
  const headers = response.headers();
  assert.match(headers["content-security-policy"] || "", /default-src 'none'/);
  assert.match(headers["content-security-policy"] || "", /sandbox/);
  assert.match(headers["x-preview-isolation"] || "", /linux-user-net-mount-namespace/);
  await page.waitForSelector("main h1", { timeout: 10_000 });
  const rendered = await page.evaluate(() => ({
    title: document.title,
    heading: document.querySelector("main h1")?.textContent?.trim() || "",
    scripts: document.scripts.length,
    links: [...document.querySelectorAll("nav a")].map((anchor) => anchor.getAttribute("href")),
    featureText: document.querySelector("#features")?.textContent?.trim() || "",
    pricingText: document.querySelector("#pricing")?.textContent?.trim() || "",
  }));
  assert.equal(rendered.title, "Northstar Tutor Studio");
  assert.equal(rendered.heading, "Northstar Tutor Studio");
  assert.equal(rendered.scripts, 0, "The preview must remain data-only under its sandbox CSP");
  assert.deepEqual(rendered.links, ["#features", "#pricing"]);
  assert.match(rendered.featureText, /Booking that fits your week/i);
  assert.match(rendered.pricingText, /Simple, transparent pricing/i);

  await page.$eval('nav a[href="#features"]', (anchor) => anchor.click());
  assert.equal(new URL(page.url()).hash, "#features", "Feature navigation should work in Chromium");
  await page.$eval('nav a[href="#pricing"]', (anchor) => anchor.click());
  assert.equal(new URL(page.url()).hash, "#pricing", "Pricing navigation should work in Chromium");
  assert.deepEqual(externalRequests, [], "Generated preview must not make external requests");
  assert.deepEqual(pageErrors, [], "Browser rendering/navigation must not raise page errors");

  console.log("FEATURE_012_GENERATION_PREVIEW_CHROMIUM_RESULT=" + JSON.stringify({
    result: "passed",
    browser: "Chromium",
    preview_isolation: headers["x-preview-isolation"],
    http_status: response.status(),
    title: rendered.title,
    rendered_heading: rendered.heading,
    navigation: ["#features", "#pricing"],
    scripts_blocked: rendered.scripts === 0,
    external_requests: externalRequests.length,
  }));
} catch (error) {
  console.error("Feature 012 generated-product Chromium acceptance failed:", error?.stack || error);
  process.exitCode = 1;
} finally {
  if (browser) await browser.close();
}
