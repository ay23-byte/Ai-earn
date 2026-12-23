#!/usr/bin/env node
/**
 * Authenticated Chromium journey for the dashboard's queued Product Factory build action.
 * The browser contacts only the temporary local dashboard/API; ProductFactory's existing
 * server QA remains responsible for executing generated tests inside its OS namespace.
 */
import assert from "node:assert/strict";
import { dirname } from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";
import chromium, { inflate, setupLambdaEnvironment } from "@sparticuz/chromium";

const baseUrl = process.env.AI_EARN_DASHBOARD_TEST_URL || "";
const session = process.env.AI_EARN_DASHBOARD_SESSION || "";
const csrf = process.env.AI_EARN_DASHBOARD_CSRF || "";
const jobId = process.env.AI_EARN_FACTORY_BUILD_JOB_ID || "";
const revisionId = process.env.AI_EARN_FACTORY_BUILD_REVISION_ID || "";
const revisionHash = process.env.AI_EARN_FACTORY_BUILD_REVISION_HASH || "";
assert.ok(baseUrl && session && csrf && jobId && revisionId && revisionHash,
  "Owner build browser regression requires the local URL, owner session, CSRF token, job, and revision binding");
assert.match(jobId, /^[0-9a-f]{32}$/);
assert.match(revisionId, /^[0-9a-f]{32}$/);
assert.match(revisionHash, /^[0-9a-f]{64}$/);
const origin = new URL(baseUrl).origin;
const runPath = `/api/v1/workspace/factory/jobs/${encodeURIComponent(jobId)}/run`;
const externalRequests = [];
const failedRequests = [];
const failedResponses = [];
const pageErrors = [];
const optionalPolicyFallbacks = [];
const optionalPolicyConsoleErrors = [];
const unexpectedConsoleErrors = [];
const dialogMessages = [];
let acceptNextConfirmation = false;
let browser;

async function launchChromium() {
  const packageUrl = import.meta.resolve("@sparticuz/chromium");
  const packageBuild = dirname(fileURLToPath(packageUrl));
  const libraries = await inflate(`${packageBuild}/../bin/al2023.tar.br`);
  setupLambdaEnvironment(`${libraries}/lib`);
  const executablePath = await chromium.executablePath();
  const forbidden = new Set([
    "--disable-web-security",
    "--allow-running-insecure-content",
    "--disable-site-isolation-trials",
  ]);
  // Without a GPU, painting the dashboard's effects through WebGL freezes the browser for seconds.
  const args = [...chromium.args.filter((arg) => !forbidden.has(arg) && !arg.startsWith("--disable-features=")), "--disable-gpu"];
  assert.ok(!args.some((arg) => forbidden.has(arg) || arg.startsWith("--disable-features=")));
  return puppeteer.launch({ args, executablePath, headless: true, timeout: 30_000 });
}

async function main() {
  browser = await launchChromium();
  const page = await browser.newPage();
  await page.setViewport({ width: 1440, height: 900, deviceScaleFactor: 1 });
  await page.evaluateOnNewDocument(() => {
    window.__factoryActionCalls = [];
    const originalFetch = window.fetch.bind(window);
    window.fetch = async (...args) => {
      const input = args[0];
      const options = args[1] || {};
      const rawUrl = typeof input === "string" ? input : input.url;
      const method = String(options.method || input.method || "GET").toUpperCase();
      const url = new URL(rawUrl, window.location.href);
      const requestHeaders = options.headers || {};
      const requestBody = typeof options.body === "string" ? options.body : "";
      if (url.pathname.endsWith("/run") && url.pathname.includes("/factory/jobs/")) {
        const button = document.querySelector('[data-job-act="run"]');
        window.__runButtonAtRequest = button ? { disabled: button.disabled, label: button.textContent.trim() } : null;
      }
      const response = await originalFetch(...args);
      if (url.pathname.endsWith("/run") && url.pathname.includes("/factory/jobs/")) {
        const responseBody = await response.clone().json().catch(() => null);
        window.__factoryActionCalls.push({
          method,
          path: url.pathname,
          status: response.status,
          requestBody,
          csrf: requestHeaders["X-CSRF-Token"] || requestHeaders["x-csrf-token"] || "",
          idempotencyKey: requestHeaders["Idempotency-Key"] || requestHeaders["idempotency-key"] || "",
          responseBody,
        });
      }
      return response;
    };
  });
  await page.setRequestInterception(true);
  page.on("request", (request) => {
    const url = request.url();
    if (/^https?:/i.test(url) && new URL(url).origin !== origin) {
      externalRequests.push(`${request.method()} ${url}`);
      void request.abort("blockedbyclient");
    } else {
      void request.continue();
    }
  });
  page.on("requestfailed", (request) => {
    failedRequests.push({ url: request.url(), error: request.failure()?.errorText || "failed" });
  });
  page.on("response", (response) => {
    if (response.ok()) return;
    const request = response.request();
    let url;
    try { url = new URL(response.url()); } catch (_) { return; }
    const record = { method: request.method(), path: url.pathname, status: response.status() };
    if (record.method === "GET" && record.path === "/api/v1/pilot/policy" && record.status === 404) {
      optionalPolicyFallbacks.push(record);
    } else if (record.path === runPath) {
      // The test asserts the exact run response below and includes no other negative API.
      failedResponses.push(record);
    } else if (url.origin === origin && response.status() >= 500) {
      failedResponses.push(record);
    }
  });
  page.on("dialog", async (dialog) => {
    dialogMessages.push(dialog.message());
    if (acceptNextConfirmation) await dialog.accept();
    else await dialog.dismiss();
  });
  page.on("console", (message) => {
    if (message.type() !== "error") return;
    const text = message.text().slice(0, 240);
    if (/Failed to load resource: the server responded with a status of 404 \(Not Found\)/i.test(text)) {
      optionalPolicyConsoleErrors.push(text);
    } else {
      unexpectedConsoleErrors.push(text);
    }
  });
  page.on("pageerror", (error) => pageErrors.push(String(error.message || error).slice(0, 240)));
  await page.setCookie(
    { name: "ai_earn_session", value: session, url: baseUrl, path: "/", httpOnly: true, sameSite: "Strict" },
    { name: "ai_earn_csrf", value: csrf, url: baseUrl, path: "/", sameSite: "Strict" },
  );

  try {
    await page.goto(`${origin}/app.html#/digital-products`, { waitUntil: "domcontentloaded", timeout: 30_000 });
    await page.waitForFunction(() => typeof apiState !== "undefined" && apiState.account && apiState.csrf,
      { timeout: 25_000 });
    const selector = `[data-job-act="run"][data-job-id="${jobId}"]`;
    await page.waitForSelector(selector, { visible: true, timeout: 25_000 });
    const initial = await page.$eval(selector, (button) => ({
      label: button.textContent.trim(),
      disabled: button.disabled,
      stage: button.dataset.jobStage || "",
      status: button.dataset.jobStatus || "",
    }));
    assert.equal(initial.label, "Start build");
    assert.equal(initial.disabled, false);
    assert.equal(initial.stage, "generation_queued");
    assert.equal(initial.status, "queued");

    await page.click(selector);
    assert.equal(dialogMessages.length, 1, "Starting a build must ask for explicit owner confirmation");
    assert.ok(dialogMessages[0].includes(jobId), "Build confirmation must name the exact job");
    assert.match(dialogMessages[0], /server-side QA/i);
    assert.match(dialogMessages[0], /does not approve(?: the product)? for sale/i);
    await new Promise((resolve) => setTimeout(resolve, 150));
    let calls = await page.evaluate(() => window.__factoryActionCalls || []);
    const cancelledRunRequests = calls.filter((item) => item.path.endsWith("/run")).length;
    assert.equal(cancelledRunRequests, 0, "Cancelling the confirmation must not make a run request");
    const queuedAfterCancel = await page.evaluate(async (id) => {
      const response = await fetch("/api/v1/workspace/factory/jobs?limit=100");
      const body = await response.json();
      const job = body?.data?.items?.find((item) => item.id === id);
      return { http_status: response.status, stage: job?.stage || "", status: job?.status || "", has_package: job?.has_package };
    }, jobId);
    assert.deepEqual(queuedAfterCancel, {
      http_status: 200,
      stage: "generation_queued",
      status: "queued",
      has_package: false,
    }, "Cancelling confirmation must leave the exact job queued and unbuilt");

    acceptNextConfirmation = true;
    const runResponsePromise = page.waitForResponse((response) => {
      let url;
      try { url = new URL(response.url()); } catch (_) { return false; }
      return url.origin === origin && url.pathname === runPath && response.request().method() === "POST";
    }, { timeout: 180_000 });
    await page.click(selector);
    const runResponse = await runResponsePromise;
    const runBody = await runResponse.json();
    assert.equal(runResponse.status(), 200, `Confirmed run endpoint failed: ${JSON.stringify(runBody)}`);
    const runJob = runBody?.data?.job;
    assert.ok(runJob && runJob.id === jobId, "The dashboard ran a different or missing job");
    assert.ok(["quality_review", "failed"].includes(runJob.stage), `Unexpected final build stage ${runJob.stage}`);
    try {
      await page.waitForFunction((id, stage) => {
        const button = document.querySelector(`[data-job-qa-open="${id}"]`);
        const jobs = document.getElementById("factoryJobsList")?.textContent || "";
        const failedStage = Array.from(document.querySelectorAll("#factoryJobsList .live-record strong"))
          .some((node) => node.textContent.includes(" · failed"));
        return stage === "quality_review"
          ? Boolean(button && jobs.includes("PREVIEW BROWSER QA NOT RUN") && jobs.includes("ACCEPTANCE / OWNER REVIEW PENDING"))
          : failedStage;
      }, { timeout: 30_000 }, jobId, runJob.stage);
    } catch (error) {
      const detail = await page.$eval("#factoryJobsList", (node) => node.textContent.slice(0, 500)).catch(() => "unavailable");
      throw new Error(`Factory list did not refresh to ${runJob.stage} (QA ${runJob.qa_report?.status || "unknown"}): ${detail}; ${String(error)}`);
    }

    const runButtonAtRequest = await page.evaluate(() => window.__runButtonAtRequest || null);
    assert.deepEqual(runButtonAtRequest, { disabled: true, label: "Starting build…" },
      "The Start build control must disable before the run request is dispatched");
    const startButtonAfterRun = await page.$eval(selector, (button) => button.textContent.trim()).catch(() => null);
    assert.equal(startButtonAfterRun, null, "The one-shot Start build action must disappear after the job leaves queued state");
    const callsAfterRun = await page.evaluate(() => window.__factoryActionCalls || []);
    const accepted = callsAfterRun.filter((item) => item.method === "POST" && item.path === runPath);
    assert.equal(accepted.length, 1, "Confirmation must dispatch exactly one run request");
    assert.equal(accepted[0].status, 200);
    assert.ok(accepted[0].csrf, "Run request must carry a CSRF token");
    assert.ok(accepted[0].idempotencyKey, "Run request must carry an idempotency key");
    assert.equal(accepted[0].requestBody, "{}", "Dashboard must not substitute build inputs into the approved job");
    assert.equal(dialogMessages.length, 2, "Each build attempt must require an explicit confirmation");

    let previewStudioOpened = false;
    let previewIsDataOnly = false;
    if (runJob.stage === "quality_review" && runJob.qa_report?.server_passed === true) {
      await page.click(`[data-job-qa-open="${jobId}"]`);
      await page.waitForFunction((id) => {
        const studio = document.getElementById("productQaStudio");
        const revision = document.getElementById("productQaStudioRevision")?.textContent || "";
        return studio && !studio.hidden && revision.includes(id);
      }, { timeout: 30_000 }, jobId);
      previewStudioOpened = true;
      previewIsDataOnly = await page.$eval("#productQaStudio .qa-preview-note", (node) => /data-only/i.test(node.textContent));
      assert.equal(previewIsDataOnly, true, "The existing QA preview must remain labeled data-only");
      const displayedRevision = await page.$eval("#productQaStudioRevision", (node) => node.textContent);
      assert.ok(displayedRevision.includes(revisionId), "QA Studio must show the exact approved revision");
      assert.ok(displayedRevision.includes(revisionHash.slice(0, 16)), "QA Studio must show the exact approved revision hash");
      const summary = await page.$eval("#productQaStudioSummary", (node) => node.textContent);
      assert.match(summary, /Server QA:\s*passed/i);
      assert.match(summary, /Preview browser:\s*not_run/i);
      assert.match(summary, /Overall:\s*pending_review/i);
      assert.match(await page.$eval("#productQaStudioNotice", (node) => node.textContent), /data-only/i);
    }

    const expectedFit = dialogMessages.every((message) => message.includes(jobId));
    assert.equal(expectedFit, true);
    assert.deepEqual(externalRequests, [], "The dashboard build journey attempted external HTTP(S)");
    assert.deepEqual(failedRequests, [], "A browser request failed or an external request was blocked");
    assert.deepEqual(failedResponses, [], "The dashboard build journey returned an unexpected failed run/server response");
    assert.equal(optionalPolicyConsoleErrors.length, optionalPolicyFallbacks.length,
      "The known optional pilot-policy 404 console messages must match its response count");
    assert.deepEqual(unexpectedConsoleErrors, [], "Dashboard emitted an unexpected browser console error");
    assert.deepEqual(pageErrors, [], "Dashboard raised a JavaScript page error");

    console.log("PRODUCT_FACTORY_OWNER_BUILD_RESULT=" + JSON.stringify({
      job_id: jobId,
      revision_id: revisionId,
      revision_hash: revisionHash,
      cancelled_run_requests: cancelledRunRequests,
      queued_after_cancel: queuedAfterCancel,
      accepted_run_requests: accepted.length,
      run_status: runResponse.status(),
      stage: runJob.stage,
      status: runJob.status,
      server_qa_passed: runJob.qa_report?.server_passed === true,
      qa_status: runJob.qa_report?.status || "",
      browser_gate_status: runJob.qa_report?.browser_gate?.status || "",
      package_sha256: runJob.qa_report?.package_sha256 || "",
      preview_studio_opened: previewStudioOpened,
      preview_is_data_only: previewIsDataOnly,
      external_requests: externalRequests,
      page_errors: pageErrors,
      optional_policy_fallbacks: optionalPolicyFallbacks.length,
    }));
  } finally {
    if (browser) await browser.close();
  }
}

main().catch((error) => {
  console.error(error?.stack || String(error));
  process.exitCode = 1;
});
