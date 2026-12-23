#!/usr/bin/env node
/**
 * Scenario-driven Chromium check of one persisted Feature 012 generation.
 *
 * The input is a private JSON file: an authenticated loopback preview URL, the
 * expected artifact digest and the owner-approved scenario requirements. Nothing
 * about the rendered content is assumed here, and every failed check is reported.
 */
import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { createHash } from "node:crypto";
import { readFile, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";
import chromium, { inflate, setupLambdaEnvironment } from "@sparticuz/chromium";

const config = JSON.parse(await readFile(process.argv[2], "utf8"));
assert.ok(config.preview_url?.startsWith("http://127.0.0.1:"), "Preview must be local loopback only");
assert.ok(config.session?.length >= 32, "Missing owner session");
assert.match(config.artifact_sha256 || "", /^[0-9a-f]{64}$/);
const origin = new URL(config.preview_url).origin;
const VIEWPORTS = [
  { name: "desktop", width: 1280, height: 800 },
  { name: "mobile", width: 390, height: 844, isMobile: true, hasTouch: true },
];
const failures = [];
const views = [];
const externalRequests = [];
let text = "";
let isolation = "";
let served = "";
let version = "";
// The one preview response. The owner may hold a single live preview, so the second
// viewport renders these exact bytes and headers instead of starting another.
let preview = null;
let browser;

const check = (condition, message) => {
  if (!condition) failures.push(message);
};

async function launch() {
  const packageBuild = dirname(fileURLToPath(import.meta.resolve("@sparticuz/chromium")));
  const libraries = await inflate(`${packageBuild}/../bin/al2023.tar.br`);
  setupLambdaEnvironment(`${libraries}/lib`);
  const executablePath = await chromium.executablePath();
  // The package's font configuration names /tmp/fonts, but its fonts are unpacked
  // under TMPDIR. Without this, text silently renders as nothing.
  const fonts = join(tmpdir(), "fonts");
  assert.ok(existsSync(fonts), "Pinned Chromium fonts were not unpacked");
  const fontConfig = join(config.output_dir, "fonts.conf");
  await writeFile(fontConfig, `<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "fonts.dtd"><fontconfig>` +
    `<dir>${fonts}</dir><cachedir>${join(tmpdir(), "fonts-cache")}</cachedir></fontconfig>`);
  process.env.FONTCONFIG_FILE = fontConfig;
  const forbidden = new Set(["--disable-web-security", "--allow-running-insecure-content"]);
  const args = chromium.args.filter((arg) => !forbidden.has(arg));
  return puppeteer.launch({ args, executablePath, headless: true, timeout: 30_000 });
}

try {
  browser = await launch();
  version = await browser.version();
  for (const viewport of VIEWPORTS) {
    const at = viewport.name;
    const page = await browser.newPage();
    const pageErrors = [];
    await page.setViewport(viewport);
    page.on("pageerror", (error) => pageErrors.push(String(error.message || error).slice(0, 160)));
    page.on("request", (request) => {
      const raw = request.url();
      if (/^(https?|wss?|ftp):/i.test(raw) && new URL(raw).origin !== origin) {
        externalRequests.push(`${request.method()} ${new URL(raw).origin}`);
        void request.abort("blockedbyclient");
      } else if (preview && raw.split("#")[0] === config.preview_url) {
        void request.respond(preview);
      } else {
        void request.continue();
      }
    });
    await page.setRequestInterception(true);
    await page.setCookie({
      name: "ai_earn_session", value: config.session, url: origin, path: "/", httpOnly: true, sameSite: "Strict",
    });
    const response = await page.goto(config.preview_url, { waitUntil: "load", timeout: 45_000 });
    check(response?.status() === 200, `${at}: preview returned HTTP ${response?.status()}`);
    if (response?.status() !== 200) break;
    const headers = response.headers();
    preview ??= { status: 200, headers, body: Buffer.from(await response.buffer()) };
    isolation = headers["x-preview-isolation"] || "";
    served = headers["x-preview-artifact-sha256"] || "";
    check(isolation === "linux-user-net-mount-namespace", `${at}: preview was not isolated`);
    check(served === config.artifact_sha256, `${at}: served artifact digest differs from the persisted artifact`);
    check(/sandbox/.test(headers["content-security-policy"] || ""), `${at}: sandbox CSP is missing`);

    const seen = await page.evaluate((sections) => {
      const visible = (element) => {
        if (!element) return false;
        const box = element.getBoundingClientRect();
        const style = getComputedStyle(element);
        return box.width > 0 && box.height > 0 && style.visibility !== "hidden" && style.display !== "none";
      };
      const navs = [...document.querySelectorAll("nav")];
      return {
        lang: document.documentElement.lang,
        title: document.title.trim(),
        viewportMeta: Boolean(document.querySelector('meta[name="viewport"][content*="width=device-width"]')),
        h1: [...document.querySelectorAll("h1")].filter(visible).length,
        main: document.querySelectorAll("main").length,
        navNamed: navs.some((nav) => nav.getAttribute("aria-label")?.trim() || nav.getAttribute("aria-labelledby")),
        missingSections: sections.filter((id) => !visible(document.getElementById(id))),
        links: navs.flatMap((nav) => [...nav.querySelectorAll("a")]).map((a) => a.getAttribute("href") || ""),
        externalLinks: [...document.querySelectorAll("a[href]")].filter(
          (a) => new URL(a.href).origin !== location.origin,
        ).length,
        forms: document.forms.length,
        unnamedImages: [...document.images].filter((image) => !image.hasAttribute("alt")).length,
        overflow: document.documentElement.scrollWidth - window.innerWidth,
        text: document.body.innerText.replace(/\s+/g, " ").trim(),
      };
    }, config.required_sections);
    check(seen.lang, `${at}: html lang is missing`);
    check(seen.title, `${at}: title is empty`);
    check(seen.viewportMeta, `${at}: viewport meta tag is missing`);
    check(seen.h1 === 1, `${at}: expected one visible h1, found ${seen.h1}`);
    check(seen.main === 1, `${at}: expected one main landmark, found ${seen.main}`);
    check(seen.navNamed, `${at}: no nav landmark has an accessible name`);
    check(seen.missingSections.length === 0, `${at}: missing visible sections: ${seen.missingSections.join(", ")}`);
    check(seen.externalLinks === 0, `${at}: page links to ${seen.externalLinks} external destinations`);
    check(seen.forms === 0, `${at}: page contains ${seen.forms} forms`);
    check(seen.unnamedImages === 0, `${at}: ${seen.unnamedImages} images have no alt attribute`);
    check(seen.overflow <= 1, `${at}: page overflows horizontally by ${seen.overflow}px`);
    // Case-insensitive because CSS text-transform changes innerText, not the source.
    for (const placeholder of config.required_placeholders) {
      check(seen.text.toLowerCase().includes(placeholder.toLowerCase()), `${at}: placeholder not shown: ${placeholder}`);
    }

    const navigated = [];
    for (const id of config.required_sections.filter((section) => section !== "hero")) {
      const href = `#${id}`;
      check(seen.links.includes(href), `${at}: navigation has no ${href} link`);
      if (!seen.links.includes(href)) continue;
      await page.evaluate((target) => {
        [...document.querySelectorAll("nav a")].find((a) => a.getAttribute("href") === target).click();
      }, href);
      const reached = new URL(page.url()).hash === href;
      check(reached, `${at}: ${href} navigation did not work`);
      if (reached) navigated.push(href);
    }
    check(pageErrors.length === 0, `${at}: page raised ${pageErrors.length} errors`);
    const image = await page.screenshot({ fullPage: true, type: "png" });
    await writeFile(join(config.output_dir, `${at}.png`), image, { mode: 0o600 });
    views.push({
      viewport: `${viewport.width}x${viewport.height}`,
      name: at,
      navigation: navigated,
      body_sha256: createHash("sha256").update(preview.body).digest("hex"),
      screenshot_sha256: createHash("sha256").update(image).digest("hex"),
    });
    if (at === "desktop") text = seen.text;
    await page.close();
  }
  check(externalRequests.length === 0, `page attempted external requests: ${[...new Set(externalRequests)].join(", ")}`);
  console.log("FEATURE_012_ACCEPTANCE_CHROMIUM_RESULT=" + JSON.stringify({
    result: failures.length ? "failed" : "passed",
    browser: version,
    preview_isolation: isolation,
    served_artifact_sha256: served,
    external_requests: externalRequests.length,
    views,
    failures: failures.slice(0, 40),
    text: text.slice(0, 60_000),
  }));
} catch (error) {
  console.error("Chromium acceptance could not run:", String(error?.message || error).slice(0, 400));
  process.exitCode = 1;
} finally {
  if (browser) await browser.close();
}
