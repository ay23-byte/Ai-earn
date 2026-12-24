#!/usr/bin/env node
/**
 * Resume an already UI-created Product Factory job in authenticated Chromium:
 * exercise provider refusal, a failed/retried owner-review write, and exact ZIP export.
 * All IDs and the package digest come from the preceding browser-built job.
 */
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";
import chromium, { inflate, setupLambdaEnvironment } from "@sparticuz/chromium";
import { useBundledFonts } from "./bundled_fonts.mjs";

const RESULT_MARKER = "PRODUCT_FACTORY_REVIEW_EXPORT_RESULT=";
const PREREQUISITE_MARKER = "PRODUCT_FACTORY_REVIEW_EXPORT_PREREQUISITE_UNAVAILABLE=";
const configPath = process.argv[2];
assert.ok(configPath, "Owner review/export regression requires a private test config path");
const config = JSON.parse(readFileSync(configPath, "utf8"));
const baseUrl = new URL(config.base_url);
const jobId = String(config.job_id || "");
const specificationId = String(config.specification_id || "");
const revisionId = String(config.revision_id || "");
const revisionHash = String(config.revision_hash || "");
const packageSha256 = String(config.package_sha256 || "");
const downloadDir = String(config.download_dir || "");
assert.equal(baseUrl.protocol, "http:");
assert.equal(baseUrl.hostname, "127.0.0.1");
assert.match(jobId, /^[0-9a-f]{32}$/);
assert.match(specificationId, /^[0-9a-f]{32}$/);
assert.match(revisionId, /^[0-9a-f]{32}$/);
assert.match(revisionHash, /^[0-9a-f]{64}$/);
assert.match(packageSha256, /^[0-9a-f]{64}$/);
assert.ok(downloadDir, "A private test download directory is required");
const origin = baseUrl.origin;
const browserQaPath = `/api/v1/workspace/factory/jobs/${encodeURIComponent(jobId)}/browser-qa`;
const providerPath = `/api/v1/workspace/product-specifications/${encodeURIComponent(specificationId)}/generation`;
const downloadPath = `/api/v1/workspace/factory/jobs/${encodeURIComponent(jobId)}/download`;
const externalRequests = [];
const unexpectedFailedRequests = [];
const expectedOptionalPolicyFallbacks = [];
const expectedProviderRefusals = [];
const expectedFailedReviewWrites = [];
const expectedStatusConsoleErrors = [];
const unexpectedConsoleErrors = [];
const pageErrors = [];
const browserQaTraffic = { get: 0, post: 0 };
const packageDownloadRequests = [];
const packageVerificationResponses = [];
let injectedReviewWrite = null;
let injectedReviewWriteUsed = false;
let browser;

async function launchChromium() {
  const packageUrl = import.meta.resolve("@sparticuz/chromium");
  const packageBuild = dirname(fileURLToPath(packageUrl));
  const libraries = await inflate(resolve(packageBuild, "../bin/al2023.tar.br"));
  setupLambdaEnvironment(resolve(libraries, "lib"));
  const executablePath = await chromium.executablePath();
  useBundledFonts();
  const forbiddenArgs = new Set([
    "--disable-web-security",
    "--allow-running-insecure-content",
    "--disable-site-isolation-trials",
  ]);
  // Without a GPU, painting the dashboard's effects through WebGL freezes the browser for seconds.
  const args = [...chromium.args.filter((arg) => !forbiddenArgs.has(arg) && !arg.startsWith("--disable-features=")), "--disable-gpu"];
  assert.ok(!args.some((arg) => forbiddenArgs.has(arg) || arg.startsWith("--disable-features=")));
  return puppeteer.launch({ args, executablePath, headless: true, timeout: 30_000 });
}

async function waitForCompletedDownload(directory) {
  const deadline = Date.now() + 20_000;
  while (Date.now() < deadline) {
    const names = readdirSync(directory);
    const partial = names.some((name) => name.endsWith(".crdownload"));
    const candidates = names.filter((name) => name.toLowerCase().endsWith(".zip"));
    if (!partial && candidates.length === 1 && existsSync(join(directory, candidates[0]))) {
      return { filename: candidates[0], path: join(directory, candidates[0]) };
    }
    await new Promise((resolvePromise) => setTimeout(resolvePromise, 50));
  }
  throw new Error(`Expected one completed ZIP download in the private test directory; found ${JSON.stringify(readdirSync(directory))}`);
}

async function main() {
  try {
    browser = await launchChromium();
  } catch (error) {
    const reason = String(error?.message || error).replace(/[\r\n]+/g, " ").slice(0, 220);
    console.log(PREREQUISITE_MARKER + reason);
    process.exitCode = 77;
    return null;
  }
  await browser.defaultBrowserContext().setDownloadBehavior({ policy: "allow", downloadPath: downloadDir });
  const page = await browser.newPage();
  await page.setViewport({ width: 1440, height: 900, deviceScaleFactor: 1 });
  await page.setRequestInterception(true);
  page.on("request", (request) => {
    const rawUrl = request.url();
    let parsed;
    try { parsed = new URL(rawUrl); } catch (_) { parsed = null; }
    if (parsed && /^https?:$/i.test(parsed.protocol) && parsed.origin !== origin) {
      externalRequests.push(`${request.method()} ${rawUrl}`);
      void request.abort("blockedbyclient");
      return;
    }
    if (parsed?.origin === origin && parsed.pathname === browserQaPath) {
      if (request.method() === "GET") browserQaTraffic.get += 1;
      if (request.method() === "POST") browserQaTraffic.post += 1;
    }
    if (parsed?.origin === origin && parsed.pathname === downloadPath && request.method() === "GET") {
      packageDownloadRequests.push({ resource_type: request.resourceType(), navigation: request.isNavigationRequest() });
    }
    if (
      !injectedReviewWriteUsed
      && request.method() === "POST"
      && parsed?.origin === origin
      && parsed.pathname === browserQaPath
    ) {
      injectedReviewWriteUsed = true;
      let requestBody = null;
      try { requestBody = JSON.parse(request.postData() || "{}"); } catch (_) {}
      injectedReviewWrite = {
        method: request.method(),
        path: parsed.pathname,
        headers: request.headers(),
        body: requestBody,
      };
      void request.respond({
        status: 503,
        contentType: "application/json; charset=utf-8",
        body: JSON.stringify({
          ok: false,
          data: null,
          error: { code: "synthetic_review_write_unavailable", message: "Synthetic QA evidence persistence outage for this test case." },
        }),
      });
      return;
    }
    void request.continue();
  });
  page.on("requestfailed", (request) => {
    unexpectedFailedRequests.push({ method: request.method(), url: request.url(), error: request.failure()?.errorText || "request failed" });
  });
  page.on("response", (response) => {
    let parsed;
    try { parsed = new URL(response.url()); } catch (_) { return; }
    if (parsed.origin !== origin) return;
    if (
      response.request().method() === "POST"
      && parsed.pathname === `/api/v1/workspace/factory/jobs/${encodeURIComponent(jobId)}/verify`
    ) {
      packageVerificationResponses.push({ method: "POST", path: parsed.pathname, status: response.status() });
    }
    if (response.status() < 400) return;
    const record = { method: response.request().method(), path: parsed.pathname, status: response.status() };
    if (record.method === "GET" && record.path === "/api/v1/pilot/policy" && record.status === 404) {
      expectedOptionalPolicyFallbacks.push(record);
      return;
    }
    if (record.method === "POST" && record.path === providerPath && record.status === 409) {
      expectedProviderRefusals.push(record);
      return;
    }
    if (record.method === "POST" && record.path === browserQaPath && record.status === 503 && injectedReviewWriteUsed) {
      expectedFailedReviewWrites.push(record);
      return;
    }
    unexpectedFailedRequests.push(record);
  });
  page.on("console", (message) => {
    if (message.type() !== "error") return;
    const text = message.text().slice(0, 300);
    if (/status of (400|404|409|503)\b/i.test(text)) expectedStatusConsoleErrors.push(text);
    else unexpectedConsoleErrors.push(text);
  });
  page.on("pageerror", (error) => pageErrors.push(String(error.message || error).slice(0, 300)));
  await page.setCookie(
    { name: "ai_earn_session", value: config.owner_session, url: origin, path: "/", httpOnly: true, sameSite: "Strict" },
    { name: "ai_earn_csrf", value: config.csrf, url: origin, path: "/", sameSite: "Strict" },
  );

  try {
    await page.goto(`${origin}/app.html#/digital-products`, { waitUntil: "domcontentloaded", timeout: 30_000 });
    await page.waitForFunction(() => typeof apiState !== "undefined" && apiState.account && apiState.csrf, { timeout: 25_000 });
    await page.evaluate(async (id) => {
      if (typeof openProductQaStudio !== "function") {
        throw new Error("Production Product QA Studio is unavailable for the existing owner-created job.");
      }
      await openProductQaStudio(id);
    }, jobId);
    await page.waitForFunction((id, revision, revisionDigest, packageDigest) => {
      const studio = document.getElementById("productQaStudio");
      const identity = document.getElementById("productQaStudioRevision")?.textContent || "";
      return studio && !studio.hidden
        && identity.includes(id)
        && identity.includes(revision)
        && identity.includes(revisionDigest)
        && identity.includes(packageDigest);
    }, { timeout: 30_000 }, jobId, revisionId, revisionHash, packageSha256);

    const previewPath = `/api/v1/workspace/factory/jobs/${encodeURIComponent(jobId)}/preview`;
    const evidenceBefore = await page.evaluate(async ({ jobId, previewPath, browserQaPath }) => {
      const [previewResponse, evidenceResponse] = await Promise.all([
        fetch(previewPath, { credentials: "same-origin", cache: "no-store" }),
        fetch(browserQaPath, { credentials: "same-origin", cache: "no-store" }),
      ]);
      const previewEnvelope = await previewResponse.json();
      const evidenceEnvelope = await evidenceResponse.json();
      const preview = previewEnvelope?.data?.preview || null;
      const evidence = evidenceEnvelope?.data?.evidence || null;
      return {
        preview_status: previewResponse.status,
        evidence_status: evidenceResponse.status,
        preview,
        evidence,
        active_job_id: jobId,
      };
    }, { jobId, previewPath, browserQaPath });
    assert.equal(evidenceBefore.preview_status, 200);
    assert.equal(evidenceBefore.evidence_status, 200);
    assert.equal(evidenceBefore.preview?.job_id, jobId);
    assert.equal(evidenceBefore.preview?.specification_revision_id, revisionId);
    assert.equal(evidenceBefore.preview?.specification_revision_hash, revisionHash);
    assert.equal(evidenceBefore.preview?.qa_report?.package_sha256, packageSha256);
    assert.equal(evidenceBefore.evidence?.job_id, jobId);
    assert.equal(evidenceBefore.evidence?.specification_revision_id, revisionId);
    assert.equal(evidenceBefore.evidence?.specification_revision_hash, revisionHash);
    assert.equal(evidenceBefore.evidence?.package_sha256, packageSha256);
    assert.equal(evidenceBefore.evidence?.browser_review?.observation_source, "generated_application_chromium");
    const browserCheckIds = [
      "browser_console_errors", "browser_interactions", "browser_accessibility",
      "browser_responsiveness", "browser_navigation", "browser_performance",
    ];
    assert.deepEqual(
      (evidenceBefore.evidence?.checks || []).filter((item) => item.id.startsWith("browser_")).map((item) => item.id).sort(),
      [...browserCheckIds].sort(),
    );
    assert.ok((evidenceBefore.evidence?.checks || []).filter((item) => item.id.startsWith("browser_")).every((item) => item.status === "passed"));

    const providerAttempt = await page.evaluate(async ({ providerPath, specificationId, revisionId, revisionHash }) => {
      const specificationPath = `/api/v1/workspace/product-specifications/${encodeURIComponent(specificationId)}`;
      const historyPath = specificationPath + "/generations";
      const requestBody = {
        mode: "ai",
        max_repair_attempts: 1,
        expected_revision_id: revisionId,
        expected_hash: revisionHash,
      };
      const csrfToken = apiState.csrf;
      const idempotencyKey = `owner-review-provider-${Date.now()}`;
      const response = await fetch(providerPath, {
        method: "POST",
        credentials: "same-origin",
        cache: "no-store",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrfToken,
          "Idempotency-Key": idempotencyKey,
        },
        body: JSON.stringify(requestBody),
      });
      const body = await response.json();
      const [specResponse, historyResponse] = await Promise.all([
        fetch(specificationPath, { credentials: "same-origin", cache: "no-store" }),
        fetch(historyPath, { credentials: "same-origin", cache: "no-store" }),
      ]);
      const specEnvelope = await specResponse.json();
      const historyEnvelope = await historyResponse.json();
      return {
        status: response.status,
        body,
        requestBody,
        csrfHeaderPresent: Boolean(csrfToken),
        idempotencyKey,
        specificationStatus: specResponse.status,
        historyStatus: historyResponse.status,
        specification: specEnvelope?.data?.specification || null,
        generations: historyEnvelope?.data?.generations || [],
      };
    }, { providerPath, specificationId, revisionId, revisionHash });
    assert.equal(providerAttempt.status, 409);
    assert.equal(providerAttempt.body?.error?.code, "generation_provider_unavailable");
    assert.deepEqual(providerAttempt.requestBody, {
      mode: "ai", max_repair_attempts: 1, expected_revision_id: revisionId, expected_hash: revisionHash,
    });
    assert.equal(providerAttempt.csrfHeaderPresent, true);
    assert.match(providerAttempt.idempotencyKey, /^owner-review-provider-/);
    assert.equal(providerAttempt.specificationStatus, 200);
    assert.equal(providerAttempt.historyStatus, 200);
    assert.equal(providerAttempt.specification?.id, specificationId);
    assert.equal(providerAttempt.specification?.revision_id, revisionId);
    assert.equal(providerAttempt.specification?.content_hash, revisionHash);
    assert.equal(providerAttempt.specification?.generation?.verification, "draft_unverified");
    assert.equal(providerAttempt.specification?.generation?.provider, "local_template");
    assert.deepEqual(providerAttempt.generations, [], "Provider refusal must not create a generation record or silently fall back");

    const humanForm = "#productQaHumanReview form.qa-human-review-form";
    await page.waitForSelector(humanForm, { visible: true, timeout: 15_000 });
    const reviewBindingBefore = await page.$eval("#productQaHumanReview", (node) => node.textContent || "");
    assert.ok(reviewBindingBefore.includes(jobId));
    assert.ok(reviewBindingBefore.includes(revisionId));
    assert.ok(reviewBindingBefore.includes(revisionHash));
    assert.ok(reviewBindingBefore.includes(packageSha256));
    const reviewNote = `Reviewed job ${jobId} rev ${revisionId} pkg SHA-256 ${packageSha256}; findings recorded.`;
    assert.ok(reviewNote.length >= 20 && reviewNote.length <= 200);
    await page.click(`${humanForm} input[type="checkbox"]`);
    await page.type(`${humanForm} textarea`, reviewNote);

    const reviewReadsBeforeFailure = browserQaTraffic.get;
    const reviewWritesBeforeFailure = browserQaTraffic.post;
    await page.click(`${humanForm} button[type="submit"]`);
    await page.waitForFunction(() => (document.getElementById("toastContainer")?.textContent || "")
      .includes("Synthetic QA evidence persistence outage for this test case."), { timeout: 10_000 });
    const failedRequestUi = await page.evaluate(() => ({
      toast: document.getElementById("toastContainer")?.textContent || "",
      formVisible: Boolean(document.querySelector("#productQaHumanReview form.qa-human-review-form")),
      signoff: document.getElementById("productQaHumanReview")?.textContent.includes("Owner human-review sign-off") || false,
    }));
    assert.match(failedRequestUi.toast, /Synthetic QA evidence persistence outage/i);
    assert.equal(failedRequestUi.formVisible, true, "A failed POST must leave the owner review form available for an explicit retry");
    assert.equal(failedRequestUi.signoff, false, "A failed POST must not render a successful owner sign-off");
    assert.equal(browserQaTraffic.post, reviewWritesBeforeFailure + 1, "The failed case must inject one exact browser-qa POST");
    assert.equal(browserQaTraffic.get, reviewReadsBeforeFailure, "A failed review POST must not trigger a success readback");
    assert.equal(injectedReviewWrite?.method, "POST");
    assert.equal(injectedReviewWrite?.path, browserQaPath);
    assert.deepEqual(injectedReviewWrite?.body, {
      checks: [{ id: "human_review_plan", status: "passed", evidence: reviewNote, failure_details: "" }],
      screenshots: [],
      specification_revision_id: revisionId,
      specification_revision_hash: revisionHash,
      package_sha256: packageSha256,
      observation_source: "manual_owner_review",
    });
    assert.ok(injectedReviewWrite?.headers?.["x-csrf-token"], "Owner-review POST must carry the authenticated CSRF header");
    assert.ok(injectedReviewWrite?.headers?.["idempotency-key"], "Owner-review POST must carry an idempotency key");

    const previousEvidence = await page.evaluate(async (path) => {
      const response = await fetch(path, { credentials: "same-origin", cache: "no-store" });
      return { status: response.status, body: await response.json() };
    }, browserQaPath);
    const previous = previousEvidence.body?.data?.evidence || null;
    assert.equal(previousEvidence.status, 200);
    assert.equal(browserQaTraffic.get, reviewReadsBeforeFailure + 1, "Only the explicit unchanged-evidence readback may follow the failed POST");
    assert.deepEqual(previous, evidenceBefore.evidence, "The injected failed request must not alter persisted browser evidence");

    const reviewReadsBeforeRetry = browserQaTraffic.get;
    const reviewWritesBeforeRetry = browserQaTraffic.post;
    await page.click(`${humanForm} button[type="submit"]`);
    await page.waitForFunction(() => (document.getElementById("productQaHumanReview")?.textContent || "")
      .includes("Owner human-review sign-off"), { timeout: 30_000 });
    assert.equal(browserQaTraffic.post, reviewWritesBeforeRetry + 1, "The explicit owner retry must issue one real POST");
    assert.equal(browserQaTraffic.get, reviewReadsBeforeRetry + 1, "The successful owner retry must perform one helper readback");
    await page.waitForFunction((id, revision, revisionDigest, packageDigest) => {
      const studioText = document.getElementById("productQaStudioRevision")?.textContent || "";
      const hostText = document.getElementById("productQaHumanReview")?.textContent || "";
      return studioText.includes(id) && studioText.includes(revision)
        && studioText.includes(revisionDigest) && studioText.includes(packageDigest)
        && hostText.includes(id) && hostText.includes(revision)
        && hostText.includes(revisionDigest) && hostText.includes(packageDigest);
    }, { timeout: 30_000 }, jobId, revisionId, revisionHash, packageSha256);

    const manualReadback = await page.evaluate(async (path) => {
      const response = await fetch(path, { credentials: "same-origin", cache: "no-store" });
      return { status: response.status, body: await response.json() };
    }, browserQaPath);
    const manualEvidence = manualReadback.body?.data?.evidence || null;
    assert.equal(manualReadback.status, 200);
    assert.equal(browserQaTraffic.get, reviewReadsBeforeRetry + 2, "The retry helper readback and explicit exact-binding readback must both complete");
    assert.equal(manualEvidence?.job_id, jobId);
    assert.equal(manualEvidence?.specification_revision_id, revisionId);
    assert.equal(manualEvidence?.specification_revision_hash, revisionHash);
    assert.equal(manualEvidence?.package_sha256, packageSha256);
    assert.equal(manualEvidence?.browser_review?.observation_source, "manual_owner_review");
    assert.match(manualEvidence?.browser_review?.evidence_note || "", /owner-claimed/i);
    const manualCheck = (manualEvidence?.checks || []).find((item) => item.id === "human_review_plan");
    assert.equal(manualCheck?.status, "passed");
    assert.equal(manualCheck?.evidence, reviewNote);

    await page.waitForFunction((id, revision, digest) => {
      const link = document.querySelector(`[data-job-download="${id}"]`);
      return Boolean(link)
        && link.dataset.jobRevisionId === revision
        && link.dataset.packageSha256 === digest;
    }, { timeout: 30_000 }, jobId, revisionId, packageSha256);
    const exportBinding = await page.$eval(`[data-job-download="${jobId}"]`, (link) => ({
      href: link.getAttribute("href"),
      jobId: link.dataset.jobDownload,
      revisionId: link.dataset.jobRevisionId,
      revisionHash: link.dataset.jobRevisionHash,
      packageSha256: link.dataset.packageSha256,
      label: link.getAttribute("aria-label") || link.textContent.trim(),
    }));
    assert.equal(exportBinding.href, downloadPath);
    assert.equal(exportBinding.jobId, jobId);
    assert.equal(exportBinding.revisionId, revisionId);
    assert.equal(exportBinding.revisionHash, revisionHash);
    assert.equal(exportBinding.packageSha256, packageSha256);
    assert.ok(exportBinding.label.includes(jobId) && exportBinding.label.includes(revisionId) && exportBinding.label.includes(packageSha256));

    const verifyButton = `[data-job-act="verify"][data-job-id="${jobId}"]`;
    await page.click(verifyButton);
    await page.waitForFunction(() => (document.getElementById("toastContainer")?.textContent || "").includes("Package ZIP & MANIFEST checksums verified."), { timeout: 10_000 });
    assert.deepEqual(packageVerificationResponses, [{
      method: "POST",
      path: `/api/v1/workspace/factory/jobs/${encodeURIComponent(jobId)}/verify`,
      status: 200,
    }], "The Product QA Verify ZIP action must verify this exact job successfully");

    const downloadResponse = await page.evaluate(async (path) => {
      const response = await fetch(path, { credentials: "same-origin", cache: "no-store" });
      const bytes = new Uint8Array(await response.arrayBuffer());
      const digest = await crypto.subtle.digest("SHA-256", bytes);
      const digestHex = Array.from(new Uint8Array(digest), (value) => value.toString(16).padStart(2, "0")).join("");
      return {
        status: response.status,
        content_type: response.headers.get("content-type") || "",
        content_disposition: response.headers.get("content-disposition") || "",
        byte_count: bytes.byteLength,
        sha256: digestHex,
      };
    }, downloadPath);
    assert.equal(downloadResponse.status, 200);
    assert.match(downloadResponse.content_type, /application\/zip/i);
    assert.equal(downloadResponse.sha256, packageSha256, "The authenticated package response body must match the exact QA-bound digest");
    const contentDisposition = downloadResponse.content_disposition;
    const filenameMatch = contentDisposition.match(/filename="([^"]+)"/i);
    assert.ok(filenameMatch, `The authenticated package response omitted a safe filename: ${contentDisposition}`);
    const requestsBeforeBrowserDownload = packageDownloadRequests.length;
    await page.click(`[data-job-download="${jobId}"]`);
    const downloaded = await waitForCompletedDownload(downloadDir);
    assert.equal(packageDownloadRequests.length, requestsBeforeBrowserDownload + 1, "The exact-bound download link must issue one same-origin GET");
    assert.equal(downloaded.filename, filenameMatch[1]);
    const downloadedBytes = readFileSync(downloaded.path);
    const downloadedSha256 = createHash("sha256").update(downloadedBytes).digest("hex");
    assert.equal(downloadedSha256, packageSha256, "The owner ZIP download must be the exact QA-bound package bytes");
    assert.ok(downloadedBytes.length > 0);

    const exactQaAfterReview = await page.evaluate(async (previewPath) => {
      const response = await fetch(previewPath, { credentials: "same-origin", cache: "no-store" });
      const body = await response.json();
      return { status: response.status, preview: body?.data?.preview || null };
    }, previewPath);
    assert.equal(exactQaAfterReview.status, 200);
    assert.equal(exactQaAfterReview.preview?.job_id, jobId);
    assert.equal(exactQaAfterReview.preview?.specification_revision_id, revisionId);
    assert.equal(exactQaAfterReview.preview?.specification_revision_hash, revisionHash);
    assert.equal(exactQaAfterReview.preview?.qa_report?.package_sha256, packageSha256);
    assert.equal(exactQaAfterReview.preview?.qa_report?.server_passed, true);
    assert.equal(exactQaAfterReview.preview?.qa_report?.browser_gate?.status, "passed");
    assert.equal(exactQaAfterReview.preview?.qa_report?.acceptance_gate?.passed, false);
    assert.equal(exactQaAfterReview.preview?.qa_report?.passed, false, "Incomplete manual acceptance criteria must remain a visible review blocker");
    assert.equal(exactQaAfterReview.preview?.qa_report?.status, "pending_review");
    assert.equal(exactQaAfterReview.preview?.stage, "quality_review", "The journey must not silently approve the product for sale");

    assert.equal(injectedReviewWriteUsed, true, "The failed-request case did not intercept the exact review POST");
    assert.deepEqual(externalRequests, [], "Owner review/export attempted external HTTP(S)");
    assert.deepEqual(unexpectedFailedRequests, [], "Owner review/export produced an unexpected failed request/response");
    assert.deepEqual(unexpectedConsoleErrors, [], "Owner review/export produced an unexpected console error");
    assert.deepEqual(pageErrors, [], "Owner review/export produced a browser page error");
    assert.equal(expectedProviderRefusals.length, 1, "The provider-unavailable response was not observed exactly once");
    assert.equal(expectedFailedReviewWrites.length, 1, "The injected 503 review-write response was not observed exactly once");
    assert.equal(expectedOptionalPolicyFallbacks.every((item) => item.method === "GET" && item.status === 404), true);

    return {
      job_id: jobId,
      specification_id: specificationId,
      revision_id: revisionId,
      revision_hash: revisionHash,
      package_sha256: packageSha256,
      provider_unavailable: {
        status: providerAttempt.status,
        code: providerAttempt.body?.error?.code,
        request_body: providerAttempt.requestBody,
        no_generation_created: providerAttempt.generations.length === 0,
        draft_verification: providerAttempt.specification?.generation?.verification,
        draft_provider: providerAttempt.specification?.generation?.provider,
        exact_job_id: jobId,
        exact_revision_id: revisionId,
        exact_revision_hash: revisionHash,
        exact_package_sha256: packageSha256,
      },
      failed_review_request: {
        status: expectedFailedReviewWrites[0].status,
        path: injectedReviewWrite.path,
        job_id_in_path: jobId,
        request_body: injectedReviewWrite.body,
        csrf_present: Boolean(injectedReviewWrite.headers["x-csrf-token"]),
        idempotency_key_present: Boolean(injectedReviewWrite.headers["idempotency-key"]),
        no_false_signoff: failedRequestUi.signoff === false,
        persisted_evidence_unchanged: true,
        retry_readback_status: manualReadback.status,
      },
      manual_review: {
        readback_status: manualReadback.status,
        job_id: manualEvidence.job_id,
        revision_id: manualEvidence.specification_revision_id,
        revision_hash: manualEvidence.specification_revision_hash,
        package_sha256: manualEvidence.package_sha256,
        observation_source: manualEvidence.browser_review.observation_source,
        review_status: manualCheck.status,
        evidence: manualCheck.evidence,
      },
      export: {
        href: exportBinding.href,
        job_id: exportBinding.jobId,
        revision_id: exportBinding.revisionId,
        revision_hash: exportBinding.revisionHash,
        package_sha256: exportBinding.packageSha256,
        download_status: downloadResponse.status,
        response_byte_count: downloadResponse.byte_count,
        response_sha256: downloadResponse.sha256,
        filename: downloaded.filename,
        byte_count: downloadedBytes.length,
        downloaded_sha256: downloadedSha256,
        server_qa_passed: exactQaAfterReview.preview.qa_report.server_passed,
        acceptance_gate_passed: exactQaAfterReview.preview.qa_report.acceptance_gate.passed,
        overall_qa_status: exactQaAfterReview.preview.qa_report.status,
        browser_gate_status: exactQaAfterReview.preview.qa_report.browser_gate.status,
        stage: exactQaAfterReview.preview.stage,
      },
      external_requests: externalRequests,
      unexpected_failed_requests: unexpectedFailedRequests,
      expected_provider_refusals: expectedProviderRefusals,
      expected_failed_review_writes: expectedFailedReviewWrites,
      expected_optional_policy_fallbacks: expectedOptionalPolicyFallbacks,
      expected_status_console_errors: expectedStatusConsoleErrors,
      page_errors: pageErrors,
    };
  } finally {
    await browser.close();
  }
}

main().then((result) => {
  if (result) console.log(RESULT_MARKER + JSON.stringify(result));
}).catch((error) => {
  console.error(error?.stack || String(error));
  process.exitCode = 1;
});
