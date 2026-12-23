#!/usr/bin/env node
/**
 * Observe one verified Product Factory generated website in real Chromium,
 * then exercise the production authenticated Product QA evidence helper.
 * This test-only browser driver is not the data-only preview renderer.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";
import chromium, { inflate, setupLambdaEnvironment } from "@sparticuz/chromium";

const RESULT_MARKER = "PRODUCT_FACTORY_JOB_CHROMIUM_RESULT=";
const PREREQUISITE_MARKER = "PRODUCT_FACTORY_JOB_CHROMIUM_PREREQUISITE_UNAVAILABLE=";
const configPath = process.argv[2];
assert.ok(configPath, "Generated Product Factory Chromium regression requires a private test config path");
const config = JSON.parse(readFileSync(configPath, "utf8"));
const appUrl = new URL(config.generated_app_url);
const dashboardUrl = new URL(config.dashboard_url);
const allowedOrigins = new Set([appUrl.origin, dashboardUrl.origin]);
assert.equal(appUrl.protocol, "http:");
assert.equal(dashboardUrl.protocol, "http:");
assert.equal(appUrl.hostname, "127.0.0.1");
assert.equal(dashboardUrl.hostname, "127.0.0.1");
assert.equal(config.template_id, "business_website");

function tracker(label) {
  return {
    label,
    externalRequests: [],
    failedRequests: [],
    failedResponses: [],
    responses: [],
    consoleErrors: [],
    pageErrors: [],
    expectedResponses: [],
    observedExpectedResponses: [],
    expectedOptionalPolicyFallbacks: [],
    expectedStatusConsoleErrors: [],
    unexpectedConsoleErrors: [],
    interceptionErrors: [],
  };
}

function expectResponse(target, method, pathname, status) {
  target.expectedResponses.push({ method, pathname, status });
}

async function monitor(page, target) {
  await page.setRequestInterception(true);
  page.setCacheEnabled(false);
  page.on("request", (request) => {
    const rawUrl = request.url();
    if (/^https?:/i.test(rawUrl)) {
      let origin = "";
      let pathname = "";
      try {
        const parsed = new URL(rawUrl);
        origin = parsed.origin;
        pathname = parsed.pathname;
      } catch (_) {}
      if (!allowedOrigins.has(origin)) {
        target.externalRequests.push(`${request.method()} ${rawUrl}`);
        void request.abort("blockedbyclient").catch((error) => {
          target.interceptionErrors.push(`abort ${rawUrl}: ${String(error).slice(0, 180)}`);
        });
        return;
      }
      if (target.label === "generated_application" && pathname.startsWith("/api/")) {
        target.apiRequests = target.apiRequests || [];
        target.apiRequests.push({ method: request.method(), pathname });
      }
    }
    void request.continue().catch((error) => {
      target.interceptionErrors.push(`continue ${rawUrl}: ${String(error).slice(0, 180)}`);
    });
  });
  page.on("requestfailed", (request) => {
    target.failedRequests.push({
      method: request.method(),
      url: request.url(),
      error: request.failure()?.errorText || "request failed",
    });
  });
  page.on("response", (response) => {
    const request = response.request();
    const url = response.url();
    let parsed;
    try { parsed = new URL(url); } catch (_) { return; }
    const record = {
      method: request.method(),
      origin: parsed.origin,
      pathname: parsed.pathname,
      status: response.status(),
    };
    target.responses.push(record);
    if (record.status < 400) return;
    const expectedIndex = target.expectedResponses.findIndex((item) =>
      item.method === record.method && item.pathname === record.pathname && item.status === record.status);
    if (expectedIndex !== -1) {
      const [expected] = target.expectedResponses.splice(expectedIndex, 1);
      target.observedExpectedResponses.push({ ...expected, origin: record.origin });
      return;
    }
    if (
      target.label !== "generated_application"
      && record.origin === dashboardUrl.origin
      && record.method === "GET"
      && record.pathname === "/api/v1/pilot/policy"
      && record.status === 404
    ) {
      target.expectedOptionalPolicyFallbacks.push(record);
      return;
    }
    target.failedResponses.push(record);
  });
  page.on("console", (message) => {
    if (message.type() !== "error") return;
    const text = message.text().slice(0, 300);
    if (target.label !== "generated_application" && /status of (400|404)\b/i.test(text)) {
      target.expectedStatusConsoleErrors.push(text);
    } else {
      target.consoleErrors.push(text);
    }
  });
  page.on("pageerror", (error) => {
    target.pageErrors.push(String(error.message || error).slice(0, 300));
  });
}

async function launchChromium() {
  const packageUrl = import.meta.resolve("@sparticuz/chromium");
  const packageBuild = dirname(fileURLToPath(packageUrl));
  const libraries = await inflate(resolve(packageBuild, "../bin/al2023.tar.br"));
  setupLambdaEnvironment(resolve(libraries, "lib"));
  const executablePath = await chromium.executablePath();
  const forbiddenArgs = new Set([
    "--disable-web-security",
    "--allow-running-insecure-content",
    "--disable-site-isolation-trials",
  ]);
  // Without a GPU, painting the dashboard's effects through WebGL freezes the browser for seconds.
  const args = [...chromium.args.filter(
    (arg) => !forbiddenArgs.has(arg) && !arg.startsWith("--disable-features="),
  ), "--disable-gpu"];
  assert.ok(!args.some((arg) => forbiddenArgs.has(arg) || arg.startsWith("--disable-features=")),
    "Chromium must retain normal web-security and site-isolation settings");
  return puppeteer.launch({ args, executablePath, headless: true, timeout: 30_000 });
}

function routeMap() {
  assert.ok(Array.isArray(config.pages) && config.pages.length >= 4, "Generated site routes are missing");
  const routes = new Map(config.pages.map((item) => [item.path, item]));
  for (const route of ["/", "/services", "/about", "/contact"]) {
    assert.ok(routes.has(route), `Generated business website is missing route ${route}`);
  }
  return routes;
}

async function signInBrowserSession(context, session, label) {
  const page = await context.newPage();
  await page.setCookie({
    name: "ai_earn_session",
    value: session,
    url: dashboardUrl.origin,
    path: "/",
    httpOnly: true,
    sameSite: "Strict",
  });
  return page;
}

async function observeGeneratedWebsite(browser, routes, target) {
  const context = await browser.createBrowserContext();
  const page = await context.newPage();
  await page.setViewport({ width: 1440, height: 900, deviceScaleFactor: 1 });
  await monitor(page, target);
  const visited = [];
  let navigationTiming;
  let responsiveSummary;
  let semanticSummary;
  let contactSaved = false;
  try {
    const homeResponse = await page.goto(`${appUrl.origin}/`, { waitUntil: "networkidle0", timeout: 25_000 });
    assert.ok(homeResponse && homeResponse.status() === 200, "Generated home page did not load over local HTTP");
    assert.equal(await page.title(), `${routes.get("/").title} · ${config.site_title}`);
    assert.equal(await page.$eval("main h1", (node) => node.textContent.trim()), config.site_title);
    assert.ok(await page.$('nav[aria-label="Primary"]'), "Generated website did not render named primary navigation");
    assert.ok(await page.$('main#main'), "Generated website did not render the main landmark");
    const homeTiming = await page.evaluate(() => {
      const entry = performance.getEntriesByType("navigation")[0];
      return entry ? {
        dom_content_loaded_ms: Math.round(entry.domContentLoadedEventEnd),
        load_event_ms: Math.round(entry.loadEventEnd),
        response_start_ms: Math.round(entry.responseStart),
        duration_ms: Math.round(entry.duration),
      } : null;
    });
    assert.ok(homeTiming && Number.isFinite(homeTiming.load_event_ms) && homeTiming.load_event_ms > 0,
      "Generated app did not expose a measured Chromium navigation timing");
    assert.ok(homeTiming.load_event_ms < 15_000, `Generated home load exceeded the local test budget: ${homeTiming.load_event_ms} ms`);
    navigationTiming = homeTiming;
    visited.push("/");

    await page.evaluate(() => document.activeElement?.blur());
    await page.keyboard.press("Tab");
    const keyboardStart = await page.evaluate(() => ({
      skip_link_focused: document.activeElement?.classList?.contains("skip-link") === true,
      skip_link_visible: Boolean(document.activeElement?.getBoundingClientRect().width),
      href: document.activeElement?.getAttribute("href") || "",
    }));
    assert.ok(keyboardStart.skip_link_focused && keyboardStart.skip_link_visible && keyboardStart.href === "#main",
      "Keyboard navigation did not focus the visible skip-to-content link");

    for (const path of ["/services", "/about", "/contact"]) {
      const responsePromise = page.waitForNavigation({ waitUntil: "networkidle0", timeout: 15_000 });
      await page.click(`nav[aria-label="Primary"] a[href="${path}"]`);
      const response = await responsePromise;
      assert.ok(response && response.status() === 200, `Generated route ${path} did not return HTTP 200`);
      const route = routes.get(path);
      assert.equal(new URL(page.url()).pathname, path);
      assert.equal(await page.title(), `${route.title} · ${config.site_title}`);
      assert.equal(await page.$eval("main h1", (node) => node.textContent.trim()), route.title);
      visited.push(path);
    }

    const formState = await page.$eval("form#contact-form", (form) => ({
      empty_invalid: !form.checkValidity(),
      all_labels_associated: [...form.querySelectorAll("input:not([type=hidden]), textarea")]
        .every((control) => control.labels && control.labels.length > 0),
      live_status: form.querySelector('[data-form-status][role="status"][aria-live="polite"]') !== null,
      action: form.getAttribute("action"),
    }));
    assert.ok(formState.empty_invalid, "Empty generated contact form unexpectedly passed native validation");
    assert.ok(formState.all_labels_associated, "Generated contact form has controls without associated labels");
    assert.ok(formState.live_status, "Generated contact form has no polite status announcement");
    assert.equal(formState.action, "/api/contact");

    await page.$eval('#contact-form [name="name"]', (input) => { input.value = "Riley Chromium"; });
    await page.$eval('#contact-form [name="email"]', (input) => { input.value = "not-an-email"; });
    await page.$eval('#contact-form [name="message"]', (input) => { input.value = "Please share the local bicycle repair service outline."; });
    assert.equal(await page.$eval("form#contact-form", (form) => form.checkValidity()), false,
      "Malformed contact email unexpectedly passed native validation");
    await page.$eval('#contact-form [name="email"]', (input) => { input.value = "riley@example.test"; });
    assert.equal(await page.$eval("form#contact-form", (form) => form.checkValidity()), true,
      "Valid synthetic contact message did not pass native browser validation");

    const contactResponsePromise = page.waitForResponse((response) => {
      const request = response.request();
      let url;
      try { url = new URL(response.url()); } catch (_) { return false; }
      return url.origin === appUrl.origin && url.pathname === "/api/contact" && request.method() === "POST";
    }, { timeout: 15_000 });
    await page.click('#contact-form button[type="submit"]');
    const contactResponse = await contactResponsePromise;
    assert.equal(contactResponse.status(), 201, "Generated contact form did not persist through its local API");
    await page.waitForFunction(
      () => document.querySelector("#contact-form [data-form-status]")?.textContent.includes("Your message was saved for the site operator"),
      { timeout: 10_000 },
    );
    contactSaved = true;
    assert.equal(await page.$eval('#contact-form [name="name"]', (input) => input.value), "",
      "Generated contact form did not clear after its successful local submission");

    await page.goto(`${appUrl.origin}/`, { waitUntil: "networkidle0", timeout: 20_000 });
    const responsive = [];
    for (const width of [1280, 768, 390]) {
      await page.setViewport({ width, height: width < 500 ? 844 : 900, deviceScaleFactor: 1 });
      responsive.push(await page.evaluate(() => ({
        viewport: window.innerWidth,
        document: document.documentElement.scrollWidth,
        body: document.body.scrollWidth,
        menu_toggle: getComputedStyle(document.querySelector("[data-menu-toggle]")).display,
        navigation: getComputedStyle(document.querySelector("#primary-nav")).display,
      })));
      assert.ok(responsive.at(-1).document <= width && responsive.at(-1).body <= width,
        `Generated website overflowed at ${width}px (${responsive.at(-1).document}px document)`);
    }
    assert.equal(responsive[2].menu_toggle, "flex", "Mobile navigation toggle is not visible at 390px");
    assert.equal(responsive[2].navigation, "none", "Mobile navigation did not start collapsed");
    await page.click("[data-menu-toggle]");
    assert.equal(await page.$eval("[data-menu-toggle]", (button) => button.getAttribute("aria-expanded")), "true");
    assert.equal(await page.$eval("#primary-nav", (nav) => getComputedStyle(nav).display), "flex");
    responsiveSummary = responsive;

    semanticSummary = {
      keyboard_skip_link: keyboardStart.skip_link_focused,
      named_primary_navigation: true,
      main_landmark: true,
      contact_labels: formState.all_labels_associated,
      polite_form_status: formState.live_status,
      keyboard_mobile_menu: true,
    };
  } finally {
    await context.close();
  }
  assert.deepEqual(visited, ["/", "/services", "/about", "/contact"]);
  assert.equal(contactSaved, true);
  return { visited_routes: visited, navigation_timing: navigationTiming, responsive: responsiveSummary, semantics: semanticSummary };
}

async function readBrowserEvidence(page, jobId, checks) {
  return page.evaluate(async ({ jobId, checks }) => {
    if (typeof openProductQaStudio !== "function" || typeof qaRecordAndReadBrowserEvidence !== "function") {
      throw new Error("Production Product QA Studio evidence helper is not available in the dashboard.");
    }
    await openProductQaStudio(jobId);
    if (activeProductQaJobId !== jobId || !activeProductQa || activeProductQa.job_id !== jobId) {
      throw new Error("Product QA Studio did not open the exact generated job.");
    }
    const studio = document.getElementById("productQaStudio");
    if (!studio || studio.hidden) throw new Error("Product QA Studio is not visible for the generated job.");
    const result = await qaRecordAndReadBrowserEvidence(
      jobId,
      activeProductQa,
      checks,
      "generated_application_chromium",
    );
    return {
      job_id: result.job_id,
      specification_revision_id: result.specification_revision_id,
      specification_revision_hash: result.specification_revision_hash,
      package_sha256: result.package_sha256,
      acceptance_hash: result.acceptance_hash,
      checks: result.checks,
      browser_review: result.browser_review,
      studio_visible: !studio.hidden,
      displayed_job: document.getElementById("productQaStudioRevision")?.textContent || "",
    };
  }, { jobId, checks });
}

async function checkForeignOwner(browser, checks, targetOwnerTracker) {
  const context = await browser.createBrowserContext();
  const page = await signInBrowserSession(context, config.other_session, "other_owner");
  await monitor(page, targetOwnerTracker);
  const path = `/api/v1/workspace/factory/jobs/${encodeURIComponent(config.job_id)}/browser-qa`;
  let getResult;
  let postResult;
  try {
    await page.goto(`${dashboardUrl.origin}/app.html`, { waitUntil: "domcontentloaded", timeout: 20_000 });
    await page.waitForFunction(() => typeof apiState !== "undefined" && apiState.account && apiState.csrf, { timeout: 25_000 });
    const expectation = targetOwnerTracker;
    expectResponse(expectation, "GET", path, 404);
    expectResponse(expectation, "POST", path, 404);
    const results = await page.evaluate(async ({ path, checks, jobId, revisionId, revisionHash, packageSha256 }) => {
      const getResponse = await fetch(path, { credentials: "same-origin", cache: "no-store" });
      const getBody = await getResponse.json();
      const postResponse = await fetch(path, {
        method: "POST",
        credentials: "same-origin",
        cache: "no-store",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": apiState.csrf,
          "Idempotency-Key": `generated-job-browser-foreign-${Date.now()}`,
        },
        body: JSON.stringify({
          checks,
          screenshots: [],
          specification_revision_id: revisionId,
          specification_revision_hash: revisionHash,
          package_sha256: packageSha256,
          observation_source: "generated_application_chromium",
        }),
      });
      const postBody = await postResponse.json();
      return {
        get_status: getResponse.status,
        get_error: getBody.error || null,
        post_status: postResponse.status,
        post_error: postBody.error || null,
        active_username: apiState.account?.username || "",
        active_job_id: jobId,
      };
    }, {
      path,
      checks,
      jobId: config.job_id,
      revisionId: config.specification_revision_id,
      revisionHash: config.specification_revision_hash,
      packageSha256: config.package_sha256,
    });
    getResult = results;
  } finally {
    await context.close();
  }
  return getResult;
}

async function attemptStaleOverwrite(page, trackerValue, checks) {
  const path = `/api/v1/workspace/factory/jobs/${encodeURIComponent(config.job_id)}/browser-qa`;
  const staleDigest = `${config.package_sha256[0] === "0" ? "1" : "0"}${config.package_sha256.slice(1)}`;
  expectResponse(trackerValue, "POST", path, 400);
  const response = await page.evaluate(async ({ path, checks, revisionId, revisionHash, staleDigest }) => {
    const replacementChecks = checks.map((item, index) => index === 0
      ? { ...item, evidence: "This stale package observation must not replace the persisted Chromium result." }
      : item);
    const result = await fetch(path, {
      method: "POST",
      credentials: "same-origin",
      cache: "no-store",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": apiState.csrf,
        "Idempotency-Key": `generated-job-browser-stale-${Date.now()}`,
      },
      body: JSON.stringify({
        checks: replacementChecks,
        screenshots: [],
        specification_revision_id: revisionId,
        specification_revision_hash: revisionHash,
        package_sha256: staleDigest,
        observation_source: "generated_application_chromium",
      }),
    });
    return { status: result.status, body: await result.json() };
  }, {
    path,
    checks,
    revisionId: config.specification_revision_id,
    revisionHash: config.specification_revision_hash,
    staleDigest,
  });
  const readback = await page.evaluate(async (path) => {
    const response = await fetch(path, { credentials: "same-origin", cache: "no-store" });
    return { status: response.status, body: await response.json() };
  }, path);
  return {
    status: response.status,
    error: response.body?.error?.message || "",
    readback_status: readback.status,
    readback: readback.body?.data?.evidence || null,
  };
}

async function main(browser) {
  const routes = routeMap();
  const generatedTracker = tracker("generated_application");
  const ownerDashboardTracker = tracker("owner_dashboard");
  const foreignOwnerTracker = tracker("foreign_owner_dashboard");
  const generatedJourney = await observeGeneratedWebsite(browser, routes, generatedTracker);

  const ownerContext = await browser.createBrowserContext();
  const ownerPage = await signInBrowserSession(ownerContext, config.owner_session, "owner");
  await monitor(ownerPage, ownerDashboardTracker);
  try {
    await ownerPage.goto(`${dashboardUrl.origin}/app.html#/factory`, { waitUntil: "domcontentloaded", timeout: 20_000 });
    await ownerPage.waitForFunction(() => typeof apiState !== "undefined" && apiState.account && apiState.csrf, { timeout: 30_000 });
    const active = await ownerPage.evaluate(() => ({
      username: apiState.account?.username || "",
      helper: typeof qaRecordAndReadBrowserEvidence,
      studio: typeof openProductQaStudio,
    }));
    assert.equal(active.username, config.owner_username || "chromium_owner", "Authenticated Chromium session belongs to the wrong owner");
    assert.equal(active.helper, "function", "Production dashboard browser-evidence helper is unavailable");
    assert.equal(active.studio, "function", "Product QA Studio is unavailable");

    const generatedEvidence = {
      browser_console_errors: `Generated website emitted ${generatedTracker.consoleErrors.length + generatedTracker.pageErrors.length} console or page errors across four routes and local contact submission.`,
      browser_interactions: "Native empty and invalid-email states blocked submission; a valid synthetic contact message was stored by the generated app's local API.",
      browser_accessibility: "Chromium verified landmarks, associated labels, a polite status region, keyboard skip-link focus, and keyboard mobile navigation.",
      browser_responsiveness: `No horizontal overflow at ${generatedJourney.responsive.map((item) => `${item.viewport}px`).join(", ")}; the mobile navigation expanded by keyboard-accessible control.`,
      browser_navigation: `Chromium opened the generated Home, Services, About, and Contact routes: ${generatedJourney.visited_routes.join(" ")}.`,
      browser_performance: `Measured generated home navigation with PerformanceNavigationTiming: load ${generatedJourney.navigation_timing.load_event_ms} ms, DOMContentLoaded ${generatedJourney.navigation_timing.dom_content_loaded_ms} ms.`,
    };
    const checkIds = [
      "browser_console_errors",
      "browser_interactions",
      "browser_accessibility",
      "browser_responsiveness",
      "browser_navigation",
      "browser_performance",
    ];
    const checks = checkIds.map((id) => ({ id, status: "passed", evidence: generatedEvidence[id], failure_details: "" }));
    assert.ok(checks.every((item) => item.evidence.length > 0 && item.evidence.length <= 200),
      "Generated Chromium observation must fit the bounded Product QA evidence fields");

    let injectedFailureResult = null;
    if (config.inject_failed_browser_case === true) {
      const failedChecks = checks.map((item) => item.id === "browser_interactions"
        ? {
          ...item,
          status: "failed",
          evidence: "TEST-INJECTED CASE: browser_interactions deliberately failed by the test harness; not an observed generated-app defect.",
          failure_details: "TEST-INJECTED CASE ONLY: synthetic negative control for the approval gate; not a generated-app finding.",
        }
        : item);
      const injectedCheck = failedChecks.find((item) => item.id === "browser_interactions");
      assert.match(injectedCheck.evidence, /^TEST-INJECTED CASE:/);
      assert.match(injectedCheck.failure_details, /^TEST-INJECTED CASE ONLY:/);
      const failedSubmitted = await readBrowserEvidence(ownerPage, config.job_id, failedChecks);
      assert.equal(failedSubmitted.job_id, config.job_id);
      assert.equal(failedSubmitted.specification_revision_id, config.specification_revision_id);
      assert.equal(failedSubmitted.specification_revision_hash, config.specification_revision_hash);
      assert.equal(failedSubmitted.package_sha256, config.package_sha256);
      const persistedFailure = (failedSubmitted.checks || []).find((item) => item.id === "browser_interactions");
      assert.equal(persistedFailure?.status, "failed");
      assert.match(persistedFailure?.evidence || "", /^TEST-INJECTED CASE:/);
      assert.match(persistedFailure?.failure_details || "", /^TEST-INJECTED CASE ONLY:/);

      const readJobPreview = async () => ownerPage.evaluate(async (jobId) => {
        const response = await fetch(`/api/v1/workspace/factory/jobs/${encodeURIComponent(jobId)}/preview`, {
          credentials: "same-origin", cache: "no-store",
        });
        const envelope = await response.json();
        return { status: response.status, preview: envelope?.data?.preview || null };
      }, config.job_id);
      const failedPreview = await readJobPreview();
      assert.equal(failedPreview.status, 200);
      assert.equal(failedPreview.preview?.job_id, config.job_id);
      assert.equal(failedPreview.preview?.specification_revision_id, config.specification_revision_id);
      assert.equal(failedPreview.preview?.specification_revision_hash, config.specification_revision_hash);
      assert.equal(failedPreview.preview?.qa_report?.package_sha256, config.package_sha256);
      assert.equal(failedPreview.preview?.qa_report?.browser_gate?.status, "failed");
      assert.equal(failedPreview.preview?.qa_report?.browser_gate?.passed, false);
      assert.equal(failedPreview.preview?.stage, "quality_review");
      const reportFailure = (failedPreview.preview?.qa_report?.tests || []).find((item) => item.id === "browser_interactions");
      assert.equal(reportFailure?.status, "failed");
      assert.match(reportFailure?.evidence || "", /^TEST-INJECTED CASE:/);
      assert.match(reportFailure?.failure_details || "", /^TEST-INJECTED CASE ONLY:/);

      const approvalPath = `/api/v1/workspace/factory/jobs/${encodeURIComponent(config.job_id)}/approve`;
      expectResponse(ownerDashboardTracker, "POST", approvalPath, 400);
      const approvalRefusal = await ownerPage.evaluate(async (path) => {
        const response = await fetch(path, {
          method: "POST",
          credentials: "same-origin",
          cache: "no-store",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": apiState.csrf,
            "Idempotency-Key": `injected-browser-approval-refusal-${Date.now()}`,
          },
          body: "{}",
        });
        return { status: response.status, body: await response.json() };
      }, approvalPath);
      assert.equal(approvalRefusal.status, 400);
      assert.match(approvalRefusal.body?.error?.message || "", /QA evidence.*gates must all pass/i);
      const afterRefusal = await readJobPreview();
      assert.equal(afterRefusal.status, 200);
      assert.equal(afterRefusal.preview?.stage, "quality_review", "Injected failed browser evidence must not approve the job");
      assert.equal(afterRefusal.preview?.qa_report?.browser_gate?.status, "failed");

      const recovered = await readBrowserEvidence(ownerPage, config.job_id, checks);
      assert.equal(recovered.job_id, config.job_id);
      assert.equal(recovered.specification_revision_id, config.specification_revision_id);
      assert.equal(recovered.specification_revision_hash, config.specification_revision_hash);
      assert.equal(recovered.package_sha256, config.package_sha256);
      assert.deepEqual(
        (recovered.checks || []).filter((item) => item.id.startsWith("browser_")).map((item) => ({
          id: item.id, status: item.status, evidence: item.evidence, failure_details: item.failure_details || "",
        })),
        checks.map((item) => ({ ...item, failure_details: "" })),
        "A later actual Chromium run must replace the explicit test injection and persist passing checks",
      );
      const recoveredPreview = await readJobPreview();
      assert.equal(recoveredPreview.status, 200);
      assert.equal(recoveredPreview.preview?.job_id, config.job_id);
      assert.equal(recoveredPreview.preview?.specification_revision_id, config.specification_revision_id);
      assert.equal(recoveredPreview.preview?.specification_revision_hash, config.specification_revision_hash);
      assert.equal(recoveredPreview.preview?.qa_report?.package_sha256, config.package_sha256);
      assert.equal(recoveredPreview.preview?.qa_report?.browser_gate?.status, "passed");
      assert.equal(recoveredPreview.preview?.qa_report?.browser_gate?.passed, true);
      assert.equal(recoveredPreview.preview?.stage, "quality_review", "Passing browser checks must not imply sale approval");
      injectedFailureResult = {
        label: "TEST-INJECTED CASE: deliberately failed browser_interactions; not a generated-app defect.",
        job_id: config.job_id,
        specification_revision_id: config.specification_revision_id,
        specification_revision_hash: config.specification_revision_hash,
        package_sha256: config.package_sha256,
        check_id: injectedCheck.id,
        failed_status: persistedFailure.status,
        evidence: persistedFailure.evidence,
        failure_details: persistedFailure.failure_details,
        readback_status: 200,
        browser_gate_after_injection: failedPreview.preview.qa_report.browser_gate.status,
        approval_refusal_status: approvalRefusal.status,
        approval_refusal_code: approvalRefusal.body?.error?.code || "",
        stage_after_refusal: afterRefusal.preview.stage,
        recovered_browser_gate: recoveredPreview.preview.qa_report.browser_gate.status,
        recovered_check_status: (recovered.checks || []).find((item) => item.id === injectedCheck.id)?.status || "",
      };
    }

    const submitted = await readBrowserEvidence(ownerPage, config.job_id, checks);
    assert.equal(submitted.studio_visible, true);
    assert.match(submitted.displayed_job, new RegExp(config.job_id));
    assert.equal(submitted.job_id, config.job_id);
    assert.equal(submitted.specification_revision_id, config.specification_revision_id);
    assert.equal(submitted.specification_revision_hash, config.specification_revision_hash);
    assert.equal(submitted.package_sha256, config.package_sha256);
    assert.equal(submitted.browser_review?.observation_source, "generated_application_chromium");
    assert.match(String(submitted.browser_review?.evidence_note || ""), /owner-claimed/i);
    assert.match(String(submitted.browser_review?.evidence_note || ""), /does not independently attest/i);
    const storedChecks = (submitted.checks || []).map((item) => ({
      id: item.id,
      status: item.status,
      evidence: item.evidence,
      failure_details: item.failure_details || "",
    }));
    assert.deepEqual(storedChecks, checks.map((item) => ({ ...item, failure_details: "" })));

    const foreign = await checkForeignOwner(browser, checks, foreignOwnerTracker);
    assert.equal(foreign.active_username, config.other_username || "chromium_other", "Cross-owner browser session did not use the other owner");
    assert.equal(foreign.active_job_id, config.job_id);
    assert.equal(foreign.get_status, 404);
    assert.equal(foreign.post_status, 404);
    assert.deepEqual(foreign.get_error, foreign.post_error,
      "Cross-owner GET and POST must return the same generic denial");

    const stale = await attemptStaleOverwrite(ownerPage, ownerDashboardTracker, checks);
    assert.equal(stale.status, 400);
    assert.match(stale.error, /package digest changed/i,
      "Stale overwrite was not rejected specifically by the current package digest binding");
    assert.equal(stale.readback_status, 200);
    assert.deepEqual(stale.readback, {
      job_id: submitted.job_id,
      specification_revision_id: submitted.specification_revision_id,
      specification_revision_hash: submitted.specification_revision_hash,
      package_sha256: submitted.package_sha256,
      acceptance_hash: submitted.acceptance_hash,
      checks: submitted.checks,
      browser_review: submitted.browser_review,
    }, "Rejected stale package write changed the exact persisted browser evidence");

    const allTrackers = [generatedTracker, ownerDashboardTracker, foreignOwnerTracker];
    const externalRequests = allTrackers.flatMap((item) => item.externalRequests);
    const failedRequests = allTrackers.flatMap((item) => item.failedRequests);
    const failedResponses = allTrackers.flatMap((item) => item.failedResponses);
    const pageErrors = allTrackers.flatMap((item) => item.pageErrors);
    const unexpectedConsoleErrors = allTrackers.flatMap((item) => item.consoleErrors);
    const expectedDashResponseCount = allTrackers
      .filter((item) => item.label !== "generated_application")
      .reduce((count, item) => count + item.observedExpectedResponses.length + item.expectedOptionalPolicyFallbacks.length, 0);
    const expectedConsoleErrors = allTrackers
      .filter((item) => item.label !== "generated_application")
      .flatMap((item) => item.expectedStatusConsoleErrors);
    assert.deepEqual(generatedTracker.consoleErrors, [], "Generated application emitted a browser console error");
    assert.deepEqual(generatedTracker.pageErrors, [], "Generated application raised a JavaScript page error");
    assert.deepEqual(externalRequests, [], "Generated application or owner dashboard attempted external HTTP(S)");
    assert.deepEqual(failedRequests, [], "A browser request failed or was blocked");
    assert.deepEqual(failedResponses, [], "An unexpected local HTTP response failed");
    assert.deepEqual(pageErrors, [], "An authenticated dashboard page raised a JavaScript error");
    assert.deepEqual(unexpectedConsoleErrors, [], "A browser page emitted an unexpected console error");
    assert.equal(expectedConsoleErrors.length, expectedDashResponseCount,
      "Dashboard HTTP error console messages did not match known optional or asserted negative API responses");
    assert.ok(allTrackers.every((item) => item.interceptionErrors.length === 0),
      "Browser request interception reported an error");
    assert.ok(allTrackers.every((item) => item.expectedResponses.length === 0),
      "A declared cross-owner or stale-binding response was not observed");

    return {
      job_id: config.job_id,
      specification_revision_id: config.specification_revision_id,
      specification_revision_hash: config.specification_revision_hash,
      package_sha256: config.package_sha256,
      generated_template_id: config.template_id,
      checks,
      injected_failure: injectedFailureResult,
      persisted_checks: storedChecks,
      persisted_binding: {
        job_id: submitted.job_id,
        specification_revision_id: submitted.specification_revision_id,
        specification_revision_hash: submitted.specification_revision_hash,
        package_sha256: submitted.package_sha256,
      },
      observation_source: submitted.browser_review.observation_source,
      evidence_note: submitted.browser_review.evidence_note,
      browser_errors: [...generatedTracker.consoleErrors, ...pageErrors, ...unexpectedConsoleErrors],
      failed_requests: failedRequests,
      external_requests: externalRequests,
      owner_dashboard_studio_opened: submitted.studio_visible,
      dashboard_helper_readback_verified: true,
      wrong_owner_get_status: foreign.get_status,
      wrong_owner_post_status: foreign.post_status,
      wrong_owner_get_error: foreign.get_error,
      wrong_owner_post_error: foreign.post_error,
      stale_package_status: stale.status,
      stale_package_error: stale.error,
      stale_write_preserved_readback: true,
      visited_routes: generatedJourney.visited_routes,
      navigation_timing: generatedJourney.navigation_timing,
      responsive_metrics: generatedJourney.responsive,
      expected_optional_policy_fallbacks: allTrackers.flatMap((item) => item.expectedOptionalPolicyFallbacks),
      expected_negative_api_responses: allTrackers.flatMap((item) => item.observedExpectedResponses),
    };
  } finally {
    await ownerContext.close();
  }
}

let browser;
try {
  try {
    browser = await launchChromium();
  } catch (error) {
    const reason = String(error?.message || error).replace(/[\r\n]+/g, " ").slice(0, 220);
    console.log(PREREQUISITE_MARKER + reason);
    process.exitCode = 77;
  }
  if (browser) {
    const result = await main(browser);
    console.log(RESULT_MARKER + JSON.stringify(result));
  }
} catch (error) {
  console.error(error?.stack || String(error));
  process.exitCode = 1;
} finally {
  if (browser) await browser.close();
}
