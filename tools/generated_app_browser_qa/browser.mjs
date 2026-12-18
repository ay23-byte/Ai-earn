#!/usr/bin/env node
/**
 * Real Chromium tests against allow-listed generated apps served over HTTP.
 * This is separate from tools/browser_qa, which exercises only the dashboard's
 * sandboxed, data-only preview renderer.
 */
import assert from "node:assert/strict";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";
import chromium, { inflate, setupLambdaEnvironment } from "@sparticuz/chromium";

const here = dirname(fileURLToPath(import.meta.url));
let browserAssertions = 0;

function check(condition, message) {
  assert.ok(condition, message);
  browserAssertions += 1;
}

function equal(actual, expected, message) {
  assert.equal(actual, expected, message);
  browserAssertions += 1;
}

async function configureChromium() {
  const packageUrl = import.meta.resolve("@sparticuz/chromium");
  const packageBuild = dirname(fileURLToPath(packageUrl));
  const libraries = await inflate(resolve(packageBuild, "../bin/al2023.tar.br"));
  setupLambdaEnvironment(resolve(libraries, "lib"));
  const executablePath = await chromium.executablePath();

  // Keep Chromium's normal web-security and site-isolation behavior. This
  // packaged headless binary still requires --no-sandbox in this environment;
  // the test code and templates are fixed repository-owned fixtures.
  const forbiddenArgs = new Set([
    "--disable-web-security",
    "--allow-running-insecure-content",
    "--disable-site-isolation-trials",
  ]);
  const args = chromium.args.filter(
    (arg) => !forbiddenArgs.has(arg) && !arg.startsWith("--disable-features="),
  );
  check(!args.some((arg) => forbiddenArgs.has(arg) || arg.startsWith("--disable-features=")),
    "Chromium was launched with web-security or site-isolation overrides");
  return { args, executablePath };
}

function trackPage(page, allowedOrigin) {
  const tracker = {
    browserErrors: [],
    failedRequests: [],
    unexpectedExternalRequests: [],
    apiResponses: [],
    assetResponses: [],
    requests: [],
    interceptionErrors: [],
  };
  page.on("response", (response) => {
    const url = response.url();
    if (url.startsWith(allowedOrigin + "/api/")) {
      tracker.apiResponses.push({ status: response.status(), url });
    }
    try {
      const parsed = new URL(url);
      if (parsed.origin === allowedOrigin && ["/static/styles.css", "/static/app.js"].includes(parsed.pathname)) {
        tracker.assetResponses.push({ path: parsed.pathname, status: response.status() });
      }
    } catch (_) { /* malformed URLs are separately blocked by request interception */ }
  });
  page.on("console", (message) => {
    if (message.type() === "error") tracker.browserErrors.push(`console: ${message.text().slice(0, 240)}`);
  });
  page.on("pageerror", (error) => {
    tracker.browserErrors.push(`pageerror: ${String(error.message || error).slice(0, 240)}`);
  });
  page.on("requestfailed", (request) => {
    const url = request.url();
    if (url.startsWith("http://") || url.startsWith("https://")) {
      tracker.failedRequests.push(`${request.failure()?.errorText || "failed"}: ${url}`);
    }
  });
  page.on("request", (request) => {
    const url = request.url();
    tracker.requests.push(`${request.method()} ${url}`);
    if (url.startsWith("http://") || url.startsWith("https://")) {
      let origin = "";
      try { origin = new URL(url).origin; } catch (_) { /* malformed requests are blocked below */ }
      if (origin !== allowedOrigin) {
        tracker.unexpectedExternalRequests.push(url);
        void request.abort("blockedbyclient").catch((error) => {
          tracker.interceptionErrors.push(`abort: ${String(error)}`);
        });
        return;
      }
    }
    void request.continue().catch((error) => {
      tracker.interceptionErrors.push(`continue ${request.method()} ${url}: ${String(error)}`);
    });
  });
  return tracker;
}

function diagnostics(trackers) {
  const browserErrors = trackers.flatMap((item) => item.browserErrors);
  const failedRequests = trackers.flatMap((item) => item.failedRequests);
  const unexpectedExternalRequests = trackers.flatMap((item) => item.unexpectedExternalRequests);
  equal(browserErrors.length, 0, `Browser console or page errors: ${browserErrors.join(" | ")}`);
  equal(failedRequests.length, 0, `Failed browser requests: ${failedRequests.join(" | ")}`);
  equal(unexpectedExternalRequests.length, 0,
    `Unexpected external requests: ${unexpectedExternalRequests.join(" | ")}`);
  return { browserErrors, failedRequests, unexpectedExternalRequests };
}

async function createPage(browser, baseUrl) {
  const context = await browser.createBrowserContext();
  const page = await context.newPage();
  await page.setViewport({ width: 1440, height: 900, deviceScaleFactor: 1 });
  await page.setCacheEnabled(false);
  await page.setRequestInterception(true);
  const tracker = trackPage(page, new URL(baseUrl).origin);
  return { context, page, tracker };
}

async function navigate(page, url, expectedStatus = 200) {
  const response = await page.goto(url, { waitUntil: "networkidle0", timeout: 20_000 });
  check(Boolean(response), `Navigation returned no HTTP response for ${url}`);
  equal(response.status(), expectedStatus, `Unexpected HTTP status for ${url}`);
  return response;
}

async function assertResponsivePage(page, label) {
  await page.setViewport({ width: 390, height: 844, deviceScaleFactor: 1 });
  const metrics = await page.evaluate(() => ({
    viewportWidth: window.innerWidth,
    documentWidth: document.documentElement.scrollWidth,
    bodyWidth: document.body.scrollWidth,
    toggleDisplay: getComputedStyle(document.querySelector("[data-menu-toggle]")).display,
    navDisplay: getComputedStyle(document.querySelector("#primary-nav")).display,
  }));
  check(metrics.documentWidth <= metrics.viewportWidth,
    `${label} overflows a 390px viewport: ${metrics.documentWidth}px document / ${metrics.viewportWidth}px viewport`);
  check(metrics.bodyWidth <= metrics.viewportWidth,
    `${label} body overflows a 390px viewport: ${metrics.bodyWidth}px / ${metrics.viewportWidth}px`);
  equal(metrics.toggleDisplay, "flex", `${label} mobile navigation toggle is not visible`);
  equal(metrics.navDisplay, "none", `${label} mobile navigation should start collapsed`);
  await page.click("[data-menu-toggle]");
  const opened = await page.$eval("[data-menu-toggle]", (element) => element.getAttribute("aria-expanded"));
  equal(opened, "true", `${label} mobile navigation toggle did not open`);
  const navDisplayAfter = await page.$eval("#primary-nav", (element) => getComputedStyle(element).display);
  equal(navDisplayAfter, "flex", `${label} mobile navigation did not become visible`);
}

async function runWebsiteJourney(browser, baseUrl, trackers) {
  const { context, page, tracker } = await createPage(browser, baseUrl);
  trackers.push(tracker);
  try {
    await navigate(page, `${baseUrl}/`);
    equal(await page.title(), "A clear first impression · Northstar Service Studio", "Unexpected generated website title");
    equal(await page.$eval("main h1", (node) => node.textContent.trim()),
      "Northstar Service Studio", "Generated website home heading did not render");
    check(await page.$eval('link[rel="stylesheet"]', (node) => Boolean(node.href)),
      "Generated website did not link its stylesheet");
    check(await page.$eval('script[src="/static/app.js"]', (node) => Boolean(node.src)),
      "Generated website did not load its browser application script");

    const servicesNavigation = page.waitForNavigation({ waitUntil: "networkidle0", timeout: 15_000 });
    await page.click('nav[aria-label="Primary"] a[href="/services"]');
    await servicesNavigation;
    equal(new URL(page.url()).pathname, "/services", "Generated website Services route did not open");
    equal(await page.$eval("main h1", (node) => node.textContent.trim()),
      "Services and outcomes", "Generated website Services content did not render");

    const contactNavigation = page.waitForNavigation({ waitUntil: "networkidle0", timeout: 15_000 });
    await page.click('nav[aria-label="Primary"] a[href="/contact"]');
    await contactNavigation;
    const formExists = await page.$("form#contact-form");
    check(Boolean(formExists), "Generated website contact form did not render");
    equal(await page.$eval("form#contact-form", (form) => form.checkValidity()),
      false, "Empty contact form unexpectedly passed native browser validation");
    await page.type('#contact-form [name="name"]', "Casey Browser");
    await page.type('#contact-form [name="email"]', "not-an-email");
    await page.type('#contact-form [name="message"]', "Please share the service engagement outline.");
    equal(await page.$eval("form#contact-form", (form) => form.checkValidity()),
      false, "Malformed email unexpectedly passed native browser validation");
    await page.$eval('#contact-form [name="email"]', (input) => { input.value = "casey@example.test"; });
    equal(await page.$eval("form#contact-form", (form) => form.checkValidity()),
      true, "Completed contact form did not pass native browser validation");

    await page.click('#contact-form button[type="submit"]');
    try {
      await page.waitForFunction(
        () => document.querySelector("#contact-form [data-form-status]")?.textContent.includes("Your message was saved"),
        { timeout: 12_000 },
      );
    } catch (error) {
      const statusText = await page.$eval(
        "#contact-form [data-form-status]", (node) => node.textContent.trim(),
      );
      throw new Error(
        `Contact submission did not reach its saved state; status=${JSON.stringify(statusText)}; ` +
        `apiResponses=${JSON.stringify(tracker.apiResponses)}; ` +
        `requests=${JSON.stringify(tracker.requests)}; ` +
        `failedRequests=${JSON.stringify(tracker.failedRequests)}; ` +
        `interceptionErrors=${JSON.stringify(tracker.interceptionErrors)}; ` +
        `browserErrors=${JSON.stringify(tracker.browserErrors)}; cause=${String(error)}`,
      );
    }
    const contactStatus = await page.$eval(
      "#contact-form [data-form-status]", (node) => node.textContent.trim(),
    );
    check(contactStatus.includes("Your message was saved for the site operator"),
      `Generated website contact POST did not return its saved status: ${contactStatus}`);
    equal(await page.$eval('#contact-form [name="name"]', (input) => input.value),
      "", "Successful contact form was not reset by the generated app");

    await page.goto(`${baseUrl}/`, { waitUntil: "networkidle0", timeout: 20_000 });
    await assertResponsivePage(page, "Generated business website");
  } finally {
    await context.close();
  }
}

async function runSaasJourney(browser, baseUrl, trackers) {
  const { context, page, tracker } = await createPage(browser, baseUrl);
  trackers.push(tracker);
  try {
    await navigate(page, `${baseUrl}/app`);
    equal(new URL(page.url()).pathname, "/login", "Private SaaS workspace did not require sign-in");
    equal(await page.$eval("main h1", (node) => node.textContent.trim()),
      "Sign in to your account", "Generated SaaS sign-in page did not render");

    const registerNavigation = page.waitForNavigation({ waitUntil: "networkidle0", timeout: 15_000 });
    await page.click('nav[aria-label="Primary"] a[href="/register"]');
    await registerNavigation;
    equal(new URL(page.url()).pathname, "/register", "Generated SaaS registration route did not open");
    await page.type("#auth-name", "Chromium QA Owner");
    await page.type("#auth-email", `qa+${Date.now()}@example.test`);
    await page.type("#auth-password", "BrowserQA!Pass123");
    equal(await page.$eval("#auth-form", (form) => form.checkValidity()),
      true, "Valid generated SaaS registration form failed native browser validation");

    const workspaceNavigation = page.waitForNavigation({ waitUntil: "networkidle0", timeout: 20_000 });
    await page.click('#auth-form button[type="submit"]');
    await workspaceNavigation;
    equal(new URL(page.url()).pathname, "/app", "Generated SaaS registration did not open the private workspace");
    equal(await page.$eval("main h1", (node) => node.textContent.trim()),
      "Your workspace", "Generated SaaS workspace page did not render");
    check(Boolean(await page.$('[data-record-form][data-record-kind="workspace_item"]')),
      "Generated SaaS workspace item form did not render");
    await page.waitForFunction(
      () => document.querySelector("[data-list-status]")?.textContent.includes("No records yet"),
      { timeout: 12_000 },
    );

    const recordName = "April launch checklist";
    await page.type('[data-record-form] [name="name"]', recordName);
    await page.type('[data-record-form] [name="description"]', "Confirm the launch checklist persists after reload.");
    await page.click('[data-record-form] button[type="submit"]');
    await page.waitForFunction(
      () => document.querySelector("[data-record-form] [data-form-status]")?.textContent.includes("Saved successfully"),
      { timeout: 12_000 },
    );
    await page.waitForFunction(
      (expected) => [...document.querySelectorAll("[data-record-list] strong")]
        .some((node) => node.textContent.trim() === expected),
      { timeout: 12_000 },
      recordName,
    );

    await page.reload({ waitUntil: "networkidle0", timeout: 20_000 });
    await page.waitForFunction(
      (expected) => [...document.querySelectorAll("[data-record-list] strong")]
        .some((node) => node.textContent.trim() === expected),
      { timeout: 12_000 },
      recordName,
    );
    const persisted = await page.$eval(
      "[data-record-list]", (list) => list.textContent.includes("April launch checklist"),
    );
    check(persisted, "Workspace item did not survive a full browser reload");

    await assertResponsivePage(page, "Generated SaaS workspace");
    const logoutNavigation = page.waitForNavigation({ waitUntil: "networkidle0", timeout: 15_000 });
    await page.click('[data-logout-form] button[type="submit"]');
    await logoutNavigation;
    equal(new URL(page.url()).pathname, "/", "Generated SaaS sign-out did not return home");
    check(Boolean(await page.$('nav[aria-label="Primary"] a[href="/login"]')),
      "Generated SaaS still appears signed in after logout");
  } finally {
    await context.close();
  }
}

async function runTemplateRenderSmoke(browser, fixtures) {
  if (!Array.isArray(fixtures) || fixtures.length === 0) {
    throw new Error("Template render smoke requires a non-empty JSON array of fixtures.");
  }
  const templateIds = fixtures.map((fixture) => fixture?.template_id);
  check(templateIds.every((templateId) => typeof templateId === "string" && templateId.length > 0),
    "Every template render fixture must name a template_id");
  equal(new Set(templateIds).size, templateIds.length, "Template render fixture IDs must be unique");

  const trackers = [];
  const scenarios = [];
  for (const fixture of fixtures) {
    const { template_id: templateId, base_url: baseUrl, expected_title: expectedTitle,
      expected_heading: expectedHeading } = fixture;
    const parsedBaseUrl = new URL(baseUrl);
    check(parsedBaseUrl.protocol === "http:" && parsedBaseUrl.hostname === "127.0.0.1",
      `${templateId} must be served over local HTTP on 127.0.0.1`);
    check(typeof expectedTitle === "string" && expectedTitle.length > 0,
      `${templateId} must provide an expected document title`);
    check(typeof expectedHeading === "string" && expectedHeading.length > 0,
      `${templateId} must provide an expected homepage heading`);

    const { context, page, tracker } = await createPage(browser, baseUrl);
    trackers.push(tracker);
    try {
      await navigate(page, `${baseUrl}/`);
      equal(await page.title(), expectedTitle, `${templateId} rendered an unexpected document title`);
      equal(await page.$eval("main h1", (node) => node.textContent.trim()), expectedHeading,
        `${templateId} rendered an unexpected homepage heading`);
      check(Boolean(await page.$('nav[aria-label="Primary"]')),
        `${templateId} homepage did not render primary navigation`);
      check(await page.$eval("main", (node) => getComputedStyle(node).display !== "none"),
        `${templateId} main content is not visible`);
      for (const assetPath of ["/static/styles.css", "/static/app.js"]) {
        const response = tracker.assetResponses.find((asset) => asset.path === assetPath);
        check(response?.status === 200,
          `${templateId} did not load ${assetPath} successfully: ${JSON.stringify(tracker.assetResponses)}`);
      }
      scenarios.push(`render_${templateId}`);
    } finally {
      await context.close();
    }
  }

  const issues = diagnostics(trackers);
  return {
    status: "passed",
    scenarios,
    browser_assertions: browserAssertions,
    ...issues,
  };
}

async function mobileDefectScenario(browser, mode, baseUrl) {
  const { context, page, tracker } = await createPage(browser, baseUrl);
  try {
    await page.setViewport({ width: 390, height: 844, deviceScaleFactor: 1 });
    await navigate(page, `${baseUrl}/`);
    const metrics = await page.evaluate(() => ({
      viewportWidth: window.innerWidth,
      documentWidth: document.documentElement.scrollWidth,
      bodyWidth: document.body.scrollWidth,
    }));
    const stylesheetText = await page.evaluate(async () => {
      const response = await fetch("/static/styles.css", { cache: "no-store" });
      if (!response.ok) throw new Error(`Stylesheet fetch returned ${response.status}`);
      return response.text();
    });
    let repairMarkerPresent = stylesheetText.includes("QA Studio safe repair");
    if (mode === "assert-overflow") {
      check(metrics.documentWidth > metrics.viewportWidth,
        `Broken fixture did not reproduce horizontal overflow: ${metrics.documentWidth}px / ${metrics.viewportWidth}px`);
      check(metrics.bodyWidth > metrics.viewportWidth,
        `Broken fixture body did not reproduce horizontal overflow: ${metrics.bodyWidth}px / ${metrics.viewportWidth}px`);
      equal(repairMarkerPresent, false, "The broken fixture already contains the responsive repair");
    } else if (mode === "assert-responsive") {
      check(metrics.documentWidth <= metrics.viewportWidth,
        `Repaired app still overflows: ${metrics.documentWidth}px / ${metrics.viewportWidth}px`);
      check(metrics.bodyWidth <= metrics.viewportWidth,
        `Repaired app body still overflows: ${metrics.bodyWidth}px / ${metrics.viewportWidth}px`);
      equal(repairMarkerPresent, true, "The browser did not receive the repaired generated stylesheet");
    } else {
      throw new Error(`Unsupported mobile defect mode: ${mode}`);
    }
    const issues = diagnostics([tracker]);
    return {
      status: "passed",
      mode,
      viewport_width: metrics.viewportWidth,
      document_width: metrics.documentWidth,
      body_width: metrics.bodyWidth,
      repair_marker_present: repairMarkerPresent,
      browser_assertions: browserAssertions,
      ...issues,
    };
  } finally {
    await context.close();
  }
}

async function main() {
  const [mode, ...arguments_] = process.argv.slice(2);
  if (!mode) throw new Error("Usage: browser.mjs journeys <website-url> <saas-url> | render-templates <fixtures-json> | assert-overflow/assert-responsive <url>");
  browserAssertions = 0;
  const { args, executablePath } = await configureChromium();
  let browser;
  try {
    browser = await puppeteer.launch({ args, executablePath, headless: true, timeout: 30_000 });
    if (mode === "journeys") {
      const [websiteUrl, saasUrl] = arguments_;
      if (!websiteUrl || !saasUrl) throw new Error("Both generated app URLs are required.");
      const trackers = [];
      await runWebsiteJourney(browser, websiteUrl, trackers);
      await runSaasJourney(browser, saasUrl, trackers);
      const issues = diagnostics(trackers);
      return {
        status: "passed",
        scenarios: ["business_website_contact", "subscription_saas_account_and_workspace"],
        browser_assertions: browserAssertions,
        ...issues,
      };
    }
    if (mode === "render-templates") {
      if (arguments_.length !== 1) throw new Error("One JSON fixture array is required for render-templates.");
      let fixtures;
      try {
        fixtures = JSON.parse(arguments_[0]);
      } catch (error) {
        throw new Error(`Could not parse template render fixtures: ${String(error)}`);
      }
      return await runTemplateRenderSmoke(browser, fixtures);
    }
    const [baseUrl] = arguments_;
    if (!baseUrl) throw new Error(`A generated app URL is required for ${mode}.`);
    return await mobileDefectScenario(browser, mode, baseUrl);
  } finally {
    if (browser) await browser.close();
  }
}

main()
  .then((summary) => { console.log(JSON.stringify(summary)); })
  .catch((error) => {
    console.error(error?.stack || String(error));
    process.exitCode = 1;
  });
