#!/usr/bin/env node
/**
 * Real Chromium contract smoke for the existing sandboxed, data-only Product QA
 * preview. This deliberately does not execute generated project files or write
 * browser evidence to a Product Factory job. The opt-in
 * --dashboard-agent-approval mode instead exercises the authenticated local
 * dashboard/API consent journey against a disposable test server.
 */
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";
import puppeteer from "puppeteer-core";
import chromium, { inflate, setupLambdaEnvironment } from "@sparticuz/chromium";

const here = dirname(fileURLToPath(import.meta.url));
const repoRoot = resolve(here, "../..");
const checkIds = [
  "browser_console_errors",
  "browser_interactions",
  "browser_accessibility",
  "browser_responsiveness",
  "browser_navigation",
  "browser_performance",
];
const fixtureChannel = "browser-qa-smoke-channel";
const fixture = {
  product_type: "website_asset",
  product: {
    title: 'Browser QA <img src="http://127.0.0.1:9/qa-probe" onerror="window.__qaInjected=1">',
    description: "Synthetic preview data only; no generated package is loaded.",
    template_name: "Browser smoke fixture",
    target_audience: ["Automated test only"],
    routes: [
      { path: "/", kind: "home", label: "Home", title: "Home" },
      { path: "/contact", kind: "contact", label: "Contact", title: "Contact" },
      { path: "/about", kind: "page", label: "About", title: "About" },
    ],
    features: [
      { name: "Local preview", description: "A fixed data-only route for browser regression tests." },
    ],
  },
};

function sha256Integrity(source) {
  return "sha256-" + createHash("sha256").update(source, "utf8").digest("base64");
}

function readIntegrity(source, constantName) {
  const match = source.match(new RegExp("const\\s+" + constantName + "\\s*=\\s*['\"]([^'\"]+)['\"]"));
  assert.ok(match, `Missing ${constantName} in dashboard/app.js`);
  return match[1];
}

function functionSource(source, functionName, nextFunctionName) {
  const startMarker = `function ${functionName}(`;
  const endMarker = `\nfunction ${nextFunctionName}(`;
  const start = source.indexOf(startMarker);
  assert.notEqual(start, -1, `Missing production function ${functionName}`);
  const end = source.indexOf(endMarker, start);
  assert.notEqual(end, -1, `Could not find end of production function ${functionName}`);
  return source.slice(start, end).trim();
}

async function readProductionSources() {
  const [appJs, appCss, runtime, previewCss] = await Promise.all([
    readFile(resolve(repoRoot, "dashboard/app.js"), "utf8"),
    readFile(resolve(repoRoot, "dashboard/app.css"), "utf8"),
    readFile(resolve(repoRoot, "dashboard/qa_preview_runtime.js"), "utf8"),
    readFile(resolve(repoRoot, "dashboard/qa_preview.css"), "utf8"),
  ]);
  const runtimeHash = readIntegrity(appJs, "QA_PREVIEW_RUNTIME_HASH");
  const previewCssHash = readIntegrity(appJs, "QA_PREVIEW_CSS_HASH");
  assert.equal(runtimeHash, sha256Integrity(runtime), "Preview runtime changed without updating the production CSP hash");
  assert.equal(previewCssHash, sha256Integrity(previewCss), "Preview CSS changed without updating the production CSP hash");

  const documentFunction = functionSource(appJs, "qaPreviewDocument", "qaWaitForPreviewReady");
  const messageFunction = functionSource(appJs, "qaHandlePreviewMessage", "initProductQaStudio");
  assert.ok(!messageFunction.toLowerCase().includes("</script"), "Production message handler cannot be embedded safely in the harness");
  assert.ok(!appCss.toLowerCase().includes("</style"), "Production dashboard CSS cannot be embedded safely in the harness");

  const context = { QA_PREVIEW_RUNTIME_HASH: runtimeHash, QA_PREVIEW_CSS_HASH: previewCssHash };
  vm.runInNewContext(
    `${documentFunction}\nglobalThis.__qaPreviewDocument = qaPreviewDocument;`,
    context,
    { timeout: 1000, filename: "dashboard/app.js:qaPreviewDocument" },
  );
  const previewDocument = context.__qaPreviewDocument(fixture, fixtureChannel, runtime, previewCss);
  return { appCss, appJs, documentFunction, messageFunction, previewDocument, runtime, previewCss };
}

function parentHarnessHtml({ appCss, messageFunction, previewDocument }) {
  // Base64 avoids an HTML parser closing the parent script on the embedded
  // srcdoc's literal </script> tag. The srcdoc itself is produced by production
  // code above, with the production CSP hashes.
  const encodedDocument = Buffer.from(previewDocument, "utf8").toString("base64");
  const script = `
    const previewHost = document.getElementById("productQaPreview");
    const fixture = ${JSON.stringify(fixture)};
    const channel = ${JSON.stringify(fixtureChannel)};
    let qaStudioOpenGeneration = 1;
    let activeProductQa = fixture;
    let activeProductQaJobId = "browser-qa-smoke";
    const apiState = { account: { id: "synthetic-browser-smoke" } };
    const qaPreviewReadyWaiters = new Map();
    const qaPreviewResultsWaiters = new Map();
    window.__qaObservedMessages = [];
    function $(id) { return id === "productQaPreview" ? previewHost : null; }
    let resolveReady;
    let resolveResults;
    window.__qaReadyPromise = new Promise((resolve) => { resolveReady = resolve; });
    window.__qaResultsPromise = new Promise((resolve) => { resolveResults = resolve; });
    qaPreviewReadyWaiters.set(channel, () => resolveReady(true));
    qaPreviewResultsWaiters.set(channel, (result) => resolveResults(result));
    ${messageFunction}
    const previewFrame = document.createElement("iframe");
    previewFrame.id = "qaPreviewFrame";
    previewFrame.title = "Sandboxed data-only Product QA preview smoke";
    previewFrame.setAttribute("sandbox", "allow-scripts");
    previewFrame.setAttribute("referrerpolicy", "no-referrer");
    previewFrame.dataset.qaChannel = channel;
    previewFrame.dataset.qaReady = "false";
    window.__qaFrame = previewFrame;
    window.__qaProduct = activeProductQa;
    window.addEventListener("message", (event) => {
      if (event.source === previewFrame.contentWindow && event.data?.channel === channel) {
        window.__qaObservedMessages.push({ origin: event.origin, type: event.data.type });
      }
    });
    window.addEventListener("message", qaHandlePreviewMessage);
    previewHost.replaceChildren(previewFrame);
    previewFrame.srcdoc = new TextDecoder().decode(Uint8Array.from(atob("${encodedDocument}"), (char) => char.charCodeAt(0)));
    window.__qaStartChecks = () => previewFrame.contentWindow.postMessage({
      type: "qa-preview-run-browser-checks", channel, viewport: "desktop",
    }, "*");
    window.__qaInjectForeignMessage = () => window.dispatchEvent(new MessageEvent("message", {
      data: { type: "qa-preview-route", channel, path: "/attacker" },
      origin: "https://attacker.invalid",
      source: window,
    }));
    window.__qaGetCurrentRoute = () => activeProductQa.currentRoute;
  `;
  return `<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Product QA browser smoke</title><style>${appCss}</style></head>
<body><main><div id="productQaPreview" class="qa-preview-window" data-viewport="desktop"></div></main><script>${script}</script></body>
</html>`;
}

async function configureChromium() {
  const packageUrl = import.meta.resolve("@sparticuz/chromium");
  const packageBuild = dirname(fileURLToPath(packageUrl));
  const al2023Archive = resolve(packageBuild, "../bin/al2023.tar.br");
  const libraries = await inflate(al2023Archive);
  setupLambdaEnvironment(resolve(libraries, "lib"));
  const executablePath = await chromium.executablePath();

  // The package's serverless defaults disable web security and site isolation.
  // Remove those flags; the smoke must exercise Chromium's normal same-origin
  // and iframe sandbox enforcement, not merely observe a synthetic origin label.
  const forbiddenArgs = new Set([
    "--disable-web-security",
    "--allow-running-insecure-content",
    "--disable-site-isolation-trials",
  ]);
  // Without a GPU, painting the dashboard's effects through WebGL freezes the browser for seconds.
  const args = [...chromium.args.filter((arg) => !forbiddenArgs.has(arg) && !arg.startsWith("--disable-features=")), "--disable-gpu"];
  assert.ok(!args.some((arg) => forbiddenArgs.has(arg) || arg.startsWith("--disable-features=")), "Chromium site/web-security overrides are enabled");
  return { args, executablePath };
}

async function runDashboardAgentApprovalRegression() {
  const baseUrl = process.env.AI_EARN_DASHBOARD_TEST_URL || "";
  const session = process.env.AI_EARN_DASHBOARD_SESSION || "";
  const csrf = process.env.AI_EARN_DASHBOARD_CSRF || "";
  assert.ok(baseUrl && session && csrf, "Dashboard browser regression requires a local test URL, session, and CSRF cookie");
  const origin = new URL(baseUrl).origin;
  const { args, executablePath } = await configureChromium();
  let browser;
  const pageErrors = [];
  const externalRequests = [];
  try {
    browser = await puppeteer.launch({ args, executablePath, headless: true, timeout: 30_000 });
    const page = await browser.newPage();
    await page.setViewport({ width: 1440, height: 900, deviceScaleFactor: 1 });
    await page.evaluateOnNewDocument(() => {
      window.__qaAgentResponses = [];
      window.__qaAgentsReadCount = 0;
      window.__qaInitialAgentsRefreshHeld = false;
      window.__qaReleaseInitialAgentsRefresh = null;
      const originalFetch = window.fetch.bind(window);
      window.fetch = async (...args) => {
        const response = await originalFetch(...args);
        const input = args[0];
        const rawUrl = typeof input === "string" ? input : input.url;
        const method = String(args[1]?.method || input.method || "GET").toUpperCase();
        const path = new URL(rawUrl, window.location.href).pathname;
        if (path === "/api/v1/workspace/agents/run" || /^\/api\/v1\/workspace\/agents\/runs\/[^/]+\/approve$/.test(path)) {
          const body = await response.clone().json().catch(() => null);
          window.__qaAgentResponses.push({ path, method, status: response.status, body });
        }
        if (path === "/api/v1/workspace/agents" && method === "GET") {
          window.__qaAgentsReadCount += 1;
          if (window.__qaAgentsReadCount === 1) {
            // Hold the pre-dispatch empty snapshot so the test can prove that
            // a slow startup refresh cannot overwrite the newer pending run.
            window.__qaInitialAgentsRefreshHeld = true;
            return await new Promise((resolve) => {
              window.__qaReleaseInitialAgentsRefresh = () => resolve(response);
            });
          }
        }
        return response;
      };
    });
    await page.setRequestInterception(true);
    page.on("request", (request) => {
      const requestUrl = request.url();
      if (/^https?:/i.test(requestUrl) && new URL(requestUrl).origin !== origin) {
        externalRequests.push(requestUrl);
        void request.abort("blockedbyclient");
      } else {
        void request.continue();
      }
    });
    page.on("pageerror", (error) => pageErrors.push(String(error.message || error).slice(0, 240)));
    await page.setCookie(
      { name: "ai_earn_session", value: session, url: baseUrl, path: "/", httpOnly: true, sameSite: "Strict" },
      { name: "ai_earn_csrf", value: csrf, url: baseUrl, path: "/", sameSite: "Strict" },
    );
    await page.goto(`${baseUrl}/app.html#ai-assistant`, { waitUntil: "domcontentloaded", timeout: 30_000 });
    await page.waitForFunction(() => {
      const runs = document.getElementById("orchRunsList");
      const form = document.getElementById("agentDispatchForm");
      return typeof apiState !== "undefined" && apiState.account?.username && runs && form &&
        Array.from(document.querySelectorAll("#orchAgentSelect option")).some((option) => option.value === "product_builder");
    }, { timeout: 30_000 });
    await page.waitForFunction(() => {
      const form = document.getElementById("agentDispatchForm");
      return form && form.getClientRects().length > 0 && window.__qaInitialAgentsRefreshHeld === true;
    }, { timeout: 10_000 });

    await page.select("#orchAgentSelect", "product_builder");
    await page.$eval("#orchPayloadInput", (input) => {
      input.value = JSON.stringify({ product_id: "dashboard-browser-consent-regression" });
    });
    await page.$eval("#agentDispatchForm", (form) => form.requestSubmit());
    try {
      await page.waitForFunction(() => {
        const toasts = Array.from(document.querySelectorAll("#toastContainer [role='status']"));
        const latest = toasts[toasts.length - 1]?.textContent || "";
        return latest.includes("Approval required") && document.querySelector("#orchRunsList [data-orch-approve]");
      }, { timeout: 20_000 });
    } catch (error) {
      const diagnostic = await page.evaluate(() => ({
        account: typeof apiState !== "undefined" ? apiState.account?.username || null : null,
        csrfLoaded: typeof apiState !== "undefined" && Boolean(apiState.csrf),
        toasts: Array.from(document.querySelectorAll("#toastContainer [role='status']")).map((item) => item.textContent),
        runList: document.getElementById("orchRunsList")?.textContent || "",
        apiResponses: window.__qaAgentResponses.map((item) => ({
          path: item.path,
          method: item.method,
          status: item.status,
          runStatus: item.body?.data?.run?.status || "",
        })),
      }));
      console.error("Dashboard dispatch browser diagnostic: " + JSON.stringify(diagnostic));
      throw error;
    }
    const dispatchUi = await page.evaluate(() => ({
      toast: Array.from(document.querySelectorAll("#toastContainer [role='status']")).at(-1)?.textContent || "",
      run: document.getElementById("orchRunsList")?.textContent || "",
      consentButton: document.querySelector("#orchRunsList [data-orch-approve]")?.textContent.trim() || "",
    }));
    const dispatchResponse = await page.evaluate(() =>
      window.__qaAgentResponses.find((item) => item.method === "POST" && item.path === "/api/v1/workspace/agents/run") || null,
    );
    assert.ok(dispatchResponse, "Browser did not submit the dispatch request");
    const runId = dispatchResponse.body?.data?.run?.id;
    assert.ok(runId, "Dispatch response did not include the persisted run id");
    const pendingApiRun = await page.evaluate(async (expectedRunId) => {
      const response = await fetch("/api/v1/workspace/agents", { credentials: "same-origin", cache: "no-store" });
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error("Could not read back the pending agent run.");
      return (body.data?.runs || []).find((item) => item.id === expectedRunId) || null;
    }, runId);
    assert.ok(pendingApiRun, "Agent dispatch was not persisted before owner consent");
    assert.equal(pendingApiRun.status, "approval_required");

    const staleRefreshMutations = await page.evaluate(async () => {
      const runList = document.getElementById("orchRunsList");
      let mutations = 0;
      const observer = new MutationObserver((records) => { mutations += records.length; });
      observer.observe(runList, { childList: true, subtree: true, characterData: true });
      const release = window.__qaReleaseInitialAgentsRefresh;
      if (typeof release !== "function") throw new Error("The initial empty agents snapshot was not held for the race regression.");
      release();
      await new Promise((resolve) => setTimeout(resolve, 100));
      observer.disconnect();
      return mutations;
    });
    assert.equal(staleRefreshMutations, 0, "A stale startup refresh mutated the newer pending-run view");
    const dispatchUiAfterStaleRefresh = await page.evaluate(() => ({
      run: document.getElementById("orchRunsList")?.textContent || "",
      pending: document.querySelectorAll("#orchRunsList [data-orch-approve]").length,
    }));
    assert.match(dispatchUiAfterStaleRefresh.run, /Status:\s*approval_required/);
    assert.equal(dispatchUiAfterStaleRefresh.pending, 1);
    assert.match(dispatchUi.toast, /Approval required/i);
    assert.match(dispatchUi.toast, /awaiting consent/i);
    assert.match(dispatchUi.toast, /no action was executed/i);
    assert.doesNotMatch(dispatchUi.toast, /Agent dispatched\./i);
    assert.match(dispatchUi.run, /Status:\s*approval_required/);
    assert.equal(dispatchUi.consentButton, "Record consent (no execution)");

    await page.click("#orchRunsList [data-orch-approve]");
    await page.waitForFunction(() => {
      const toasts = Array.from(document.querySelectorAll("#toastContainer [role='status']"));
      const latest = toasts[toasts.length - 1]?.textContent || "";
      const runs = document.getElementById("orchRunsList")?.textContent || "";
      return latest.includes("Consent recorded. No agent action was executed.") && /Status:\s*failed/.test(runs);
    }, { timeout: 20_000 });
    const finalUi = await page.evaluate(() => ({
      toast: Array.from(document.querySelectorAll("#toastContainer [role='status']")).at(-1)?.textContent || "",
      run: document.getElementById("orchRunsList")?.textContent || "",
      consentButtonCount: document.querySelectorAll("#orchRunsList [data-orch-approve]").length,
      apiResponses: window.__qaAgentResponses,
    }));
    assert.match(finalUi.toast, /Consent recorded\. No agent action was executed\./);
    assert.match(finalUi.run, /Status:\s*failed/);
    assert.match(finalUi.run, /no action was executed/i);
    assert.equal(finalUi.consentButtonCount, 0, "A persisted failed run must no longer offer consent");

    const dispatch = finalUi.apiResponses.find((item) => item.method === "POST" && item.path === "/api/v1/workspace/agents/run");
    assert.ok(dispatch, "Browser did not submit the dispatch request");
    assert.equal(dispatch.status, 201);
    assert.equal(dispatch.body?.data?.run?.status, "approval_required");
    assert.equal(dispatch.body.data.run.id, runId);
    const consent = finalUi.apiResponses.find((item) => item.method === "POST" && item.path === `/api/v1/workspace/agents/runs/${runId}/approve`);
    assert.ok(consent, "Browser did not submit the consent request for the dispatched run");
    assert.equal(consent.status, 200);
    assert.equal(consent.body?.data?.run?.status, "failed");
    assert.equal(consent.body?.data?.run?.output?.approval_recorded, true);
    assert.equal(consent.body?.data?.run?.output?.execution_status, "not_implemented");
    assert.equal(consent.body?.data?.run?.output?.action_performed, false);
    assert.deepEqual(externalRequests, [], "Dashboard approval regression attempted an external request");
    assert.deepEqual(pageErrors, [], "Dashboard approval regression raised a browser page error");

    console.log("DASHBOARD_AGENT_APPROVAL_RESULT=" + JSON.stringify({
      run_id: runId,
      dispatch_status: dispatch.status,
      dispatch_run_status: dispatch.body.data.run.status,
      pending_api_run_status: pendingApiRun.status,
      pending_dashboard_run_status: /Status:\s*approval_required/.test(dispatchUiAfterStaleRefresh.run) ? "approval_required" : "missing",
      stale_refresh_mutations: staleRefreshMutations,
      consent_status: consent.status,
      consented_run_status: consent.body.data.run.status,
      approval_recorded: consent.body.data.run.output.approval_recorded,
      action_performed: consent.body.data.run.output.action_performed,
    }));
    console.log("Rendered dashboard regression: dispatch approval-required → record consent → persisted failed run; no action executed.");
  } finally {
    if (browser) await browser.close();
  }
}

async function main() {
  if (process.argv.includes("--dashboard-agent-approval")) {
    await runDashboardAgentApprovalRegression();
    return;
  }
  const source = await readProductionSources();
  const html = parentHarnessHtml(source);
  const { args, executablePath } = await configureChromium();
  let browser;
  const browserErrors = [];
  const unexpectedRequests = [];
  try {
    browser = await puppeteer.launch({
      args,
      executablePath,
      headless: true,
      timeout: 30_000,
    });
    const page = await browser.newPage();
    await page.setViewport({ width: 1440, height: 900, deviceScaleFactor: 1 });
    await page.setRequestInterception(true);
    page.on("request", (request) => {
      const protocol = new URL(request.url()).protocol;
      if (protocol === "http:" || protocol === "https:") {
        unexpectedRequests.push(request.url());
        void request.abort("blockedbyclient");
      } else {
        void request.continue();
      }
    });
    page.on("console", (message) => {
      if (message.type() === "error") browserErrors.push("console: " + message.text().slice(0, 240));
    });
    page.on("pageerror", (error) => browserErrors.push("pageerror: " + String(error.message || error).slice(0, 240)));

    await page.setContent(html, { waitUntil: "load", timeout: 30_000 });
    await page.evaluate(() => window.__qaReadyPromise);
    await page.waitForFunction(() => window.__qaFrame?.dataset.qaReady === "true", { timeout: 7000 });

    const frame = page.frames().find((candidate) => candidate.parentFrame() === page.mainFrame());
    assert.ok(frame, "The preview iframe did not create a browser frame");
    const parentFrameState = await page.evaluate(() => {
      let sameOriginReadBlocked = false;
      try {
        void window.__qaFrame.contentWindow.document.body;
      } catch (error) {
        sameOriginReadBlocked = error?.name === "SecurityError";
      }
      return {
        sandbox: window.__qaFrame.getAttribute("sandbox"),
        ready: window.__qaFrame.dataset.qaReady,
        sameOriginReadBlocked,
        hostViewport: document.getElementById("productQaPreview").dataset.viewport,
      };
    });
    const frameState = await frame.evaluate(() => ({
      origin: location.origin,
      csp: document.querySelector('meta[http-equiv="Content-Security-Policy"]')?.content || "",
      initialHeading: document.querySelector("main h1")?.textContent || "",
      injectedImageCount: document.querySelectorAll("img[src*='qa-probe']").length,
      injectedHandlerRan: window.__qaInjected === 1,
      formCount: document.querySelectorAll('form[data-qa-preview-form="contact"]').length,
    }));

    assert.equal(parentFrameState.sandbox, "allow-scripts", "Preview iframe sandbox must not gain extra capabilities");
    assert.equal(parentFrameState.ready, "true");
    assert.equal(parentFrameState.sameOriginReadBlocked, true, "The dashboard parent must not read the opaque preview DOM");
    assert.equal(frameState.origin, "null", "The preview must have an opaque origin");
    assert.equal(frameState.injectedImageCount, 0, "Specification text must render as text, not HTML");
    assert.equal(frameState.injectedHandlerRan, false, "Untrusted specification text executed script");
    assert.equal(frameState.formCount, 0, "The home route must not render a contact form");
    assert.ok(frameState.initialHeading.includes("<img"), "The synthetic untrusted title should be visible as text");
    for (const requiredDirective of ["default-src 'none'", "connect-src 'none'", "form-action 'none'"]) {
      assert.ok(frameState.csp.includes(requiredDirective), `Preview CSP is missing ${requiredDirective}`);
    }
    assert.ok(frameState.csp.includes("script-src '" + readIntegrity(source.appJs, "QA_PREVIEW_RUNTIME_HASH") + "'"));
    assert.ok(frameState.csp.includes("style-src '" + readIntegrity(source.appJs, "QA_PREVIEW_CSS_HASH") + "'"));

    // Check a real keyboard transition inside the opaque frame.
    const navigationButtons = await frame.$$('nav[aria-label="Preview page navigation"] button');
    assert.equal(navigationButtons.length, 3);
    await navigationButtons[0].focus();
    await page.keyboard.press("Tab");
    const activeRoute = await frame.evaluate(() => document.activeElement?.dataset?.qaRoute || "");
    assert.equal(activeRoute, "/contact", "Tab did not move focus to the next preview navigation control");

    // Exercise the rendered contact form with browser-native required/email checks.
    const contactNavigation = await frame.$('button[data-qa-route="/contact"]');
    await contactNavigation.click();
    await frame.waitForSelector('form[data-qa-preview-form="contact"]');
    const contact = await frame.$('form[data-qa-preview-form="contact"]');
    const name = await contact.$('[name="name"]');
    const email = await contact.$('[name="email"]');
    const message = await contact.$('[name="message"]');
    assert.equal(await name.evaluate((element) => element.matches(":invalid")), true, "Required name must be enforced by the browser");
    await name.type("Disposable QA");
    await email.type("not-an-email");
    await message.type("Browser validation only; no record will be saved.");
    assert.equal(await email.evaluate((element) => element.matches(":invalid")), true, "Invalid email must be rejected by the browser");
    await email.click();
    await page.keyboard.down("Control");
    await page.keyboard.press("A");
    await page.keyboard.up("Control");
    await email.type("qa@example.test");
    const validFormState = await contact.evaluate((form) => ({
      valid: form.checkValidity(),
      values: Array.from(form.querySelectorAll("input, textarea")).map((control) => control.value),
    }));
    assert.equal(validFormState.valid, true, `Valid form values were rejected: ${JSON.stringify(validFormState.values)}`);
    const syntheticSubmitPrevented = await contact.evaluate((form) => {
      const event = new Event("submit", { bubbles: true, cancelable: true });
      form.dispatchEvent(event);
      return event.defaultPrevented;
    });
    assert.equal(syntheticSubmitPrevented, true, "The preview submit handler must prevent the external form action");
    const formStatus = await contact.$eval('[role="status"]', (element) => element.textContent || "");
    assert.ok(formStatus.includes("No request was sent"), `Valid form submission must remain local to the preview; got: ${formStatus}`);

    // The production message handler must ignore messages from the wrong source/origin.
    await page.evaluate(() => window.__qaInjectForeignMessage());
    const routeAfterSpoof = await page.evaluate(() => window.__qaGetCurrentRoute());
    assert.notEqual(routeAfterSpoof, "/attacker", "A forged message changed the active preview route");

    // Ask the real renderer to produce the six existing checks. The production
    // handler performs the three viewport changes and restores the starting one.
    await page.evaluate(() => window.__qaStartChecks());
    const result = await page.evaluate(() => window.__qaResultsPromise);
    assert.equal(result.renderer, "sandboxed_data_only");
    assert.equal(result.routes_checked, 3);
    assert.ok(Number.isFinite(result.elapsed_ms) && result.elapsed_ms >= 0);
    assert.deepEqual(result.checks.map((check) => check.id), checkIds);
    for (const check of result.checks) {
      assert.equal(check.status, "passed", `${check.id}: ${check.failure_details || check.evidence}`);
      assert.ok(typeof check.evidence === "string" && check.evidence.trim(), `${check.id} must include evidence`);
    }
    assert.match(result.checks.find((check) => check.id === "browser_accessibility").evidence, /Color contrast and screen-reader behavior were not tested/);
    assert.match(result.checks.find((check) => check.id === "browser_performance").evidence, /not live network or generated-app LCP/);
    assert.match(result.checks.find((check) => check.id === "browser_console_errors").evidence, /DevTools-only messages are not instrumented/);

    const observedMessages = await page.evaluate(() => window.__qaObservedMessages);
    assert.ok(observedMessages.some((message) => message.type === "qa-preview-ready"));
    assert.ok(observedMessages.some((message) => message.type === "qa-preview-results"));
    assert.ok(observedMessages.every((message) => message.origin === "null"), "A preview message escaped the opaque origin");
    assert.deepEqual(unexpectedRequests, [], "The preview attempted an external request");
    assert.deepEqual(browserErrors, [], "Headless Chromium reported a console or page error");

    console.log("Product QA isolated-preview browser smoke: PASS");
    console.log(`Chromium: ${(await page.evaluate(() => navigator.userAgent)).match(/HeadlessChrome\/[^ ]+/)?.[0] || "headless version unavailable"}`);
    console.log("Production sources: dashboard/app.js qaPreviewDocument + qaHandlePreviewMessage; dashboard/qa_preview_runtime.js; dashboard/qa_preview.css; dashboard/app.css");
    console.log("Assertions: opaque origin + CSP; untrusted text; 6/6 preview checks; keyboard; native form validity; preview-only synthetic submit; 1280/768/390 viewport negotiation; no HTTP(S) requests; no console/page errors.");
    console.log("Boundary: the renderer is data-only; generated project code, authenticated owner journeys, contrast, NVDA and production readiness were not tested.");
  } finally {
    if (browser) await browser.close();
  }
}

main().catch((error) => {
  console.error(error?.stack || error);
  process.exitCode = 1;
});
