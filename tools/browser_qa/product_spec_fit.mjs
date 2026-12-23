#!/usr/bin/env node
/**
 * Real Chromium regression for authenticated Spec Studio fit disclosure.
 * This tests only the owner UI + fit API and deliberately does not execute a
 * generated project or claim per-job Product Factory browser evidence.
 */
import assert from "node:assert/strict";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";
import chromium, { inflate, setupLambdaEnvironment } from "@sparticuz/chromium";

const here = dirname(fileURLToPath(import.meta.url));
const repoRoot = resolve(here, "../..");
const baseUrl = process.env.AI_EARN_DASHBOARD_TEST_URL || "";
const session = process.env.AI_EARN_DASHBOARD_SESSION || "";
const csrf = process.env.AI_EARN_DASHBOARD_CSRF || "";
const idea = "Create a service business website for independent tutors with booking, payment checkout, and automatic payout settlement. No accounts or customer portal.";
const ownerReviewCriterion = "The owner completes a manual review of the exact approved package and records findings against the approved revision before any sale approval.";
const expectFitUnavailable = process.env.AI_EARN_DASHBOARD_EXPECT_FIT_UNAVAILABLE === "1";
const unavailableSpecId = process.env.AI_EARN_DASHBOARD_SPECIFICATION_ID || "";
const runFactoryJourney = process.env.AI_EARN_DASHBOARD_FULL_FACTORY_JOURNEY === "1";
const linkedProductId = process.env.AI_EARN_DASHBOARD_PRODUCT_ID || "";
assert.ok(baseUrl && session && csrf, "Spec fit browser regression requires a local test URL, session, and CSRF cookie");
if (expectFitUnavailable) assert.ok(/^[0-9a-f]{32}$/.test(unavailableSpecId), "Unavailable-fit regression requires a specification ID");
if (runFactoryJourney) {
  assert.match(linkedProductId, /^[0-9a-f]{32}$/, "Full factory journey requires an owner-scoped product ID");
  assert.equal(expectFitUnavailable, false, "Full factory journey cannot run in unavailable-fit mode");
}
const origin = new URL(baseUrl).origin;
const externalRequests = [];
const failedRequests = [];
const expectedOptionalFallbacks = [];
const expectedOptionalPolicyConsoleErrors = [];
const expectedFitUnavailableConsoleErrors = [];
const pageErrors = [];
const dialogMessages = [];
let acceptNextConfirmation = false;
let browser;

async function configureChromium() {
  const packageUrl = import.meta.resolve("@sparticuz/chromium");
  const packageBuild = dirname(fileURLToPath(packageUrl));
  const al2023Archive = resolve(packageBuild, "../bin/al2023.tar.br");
  const libraries = await inflate(al2023Archive);
  setupLambdaEnvironment(resolve(libraries, "lib"));
  const executablePath = await chromium.executablePath();
  const forbiddenArgs = new Set([
    "--disable-web-security",
    "--allow-running-insecure-content",
    "--disable-site-isolation-trials",
  ]);
  // Without a GPU, painting the dashboard's effects through WebGL freezes the browser for seconds.
  const args = [...chromium.args.filter((arg) => !forbiddenArgs.has(arg) && !arg.startsWith("--disable-features=")), "--disable-gpu"];
  assert.ok(!args.some((arg) => forbiddenArgs.has(arg) || arg.startsWith("--disable-features=")));
  return { args, executablePath };
}

async function main() {
  const { args, executablePath } = await configureChromium();
  browser = await puppeteer.launch({ args, executablePath, headless: true, timeout: 30_000 });
  const page = await browser.newPage();
  await page.setViewport({ width: 1440, height: 900, deviceScaleFactor: 1 });
  await page.evaluateOnNewDocument(() => {
    window.__specFitApiCalls = [];
    window.__factoryJourneyApiCalls = [];
    window.__runButtonAtRequest = null;
    const originalFetch = window.fetch.bind(window);
    window.fetch = async (...args) => {
      const input = args[0];
      const options = args[1] || {};
      const rawUrl = typeof input === "string" ? input : input.url;
      const method = String(options.method || input.method || "GET").toUpperCase();
      const url = new URL(rawUrl, window.location.href);
      const requestHeaders = new Headers(options.headers || (input instanceof Request ? input.headers : undefined) || {});
      const bodyText = typeof options.body === "string" ? options.body : "";
      let requestBody = null;
      if (bodyText) {
        try { requestBody = JSON.parse(bodyText); } catch (_) {}
      }
      if (url.pathname.endsWith("/run") && url.pathname.includes("/factory/jobs/")) {
        const button = document.querySelector('[data-job-act="run"]');
        window.__runButtonAtRequest = button ? { disabled: button.disabled, label: button.textContent.trim() } : null;
      }
      const response = await originalFetch(...args);
      if (url.pathname.startsWith("/api/v1/workspace/product-specifications")) {
        const responseBody = await response.clone().json().catch(() => null);
        window.__specFitApiCalls.push({
          path: url.pathname,
          search: url.search,
          method,
          requestBody,
          csrf: requestHeaders.get("X-CSRF-Token") || "",
          idempotencyKey: requestHeaders.get("Idempotency-Key") || "",
          status: response.status,
          responseBody,
        });
      }
      if (url.pathname.startsWith("/api/v1/workspace/factory/jobs")) {
        const responseBody = await response.clone().json().catch(() => null);
        window.__factoryJourneyApiCalls.push({
          path: url.pathname,
          search: url.search,
          method,
          requestBody,
          csrf: requestHeaders.get("X-CSRF-Token") || "",
          idempotencyKey: requestHeaders.get("Idempotency-Key") || "",
          status: response.status,
          responseBody,
        });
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
  page.on("requestfailed", (request) => {
    failedRequests.push({ url: request.url(), error: request.failure()?.errorText || "failed" });
  });
  page.on("response", (response) => {
    if (!response.url().startsWith(origin + "/api/") || response.ok()) return;
    const record = { method: response.request().method(), url: response.url(), status: response.status() };
    const pathname = new URL(response.url()).pathname;
    if (pathname === "/api/v1/pilot/policy" && response.status() === 404 && record.method === "GET") {
      // Existing optional registration-policy lookup is intentionally unavailable
      // on the local dashboard server and is caught by production app.js. Keep it
      // visible in the report without treating it as a fit-journey API failure.
      expectedOptionalFallbacks.push(record);
      return;
    }
    failedRequests.push(record);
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
      expectedOptionalPolicyConsoleErrors.push("console: " + text);
      return;
    }
    if (/Failed to load resource: the server responded with a status of 409 \(Conflict\)/i.test(text)) {
      expectedFitUnavailableConsoleErrors.push("console: " + text);
      return;
    }
    pageErrors.push("console: " + text);
  });
  page.on("pageerror", (error) => pageErrors.push("pageerror: " + String(error.message || error).slice(0, 240)));
  await page.setCookie(
    { name: "ai_earn_session", value: session, url: baseUrl, path: "/", httpOnly: true, sameSite: "Strict" },
    { name: "ai_earn_csrf", value: csrf, url: baseUrl, path: "/", sameSite: "Strict" },
  );

  try {
    await page.goto(`${baseUrl}/app.html#/product-specifications`, { waitUntil: "domcontentloaded", timeout: 30_000 });
    await page.waitForFunction(() => typeof ProductSpecifications !== "undefined" && document.getElementById("specCreateForm"), { timeout: 20_000 });
    await page.waitForFunction(() => document.querySelector("#specProductInput option"), { timeout: 20_000 });

    if (expectFitUnavailable) {
      await page.waitForFunction((id) => Array.from(document.querySelectorAll("#specSavedList [data-spec-open]"))
        .some((button) => button.dataset.specOpen === id), { timeout: 20_000 }, unavailableSpecId);
      await page.click(`#specSavedList [data-spec-open="${unavailableSpecId}"]`);
      await page.waitForFunction(() => {
        const workspace = document.getElementById("specActiveWorkspace");
        return workspace && !workspace.hidden;
      }, { timeout: 20_000 });
      await page.click('[data-spec-tab="fit"]');
      await page.waitForFunction(() => /fit evaluation unavailable/i.test(document.getElementById("specFitStatus")?.textContent || ""), { timeout: 20_000 });
      await page.waitForNetworkIdle({ idleTime: 400, timeout: 5_000 }).catch(() => {});
      const result = await page.evaluate(() => {
        const calls = window.__specFitApiCalls || [];
        const fitCalls = calls.filter((item) => item.method === "GET" && item.path.endsWith("/fit"));
        const acknowledgmentLookups = calls.filter((item) => item.method === "GET" && item.path.endsWith("/fit/acknowledgment"));
        const writes = calls.filter((item) => item.method === "POST" && item.path.endsWith("/fit/acknowledge"));
        return {
          fitCalls,
          acknowledgmentLookupCount: acknowledgmentLookups.length,
          acknowledgmentWriteCount: writes.length,
          fitStatus: document.getElementById("specFitStatus")?.textContent || "",
          checkboxDisabled: document.getElementById("specFitAcknowledgeConfirm")?.disabled !== false,
          buttonDisabled: document.getElementById("specFitAcknowledgeButton")?.disabled !== false,
          acknowledgmentFormHidden: document.getElementById("specFitAcknowledgmentForm")?.hidden === true,
        };
      });
      assert.ok(result.fitCalls.length > 0, "The real UI did not request fit");
      assert.ok(result.fitCalls.every((call) => call.status === 409 && call.responseBody?.error?.code === "fit_evaluation_unavailable"),
        "The local API did not return the expected typed fit-unavailable response");
      assert.ok(result.acknowledgmentLookupCount > 0, "The UI did not load persisted acknowledgment state");
      assert.equal(result.acknowledgmentWriteCount, 0, "Unavailable fit must never produce an acknowledgment write");
      assert.match(result.fitStatus, /no acknowledgment can be recorded/i);
      assert.equal(result.checkboxDisabled, true);
      assert.equal(result.buttonDisabled, true);
      assert.equal(result.acknowledgmentFormHidden, true);
      const expectedFitFailures = failedRequests.filter((item) => item.status === 409 && new URL(item.url).pathname.endsWith("/fit"));
      assert.equal(expectedFitFailures.length, result.fitCalls.length, "The expected fit-unavailable responses were not fully accounted for");
      assert.deepEqual(failedRequests.filter((item) => !expectedFitFailures.includes(item)), [], "Unexpected local request failures occurred");
      assert.deepEqual(externalRequests, [], "Spec Studio attempted an external HTTP(S) request");
      assert.equal(expectedOptionalPolicyConsoleErrors.length, expectedOptionalFallbacks.length,
        "A 404 console message did not correspond one-for-one with the known optional pilot-policy fallback");
      assert.equal(expectedFitUnavailableConsoleErrors.length, result.fitCalls.length,
        "A 409 console message did not correspond one-for-one with the controlled fit-unavailable response");
      assert.deepEqual(pageErrors, [], "Spec Studio raised an unrelated browser console/page error");
      console.log("PRODUCT_SPEC_FIT_UNAVAILABLE_RESULT=" + JSON.stringify({
        specification_id: unavailableSpecId,
        fit_unavailable_status: result.fitCalls[0].status,
        fit_unavailable_code: result.fitCalls[0].responseBody.error.code,
        acknowledgment_lookup_count: result.acknowledgmentLookupCount,
        acknowledgment_write_count: result.acknowledgmentWriteCount,
        checkbox_disabled: result.checkboxDisabled,
        button_disabled: result.buttonDisabled,
        acknowledgment_form_hidden: result.acknowledgmentFormHidden,
        external_requests: externalRequests,
        expected_optional_policy_fallbacks: expectedOptionalFallbacks,
        expected_fit_unavailable_console_errors: expectedFitUnavailableConsoleErrors,
        page_errors: pageErrors,
      }));
      return;
    }

    if (runFactoryJourney) {
      await page.waitForFunction((id) => Array.from(document.querySelectorAll("#specProductInput option"))
        .some((option) => option.value === id), { timeout: 20_000 }, linkedProductId);
      await page.select("#specProductInput", linkedProductId);
    }
    await page.select("#specTypeInput", "website_asset");
    await page.$eval("#specIdeaInput", (input, value) => { input.value = value; }, idea);
    await page.$eval("#specCreateForm", (form) => form.requestSubmit());
    await page.waitForFunction(() => {
      const workspace = document.getElementById("specActiveWorkspace");
      const generation = document.getElementById("specGenerationProvenance");
      return workspace && !workspace.hidden && generation?.textContent.includes("draft_unverified");
    }, { timeout: 30_000 });

    if (runFactoryJourney) {
      await page.click('[data-spec-tab="controls"]');
      await page.waitForFunction(() => document.getElementById("specPaneControls")?.hidden === false, { timeout: 5_000 });
      const previousRevisionId = await page.evaluate(() => {
        const create = (window.__specFitApiCalls || []).find((item) =>
          item.method === "POST" && item.path === "/api/v1/workspace/product-specifications");
        return create?.responseBody?.data?.specification?.revision_id || "";
      });
      assert.ok(previousRevisionId, "The owner-created specification revision was not captured before review criteria editing");
      await page.$eval("#specAcceptance", (input, criterion) => {
        const existing = input.value.split(/\r?\n/).map((item) => item.trim()).filter(Boolean);
        if (!existing.includes(criterion)) existing.push(criterion);
        input.value = existing.join("\n");
        input.dispatchEvent(new Event("input", { bubbles: true }));
      }, ownerReviewCriterion);
      await page.click("#specSaveButton");
      await page.waitForFunction((id, previous) => (window.__specFitApiCalls || []).some((item) =>
        item.method === "PATCH"
        && item.path === "/api/v1/workspace/product-specifications/" + id
        && item.status === 200
        && item.responseBody?.data?.specification?.revision_id !== previous
        && item.responseBody?.data?.specification?.content?.acceptance_criteria?.includes("The owner completes a manual review of the exact approved package and records findings against the approved revision before any sale approval.")),
      { timeout: 20_000 }, (await page.evaluate(() => (window.__specFitApiCalls || []).find((item) =>
        item.method === "POST" && item.path === "/api/v1/workspace/product-specifications")?.responseBody?.data?.specification?.id || "")), previousRevisionId);
    }

    await page.click('[data-spec-tab="fit"]');
    await page.waitForFunction(() => {
      const fit = document.getElementById("specFitStatus")?.textContent || "";
      const acknowledgment = document.getElementById("specFitAcknowledgeConfirm");
      return /blocking/i.test(fit) && acknowledgment;
    }, { timeout: 30_000 });

    await page.waitForNetworkIdle({ idleTime: 400, timeout: 10_000 }).catch(() => {});
    const before = await page.evaluate(() => {
      const calls = window.__specFitApiCalls || [];
      const create = calls.find((item) => item.method === "POST" && item.path === "/api/v1/workspace/product-specifications");
      const createdSpec = create?.responseBody?.data?.specification || null;
      const specificationPath = "/api/v1/workspace/product-specifications/" + (createdSpec?.id || "");
      const update = [...calls].reverse().find((item) =>
        item.method === "PATCH" && item.path === specificationPath && item.status === 200);
      const spec = update?.responseBody?.data?.specification || createdSpec;
      const revisionFromQuery = (item) => new URLSearchParams(item.search || "").get("revision_id") || "";
      const fitCall = [...calls].reverse().find((item) =>
        item.method === "GET" && item.path === specificationPath + "/fit"
        && revisionFromQuery(item) === spec?.revision_id && item.status === 200);
      const ackLookup = [...calls].reverse().find((item) =>
        item.method === "GET" && item.path === specificationPath + "/fit/acknowledgment"
        && revisionFromQuery(item) === spec?.revision_id && item.status === 200);
      const fit = fitCall?.responseBody?.data?.fit || null;
      const confirm = document.getElementById("specFitAcknowledgeConfirm");
      const button = document.getElementById("specFitAcknowledgeButton");
      return {
        createStatus: create?.status || 0,
        createRequestBody: create?.requestBody || null,
        createdSpec,
        updateStatus: update?.status || 0,
        createCsrf: create?.csrf || "",
        createIdempotencyKey: create?.idempotencyKey || "",
        spec,
        fit,
        fitCallRevisionId: revisionFromQuery(fitCall || {}),
        ackLookupStatus: ackLookup?.status || 0,
        ackLookupRevisionId: revisionFromQuery(ackLookup || {}),
        ackLookupValue: ackLookup?.responseBody?.data?.fit_acknowledgment,
        confirmInitiallyUnchecked: confirm ? !confirm.checked : false,
        buttonInitiallyDisabled: button ? button.disabled : false,
        displayedRevision: document.getElementById("specRevisionHash")?.textContent || "",
        displayedGeneration: document.getElementById("specGenerationProvenance")?.textContent || "",
        displayedFit: (document.getElementById("specFitEvaluation")?.textContent || "") + " " +
          (document.getElementById("specFitRequirements")?.textContent || ""),
      };
    });
    assert.equal(before.createStatus, 201, "The real Spec Studio form did not create the draft");
    if (runFactoryJourney) {
      assert.equal(before.createRequestBody?.product_id, linkedProductId, "The specification must be linked through the real create form");
      assert.ok(before.createCsrf, "Specification creation must carry the authenticated CSRF token");
      assert.ok(before.createIdempotencyKey, "Specification creation must carry an idempotency key");
      assert.equal(before.spec?.product_id, linkedProductId, "The server did not retain the selected owner-scoped product");
      assert.equal(before.updateStatus, 200, "The owner must save the manual-review acceptance criterion through Spec Studio");
      assert.notEqual(before.createdSpec?.revision_id, before.spec?.revision_id, "Editing acceptance criteria must create a new immutable revision");
      assert.ok(before.spec?.content?.acceptance_criteria?.includes(ownerReviewCriterion), "The saved exact revision must require manual owner review");
      assert.equal(before.spec?.generation?.verification, "draft_unverified", "An owner-edited revision must remain unverified");
      assert.equal(before.createdSpec?.generation?.provider, "local_template", "The owner journey must use no live provider");
    }
    assert.equal(before.ackLookupStatus, 200, "The UI did not fetch persisted fit acknowledgment state");
    assert.equal(before.ackLookupValue, null, "New spec unexpectedly had a fit acknowledgment");
    assert.ok(before.spec?.revision_id && before.spec?.content_hash);
    assert.equal(before.fitCallRevisionId, before.spec.revision_id, "Fit must be evaluated for the latest saved revision");
    assert.equal(before.ackLookupRevisionId, before.spec.revision_id, "Acknowledgment state must be looked up for the latest saved revision");
    assert.equal(before.fit?.specification_id, before.spec.id);
    assert.equal(before.fit?.revision_id, before.spec.revision_id);
    assert.equal(before.fit?.revision_hash, before.spec.content_hash);
    assert.equal(before.fit?.blocking, true);
    assert.equal(before.fit?.evaluable, true);
    const blockers = before.fit.requirements.filter((item) => ["partially_supported", "unsupported"].includes(item.status));
    assert.ok(blockers.length > 0, "Synthetic payment requirement did not produce a blocking fit");
    assert.ok(blockers.some((item) => /payment|checkout|payout/i.test(item.missing)), "Expected missing payment capability was not disclosed");
    assert.match(before.displayedRevision, new RegExp(before.spec.revision_id));
    assert.match(before.displayedRevision, new RegExp(before.spec.content_hash));
    assert.match(before.displayedFit, new RegExp(before.spec.revision_id));
    assert.match(before.displayedFit, new RegExp(before.spec.content_hash));
    assert.match(before.displayedFit, /payment|checkout|payout/i);
    assert.match(before.displayedGeneration, /local_template/i);
    assert.match(before.displayedGeneration, /draft_unverified/i);
    assert.match(before.displayedGeneration, /AI assumption/i);
    assert.match(before.displayedGeneration, /verify before relying/i);
    assert.doesNotMatch(before.displayedGeneration, /provider verified|verified provider/i);
    assert.equal(before.confirmInitiallyUnchecked, true, "Owner acknowledgment must start unchecked");
    assert.equal(before.buttonInitiallyDisabled, true, "Owner acknowledgment must be disabled before confirmation");

    const originalDescription = await page.$eval("#specDescription", (input) => input.value);
    await page.$eval("#specDescription", (input) => {
      input.value += " Unsaved fit-control regression edit.";
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await page.waitForFunction(() => /unsaved specification edits/i.test(document.getElementById("specFitStatus")?.textContent || ""));
    const unsavedControls = await page.evaluate(() => ({
      checkboxDisabled: document.getElementById("specFitAcknowledgeConfirm")?.disabled,
      buttonDisabled: document.getElementById("specFitAcknowledgeButton")?.disabled,
      formHidden: document.getElementById("specFitAcknowledgmentForm")?.hidden,
    }));
    assert.deepEqual(unsavedControls, { checkboxDisabled: true, buttonDisabled: true, formHidden: true },
      "Unsaved requirements must fail closed and hide acknowledgment controls");
    await page.$eval("#specDescription", (input, value) => {
      input.value = value;
      input.dispatchEvent(new Event("input", { bubbles: true }));
    }, originalDescription);
    await page.waitForFunction(() => /blocking requirements detected/i.test(document.getElementById("specFitStatus")?.textContent || "") &&
      document.getElementById("specFitAcknowledgeConfirm")?.disabled === false, { timeout: 5_000 });

    await page.click("#specFitAcknowledgeConfirm");
    await page.waitForFunction(() => document.getElementById("specFitAcknowledgeButton")?.disabled === false, { timeout: 5000 });
    await page.click("#specFitAcknowledgeButton");
    await page.waitForFunction(() => /acknowledged/i.test(document.getElementById("specFitAckStatus")?.textContent || ""), { timeout: 20_000 });
    await page.waitForNetworkIdle({ idleTime: 400, timeout: 5_000 }).catch(() => {});

    const after = await page.evaluate(() => {
      const calls = window.__specFitApiCalls || [];
      const create = calls.find((item) => item.method === "POST" && item.path === "/api/v1/workspace/product-specifications");
      const createdSpec = create?.responseBody?.data?.specification || null;
      const specificationPath = "/api/v1/workspace/product-specifications/" + (createdSpec?.id || "");
      const update = [...calls].reverse().find((item) =>
        item.method === "PATCH" && item.path === specificationPath && item.status === 200);
      const spec = update?.responseBody?.data?.specification || createdSpec;
      const revisionFromQuery = (item) => new URLSearchParams(item.search || "").get("revision_id") || "";
      const fitCall = [...calls].reverse().find((item) =>
        item.method === "GET" && item.path === specificationPath + "/fit"
        && revisionFromQuery(item) === spec?.revision_id && item.status === 200);
      const fit = fitCall?.responseBody?.data?.fit || null;
      const write = [...calls].reverse().find((item) =>
        item.method === "POST" && item.path === specificationPath + "/fit/acknowledge");
      return {
        write,
        fit,
        spec,
        fitCallRevisionId: revisionFromQuery(fitCall || {}),
        acknowledgmentStatus: write?.status || 0,
        acknowledgmentUi: document.getElementById("specFitAckStatus")?.textContent || "",
      };
    });
    assert.ok(after.write, "The UI did not submit a fit acknowledgment");
    assert.equal(after.acknowledgmentStatus, 201);
    assert.ok(after.write.csrf, "Fit acknowledgment must carry the authenticated CSRF token");
    assert.ok(after.write.idempotencyKey, "Fit acknowledgment must carry an idempotency key");
    assert.equal(after.fitCallRevisionId, after.spec.revision_id, "The acknowledged fit must be the latest saved revision evaluation");
    assert.equal(after.write.requestBody?.revision_id, after.spec.revision_id);
    assert.equal(after.write.requestBody?.content_hash, after.spec.content_hash);
    assert.equal(after.write.requestBody?.confirmed, true);
    assert.deepEqual(
      after.write.requestBody?.blocking_requirements,
      after.fit.requirements
        .filter((item) => ["partially_supported", "unsupported"].includes(item.status))
        .map(({ requirement_id, status, missing }) => ({ requirement_id, status, missing })),
      "The write must preserve the exact currently displayed blocking set",
    );

    await page.reload({ waitUntil: "domcontentloaded", timeout: 30_000 });
    await page.waitForFunction((id) => Array.from(document.querySelectorAll("#specSavedList [data-spec-open]"))
      .some((button) => button.dataset.specOpen === id), { timeout: 20_000 }, before.spec.id);
    await page.click(`#specSavedList [data-spec-open="${before.spec.id}"]`);
    await page.waitForFunction(() => {
      const workspace = document.getElementById("specActiveWorkspace");
      return workspace && !workspace.hidden && document.getElementById("specRevisionHash")?.textContent.includes("SHA-256");
    }, { timeout: 20_000 });
    await page.click('[data-spec-tab="fit"]');
    await page.waitForFunction(() => /acknowledged/i.test(document.getElementById("specFitAckStatus")?.textContent || ""), { timeout: 20_000 });
    await page.waitForNetworkIdle({ idleTime: 400, timeout: 5_000 }).catch(() => {});
    const persisted = await page.evaluate(() => ({
      revision: document.getElementById("specRevisionHash")?.textContent || "",
      acknowledgment: document.getElementById("specFitAckStatus")?.textContent || "",
      acknowledgmentFormHidden: document.getElementById("specFitAcknowledgmentForm")?.hidden === true,
    }));
    assert.match(persisted.revision, new RegExp(before.spec.content_hash));
    assert.match(persisted.acknowledgment, /acknowledged/i);
    assert.equal(persisted.acknowledgmentFormHidden, true, "An already acknowledged revision must not offer a second acknowledgment form");

    let factoryJourneyResult = null;
    if (runFactoryJourney) {
      const specificationId = before.spec.id;
      const revisionId = before.spec.revision_id;
      const revisionHash = before.spec.content_hash;
      const displayed = await page.evaluate(() => ({
        revision: document.getElementById("specRevisionHash")?.textContent || "",
        acknowledgment: document.getElementById("specFitAckStatus")?.textContent || "",
      }));
      assert.match(displayed.revision, new RegExp(revisionId));
      assert.match(displayed.revision, new RegExp(revisionHash));
      assert.match(displayed.acknowledgment, /acknowledged/i);

      await page.click('[data-spec-tab="approval"]');
      const approvalControlsBefore = await page.evaluate(() => ({
        errors: document.getElementById("specValidationErrors")?.textContent || "",
        confirmChecked: document.getElementById("specApproveConfirm")?.checked,
        buttonDisabled: document.getElementById("specApproveButton")?.disabled,
      }));
      assert.match(approvalControlsBefore.errors, /sufficiency checks passed/i);
      assert.equal(approvalControlsBefore.confirmChecked, false, "Exact-revision approval must start unchecked");
      assert.equal(approvalControlsBefore.buttonDisabled, true, "Approval must remain disabled until owner confirmation");
      await page.click("#specApproveConfirm");
      await page.waitForFunction(() => document.getElementById("specApproveButton")?.disabled === false, { timeout: 5_000 });
      await page.click("#specApproveButton");
      await page.waitForFunction((id) => (window.__specFitApiCalls || []).some((item) =>
        item.method === "POST" && item.path === "/api/v1/workspace/product-specifications/" + id + "/approve"),
      { timeout: 20_000 }, specificationId);
      const approval = await page.evaluate((id) => {
        const path = "/api/v1/workspace/product-specifications/" + id + "/approve";
        const calls = (window.__specFitApiCalls || []).filter((item) => item.method === "POST" && item.path === path);
        return { callCount: calls.length, call: calls[0] || null, buttonLabel: document.getElementById("specApproveButton")?.textContent || "" };
      }, specificationId);
      assert.equal(approval.callCount, 1, "The owner UI must submit one approval for this revision");
      assert.equal(approval.call.status, 200);
      assert.deepEqual(approval.call.requestBody, { revision_id: revisionId, content_hash: revisionHash, confirmed: true });
      assert.ok(approval.call.csrf, "Approval request must carry the authenticated CSRF token");
      assert.ok(approval.call.idempotencyKey, "Approval request must carry an idempotency key");
      const approvedSpec = approval.call.responseBody?.data?.specification;
      assert.equal(approvedSpec?.id, specificationId);
      assert.equal(approvedSpec?.revision_id, revisionId);
      assert.equal(approvedSpec?.content_hash, revisionHash);
      assert.equal(approvedSpec?.approved, true, "The exact fit-acknowledged revision was not approved");
      assert.match(approval.buttonLabel, /revision approved/i);

      await page.click('[data-spec-tab="approval"]');
      const queueControlsBefore = await page.evaluate(() => ({
        confirmDisabled: document.getElementById("specFactoryQueueConfirm")?.disabled,
        confirmChecked: document.getElementById("specFactoryQueueConfirm")?.checked,
        buttonDisabled: document.getElementById("specFactoryQueueButton")?.disabled,
        message: document.getElementById("specFactoryQueueMessage")?.textContent || "",
      }));
      assert.equal(queueControlsBefore.confirmDisabled, false, "Queueing must be enabled only after approval and product linkage");
      assert.equal(queueControlsBefore.confirmChecked, false, "Queue confirmation must start unchecked");
      assert.equal(queueControlsBefore.buttonDisabled, true, "Queue action must require explicit confirmation");
      assert.match(queueControlsBefore.message, /confirm the linked product and exact revision/i);
      await page.click("#specFactoryQueueConfirm");
      await page.waitForFunction(() => document.getElementById("specFactoryQueueButton")?.disabled === false, { timeout: 5_000 });
      await page.click("#specFactoryQueueButton");
      await page.waitForFunction((id) => (window.__specFitApiCalls || []).some((item) =>
        item.method === "POST" && item.path === "/api/v1/workspace/product-specifications/" + id + "/factory-job"),
      { timeout: 20_000 }, specificationId);
      const queued = await page.evaluate((id) => {
        const path = "/api/v1/workspace/product-specifications/" + id + "/factory-job";
        const calls = (window.__specFitApiCalls || []).filter((item) => item.method === "POST" && item.path === path);
        return {
          callCount: calls.length,
          call: calls[0] || null,
          message: document.getElementById("specFactoryQueueMessage")?.textContent || "",
        };
      }, specificationId);
      assert.equal(queued.callCount, 1, "The owner UI must queue one factory job for this revision");
      assert.equal(queued.call.status, 201);
      assert.deepEqual(queued.call.requestBody, { revision_id: revisionId, content_hash: revisionHash });
      assert.ok(queued.call.csrf, "Queue request must carry the authenticated CSRF token");
      assert.ok(queued.call.idempotencyKey, "Queue request must carry an idempotency key");
      const queuedJob = queued.call.responseBody?.data?.job;
      assert.match(queuedJob?.id || "", /^[0-9a-f]{32}$/);
      assert.equal(queuedJob?.stage, "generation_queued");
      assert.equal(queuedJob?.status, "queued");
      assert.equal(queuedJob?.has_package, false, "Spec Studio queueing must not execute generation");
      assert.match(queued.message, new RegExp(queuedJob.id));
      assert.match(queued.message, /generation has not been started here/i);

      const queuedRead = await page.evaluate(async (id) => {
        const response = await fetch("/api/v1/workspace/factory/jobs?limit=100");
        const body = await response.json();
        const job = body?.data?.items?.find((item) => item.id === id) || null;
        return { status: response.status, job };
      }, queuedJob.id);
      assert.equal(queuedRead.status, 200);
      assert.equal(queuedRead.job?.id, queuedJob.id);
      assert.equal(queuedRead.job?.stage, "generation_queued");
      assert.equal(queuedRead.job?.status, "queued");
      assert.equal(queuedRead.job?.has_package, false);
      await page.waitForNetworkIdle({ idleTime: 400, timeout: 10_000 }).catch(() => {});

      const routeLink = 'a[data-route="digital-products"]';
      await page.waitForSelector(routeLink, { visible: true, timeout: 10_000 });
      await page.click(routeLink);
      await page.waitForFunction(() => window.location.hash.includes("/digital-products"), { timeout: 10_000 });
      await page.reload({ waitUntil: "domcontentloaded", timeout: 30_000 });
      await page.waitForFunction(() => typeof apiState !== "undefined" && apiState.account && apiState.csrf,
        { timeout: 25_000 });
      const runSelector = `[data-job-act="run"][data-job-id="${queuedJob.id}"]`;
      await page.waitForSelector(runSelector, { visible: true, timeout: 30_000 });
      const initialDashboardJob = await page.$eval(runSelector, (button) => ({
        label: button.textContent.trim(),
        disabled: button.disabled,
        stage: button.dataset.jobStage || "",
        status: button.dataset.jobStatus || "",
      }));
      assert.equal(initialDashboardJob.label, "Start build");
      assert.equal(initialDashboardJob.disabled, false);
      assert.equal(initialDashboardJob.stage, "generation_queued");
      assert.equal(initialDashboardJob.status, "queued");

      await page.click(runSelector);
      assert.equal(dialogMessages.length, 1, "Starting the queued job must require explicit owner confirmation");
      assert.ok(dialogMessages[0].includes(queuedJob.id), "Build confirmation must identify the exact queued job");
      assert.match(dialogMessages[0], /server-side QA/i);
      assert.match(dialogMessages[0], /does not approve(?: the product)? for sale/i);
      const runCallsAfterCancel = await page.evaluate(() => (window.__factoryJourneyApiCalls || [])
        .filter((item) => item.method === "POST" && item.path.endsWith("/run")));
      assert.equal(runCallsAfterCancel.length, 0, "Cancelling must not execute the queued job");
      const queuedAfterCancel = await page.evaluate(async (id) => {
        const response = await fetch("/api/v1/workspace/factory/jobs?limit=100");
        const body = await response.json();
        const job = body?.data?.items?.find((item) => item.id === id);
        return { http_status: response.status, stage: job?.stage || "", status: job?.status || "", has_package: job?.has_package };
      }, queuedJob.id);
      assert.deepEqual(queuedAfterCancel, {
        http_status: 200,
        stage: "generation_queued",
        status: "queued",
        has_package: false,
      }, "Cancelling the dashboard confirmation must leave the same job queued and package-free");

      acceptNextConfirmation = true;
      const runPath = "/api/v1/workspace/factory/jobs/" + encodeURIComponent(queuedJob.id) + "/run";
      const runResponsePromise = page.waitForResponse((response) => {
        let url;
        try { url = new URL(response.url()); } catch (_) { return false; }
        return url.origin === origin && url.pathname === runPath && response.request().method() === "POST";
      }, { timeout: 180_000 });
      await page.click(runSelector);
      const runResponse = await runResponsePromise;
      const runBody = await runResponse.json();
      assert.equal(runResponse.status(), 200, `Confirmed run endpoint failed: ${JSON.stringify(runBody)}`);
      const runJob = runBody?.data?.job;
      assert.equal(runJob?.id, queuedJob.id, "The dashboard must run the job just queued in Spec Studio");
      assert.ok(["quality_review", "failed"].includes(runJob?.stage), `Unexpected final build stage ${runJob?.stage}`);

      if (runJob.stage === "quality_review") {
        try {
          await page.waitForFunction((id, qaStatus) => {
            const button = document.querySelector(`[data-job-qa-open="${id}"]`);
            const jobs = document.getElementById("factoryJobsList")?.textContent || "";
            const truthfulLabel = qaStatus === "pending_browser"
              ? jobs.includes("PREVIEW BROWSER QA PENDING")
              : jobs.includes("ACCEPTANCE / OWNER REVIEW PENDING");
            return Boolean(button && truthfulLabel);
          }, { timeout: 30_000 }, queuedJob.id, runJob.qa_report?.status || "");
        } catch (error) {
          const detail = await page.$eval("#factoryJobsList", (node) => node.textContent.slice(0, 800)).catch(() => "unavailable");
          throw new Error(`Dashboard did not render the same job in QA review (stage=${runJob.stage}, server_passed=${runJob.qa_report?.server_passed}, has_package=${runJob.has_package}): ${detail}; ${String(error)}`);
        }
      } else {
        await page.waitForFunction(() => Array.from(document.querySelectorAll("#factoryJobsList .live-record strong"))
          .some((node) => node.textContent.includes(" · failed")), { timeout: 30_000 });
      }
      const runButtonAtRequest = await page.evaluate(() => window.__runButtonAtRequest || null);
      assert.deepEqual(runButtonAtRequest, { disabled: true, label: "Starting build…" },
        "The dashboard Start build control must disable before dispatch");
      const startButtonAfterRun = await page.$eval(runSelector, (button) => button.textContent.trim()).catch(() => null);
      assert.equal(startButtonAfterRun, null, "Start build must disappear after the same job leaves queued state");
      const runCalls = await page.evaluate((path) => (window.__factoryJourneyApiCalls || [])
        .filter((item) => item.method === "POST" && item.path === path), runPath);
      assert.equal(runCalls.length, 1, "The accepted owner confirmation must dispatch exactly one run request");
      assert.equal(runCalls[0].status, 200);
      assert.ok(runCalls[0].csrf, "Run request must carry the authenticated CSRF token");
      assert.ok(runCalls[0].idempotencyKey, "Run request must carry an idempotency key");
      assert.deepEqual(runCalls[0].requestBody, {}, "Dashboard must not substitute inputs after revision approval");
      assert.equal(dialogMessages.length, 2, "Each attempt to start a build must require owner confirmation");
      assert.ok(dialogMessages.every((message) => message.includes(queuedJob.id)));

      let previewStudioOpened = false;
      let previewIsDataOnly = false;
      let qaStudioJobId = "";
      let qaStudioRevisionId = "";
      let qaStudioRevisionHash = "";
      let qaSummary = "";
      let previewCall = null;
      if (runJob.stage === "quality_review" && runJob.qa_report?.server_passed === true) {
        await page.click(`[data-job-qa-open="${queuedJob.id}"]`);
        await page.waitForFunction((id, rev) => {
          const studio = document.getElementById("productQaStudio");
          const revision = document.getElementById("productQaStudioRevision")?.textContent || "";
          return studio && !studio.hidden && revision.includes(id) && revision.includes(rev);
        }, { timeout: 30_000 }, queuedJob.id, revisionId);
        await page.waitForFunction((id) => (window.__factoryJourneyApiCalls || []).some((item) =>
          item.method === "GET" && item.path === "/api/v1/workspace/factory/jobs/" + id + "/preview" && item.status === 200),
        { timeout: 20_000 }, queuedJob.id);
        const preview = await page.evaluate((id) => {
          const path = "/api/v1/workspace/factory/jobs/" + id + "/preview";
          const call = (window.__factoryJourneyApiCalls || []).find((item) => item.method === "GET" && item.path === path);
          return {
            call,
            revision: document.getElementById("productQaStudioRevision")?.textContent || "",
            summary: document.getElementById("productQaStudioSummary")?.textContent || "",
            note: document.querySelector("#productQaStudio .qa-preview-note")?.textContent || "",
          };
        }, queuedJob.id);
        previewCall = preview.call;
        assert.equal(previewCall.status, 200);
        assert.equal(previewCall.responseBody?.data?.preview?.job_id, queuedJob.id);
        assert.equal(previewCall.responseBody?.data?.preview?.specification_revision_id, revisionId);
        assert.equal(previewCall.responseBody?.data?.preview?.specification_revision_hash, revisionHash);
        assert.match(preview.revision, new RegExp(queuedJob.id));
        assert.match(preview.revision, new RegExp(revisionId));
        assert.match(preview.revision, new RegExp(revisionHash.slice(0, 16)));
        assert.match(preview.summary, /Server QA:\s*passed/i);
        assert.ok(preview.summary.includes("Preview browser: " + (runJob.qa_report?.browser_gate?.status || "not_run")),
          "QA Studio must show the exact browser-gate state returned by the server");
        assert.ok(preview.summary.includes("Overall: " + (runJob.qa_report?.status || "pending")),
          "QA Studio must show the exact overall QA state returned by the server");
        assert.match(preview.note, /data-only/i);
        previewStudioOpened = true;
        previewIsDataOnly = true;
        qaStudioJobId = previewCall.responseBody.data.preview.job_id;
        qaStudioRevisionId = previewCall.responseBody.data.preview.specification_revision_id;
        qaStudioRevisionHash = previewCall.responseBody.data.preview.specification_revision_hash;
        qaSummary = preview.summary;
      }

      factoryJourneyResult = {
        product_id: linkedProductId,
        specification_id: specificationId,
        revision_id: revisionId,
        revision_hash: revisionHash,
        create_status: before.createStatus,
        acknowledgment_status: after.acknowledgmentStatus,
        acknowledgment_persisted_after_reload: /acknowledged/i.test(persisted.acknowledgment),
        approval_status: approval.call.status,
        approved_revision_id: approvedSpec.revision_id,
        approved_revision_hash: approvedSpec.content_hash,
        approved: approvedSpec.approved,
        queue_status: queued.call.status,
        job_id: queuedJob.id,
        queued_stage: queuedJob.stage,
        queued_status: queuedJob.status,
        queued_has_package: queuedJob.has_package,
        queued_after_cancel: queuedAfterCancel,
        cancelled_run_requests: runCallsAfterCancel.length,
        accepted_run_requests: runCalls.length,
        run_status: runResponse.status(),
        stage: runJob.stage,
        status: runJob.status,
        server_qa_passed: runJob.qa_report?.server_passed === true,
        qa_status: runJob.qa_report?.status || "",
        browser_gate_status: runJob.qa_report?.browser_gate?.status || "",
        package_sha256: runJob.qa_report?.package_sha256 || "",
        preview_studio_opened: previewStudioOpened,
        preview_is_data_only: previewIsDataOnly,
        qa_studio_job_id: qaStudioJobId,
        qa_studio_revision_id: qaStudioRevisionId,
        qa_studio_revision_hash: qaStudioRevisionHash,
        qa_studio_summary: qaSummary,
        preview_call_status: previewCall?.status || 0,
        external_requests: externalRequests,
        failed_requests: failedRequests,
        expected_optional_policy_fallbacks: expectedOptionalFallbacks,
        expected_optional_policy_console_errors: expectedOptionalPolicyConsoleErrors,
        page_errors: pageErrors,
      };
    }

    await page.waitForNetworkIdle({ idleTime: 400, timeout: 10_000 }).catch(() => {});
    assert.deepEqual(externalRequests, [], "Spec Studio attempted an external HTTP(S) request");
    assert.deepEqual(failedRequests, [], "Spec Studio made an unexpected failed local request");
    assert.equal(expectedOptionalPolicyConsoleErrors.length, expectedOptionalFallbacks.length,
      "A 404 console message did not correspond one-for-one with the known optional pilot-policy fallback");
    assert.equal(expectedFitUnavailableConsoleErrors.length, 0, "The normal fit journey received an unexpected 409 response");
    assert.deepEqual(pageErrors, [], "Spec Studio raised a browser console/page error outside the known optional fallback");
    if (factoryJourneyResult) {
      console.log("PRODUCT_SPEC_FACTORY_JOURNEY_RESULT=" + JSON.stringify({
        ...factoryJourneyResult,
        fit_blocking: before.fit.blocking,
        blocking_count: blockers.length,
        draft_provider: before.spec.generation.provider,
        draft_verification: before.spec.generation.verification,
        owner_review_criterion: ownerReviewCriterion,
      }));
    } else {
      console.log("PRODUCT_SPEC_FIT_BROWSER_RESULT=" + JSON.stringify({
        create_status: before.createStatus,
        acknowledgment_status: after.acknowledgmentStatus,
        specification_id: before.spec.id,
        revision_id: before.spec.revision_id,
        revision_hash: before.spec.content_hash,
        template_id: before.fit.template_id,
        fit_blocking: before.fit.blocking,
        blocking_count: blockers.length,
        draft_verification: before.spec.generation.verification,
        acknowledgment_persisted_after_reload: /acknowledged/i.test(persisted.acknowledgment),
        external_requests: externalRequests,
        failed_requests: failedRequests,
        expected_optional_policy_fallbacks: expectedOptionalFallbacks,
        expected_optional_policy_console_errors: expectedOptionalPolicyConsoleErrors,
        expected_fit_unavailable_console_errors: expectedFitUnavailableConsoleErrors,
        page_errors: pageErrors,
      }));
    }
  } finally {
    if (browser) await browser.close();
  }
}

main().catch((error) => {
  console.error(error?.stack || error);
  process.exitCode = 1;
});
