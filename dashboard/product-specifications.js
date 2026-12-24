/* Owner-scoped product specification workflow. Loaded after app.js. */
(function () {
  "use strict";

  let current = null;
  let savedItems = [];
  let fitRequestSequence = 0;
  let fitState = { revision_id: "", content_hash: "", evaluation: null, acknowledgment: null, blockers: [], loading: false, error: "" };
  const queuedJobs = new Map();
  let providerReadiness = null;
  let providerGenerationId = "";
  const $ = (id) => document.getElementById(id);
  const endpoint = "/api/v1/workspace/product-specifications";

  function headers() {
    return {
      "Content-Type": "application/json",
      "X-CSRF-Token": apiState.csrf,
      "Idempotency-Key": liveIdempotencyKey(),
    };
  }

  function stable(value) {
    if (Array.isArray(value)) return value.map(stable);
    if (value && typeof value === "object") {
      const result = {};
      Object.keys(value).sort().forEach((key) => { result[key] = stable(value[key]); });
      return result;
    }
    return value;
  }

  function stableJson(value) { return JSON.stringify(stable(value)); }

  function lines(value) {
    return String(value == null ? "" : value).split(/\r?\n/).map((item) => item.trim()).filter(Boolean);
  }

  function setValue(id, value) {
    const el = $(id);
    if (el) el.value = value == null ? "" : String(value);
  }

  function setText(id, value) {
    const el = $(id);
    if (el) el.textContent = value == null ? "" : String(value);
  }

  function prettyJson(value) { return JSON.stringify(value || [], null, 2); }

  function labelFor(field) {
    return String(field || "").replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
  }

  function friendlyDate(value) {
    if (!Number.isSafeInteger(value) || value < 1) return "time not recorded";
    try { return new Date(value * 1000).toLocaleString(); } catch (_) { return "time not recorded"; }
  }

  function fitBlockers(evaluation) {
    return evaluation.requirements
      .filter((item) => item.status === "partially_supported" || item.status === "unsupported")
      .map((item) => ({ requirement_id: item.requirement_id, status: item.status, missing: item.missing }));
  }

  function fitSetMatches(left, right) {
    if (!Array.isArray(left) || !Array.isArray(right)) return false;
    const normalize = (entries) => {
      const normalized = [];
      for (const item of entries) {
        if (!item || typeof item !== "object" || Array.isArray(item) ||
            Object.keys(item).sort().join(",") !== "missing,requirement_id,status" ||
            typeof item.requirement_id !== "string" || !item.requirement_id ||
            !["partially_supported", "unsupported"].includes(item.status) ||
            typeof item.missing !== "string" || !item.missing.trim()) return null;
        normalized.push({ requirement_id: item.requirement_id, status: item.status, missing: item.missing });
      }
      return normalized;
    };
    const normalizedLeft = normalize(left);
    const normalizedRight = normalize(right);
    return Boolean(normalizedLeft && normalizedRight && stableJson(normalizedLeft) === stableJson(normalizedRight));
  }

  function fitAcknowledgmentMatches(acknowledgment, spec, blockers) {
    if (!acknowledgment || typeof acknowledgment !== "object" || Array.isArray(acknowledgment)) return false;
    const details = acknowledgment.details;
    return acknowledgment.specification_id === spec.id &&
      acknowledgment.revision_id === spec.revision_id &&
      acknowledgment.content_hash === spec.content_hash &&
      details && typeof details === "object" && details.confirmed === true &&
      fitSetMatches(details.acknowledged, blockers);
  }

  function validateFitEvaluation(evaluation, spec) {
    if (!evaluation || typeof evaluation !== "object" || Array.isArray(evaluation) ||
        evaluation.specification_id !== spec.id || evaluation.revision_id !== spec.revision_id ||
        evaluation.revision_hash !== spec.content_hash || typeof evaluation.template_id !== "string" ||
        !evaluation.template_id || typeof evaluation.rationale !== "string" || !evaluation.rationale ||
        evaluation.evaluable !== true || !Array.isArray(evaluation.requirements) || evaluation.requirements.length === 0) {
      throw new Error("Fit evaluation is missing, unavailable, or does not match the current revision and hash.");
    }
    const ids = new Set();
    for (const item of evaluation.requirements) {
      if (!item || typeof item !== "object" || Array.isArray(item) ||
          typeof item.requirement_id !== "string" || !item.requirement_id || ids.has(item.requirement_id) ||
          typeof item.text !== "string" || !item.text ||
          !["supported", "partially_supported", "unsupported"].includes(item.status) ||
          typeof item.reason !== "string" || typeof item.missing !== "string" ||
          !Array.isArray(item.evidence) || item.evidence.some((entry) => typeof entry !== "string")) {
        throw new Error("Fit evaluation is malformed; no acknowledgment is available.");
      }
      ids.add(item.requirement_id);
      if (item.status === "supported" && item.missing !== "") {
        throw new Error("A supported fit requirement contains unexpected missing-functionality text.");
      }
      if ((item.status === "partially_supported" || item.status === "unsupported") && !item.missing.trim()) {
        throw new Error("A blocking fit requirement does not describe its missing functionality.");
      }
    }
    const blockers = fitBlockers(evaluation);
    if (typeof evaluation.blocking !== "boolean" || evaluation.blocking !== (blockers.length > 0)) {
      throw new Error("Fit evaluation blocking status is inconsistent; no acknowledgment is available.");
    }
    return blockers;
  }

  function renderGenerationProvenance(spec) {
    const root = $("specGenerationProvenance");
    if (!root) return;
    const generation = spec && spec.generation && typeof spec.generation === "object" ? spec.generation : {};
    const mode = typeof generation.mode === "string" && generation.mode ? generation.mode : "not_recorded";
    const provider = typeof generation.provider === "string" && generation.provider ? generation.provider : "not_recorded";
    const verification = typeof generation.verification === "string" && generation.verification
      ? generation.verification : "not_recorded_unverified";
    const localTemplate = provider === "local_template" || mode === "structured_template";
    const fallbackReason = typeof generation.fallback_reason === "string" ? generation.fallback_reason : "";
    const sourceNote = localTemplate
      ? "A local structured template produced this draft; no live AI provider was used for this draft." + (fallbackReason ? " Reason: " + fallbackReason : "")
      : "Provider metadata is displayed as recorded and is not independently verified by this interface.";
    const integrityNote = spec && spec.generation_integrity_verified === false
      ? "Legacy generation metadata is not authenticated by the original revision hash."
      : (spec && spec.generation_integrity_verified === true
        ? "Generation metadata is bound to this revision; binding does not verify the provider or its claims."
        : "Revision-integrity metadata is unavailable; treat generation provenance as unverified.");
    const integrityLabel = spec && spec.generation_integrity_verified === false
      ? "legacy limit"
      : (spec && spec.generation_integrity_verified === true ? "revision-bound" : "unknown");
    const rows = [
      '<div class="row"><div><b>Generation mode</b><small>' + escapeHtml(mode) + '</small></div><strong>recorded</strong></div>',
      '<div class="row"><div><b>Draft provider</b><small>' + escapeHtml(provider) + '</small><small>' + escapeHtml(sourceNote) + '</small></div><strong>metadata only</strong></div>',
      '<div class="row"><div><b>Verification metadata</b><small>' + escapeHtml(verification) + '</small><small>Verification is not a market-demand or generated-application quality claim.</small></div><strong>not independently verified</strong></div>',
      '<div class="row"><div><b>Revision integrity</b><small>' + escapeHtml(integrityNote) + '</small></div><strong>' + escapeHtml(integrityLabel) + '</strong></div>',
    ];
    const provenance = spec && spec.provenance && typeof spec.provenance === "object" && !Array.isArray(spec.provenance)
      ? spec.provenance : {};
    const fields = Object.keys(provenance).sort();
    rows.push('<div class="row"><div><b>Field assumptions &amp; provenance</b><small>' +
      (fields.length ? escapeHtml(String(fields.length)) + ' field(s) have provenance recorded; review each field below.' : 'No field provenance was recorded; treat draft content as unverified.') +
      '</small></div><strong>' + (fields.length ? 'review' : 'unverified') + '</strong></div>');
    fields.forEach((field) => {
      const entry = provenance[field] && typeof provenance[field] === "object" ? provenance[field] : {};
      const source = typeof entry.source === "string" && entry.source ? entry.source : "unknown_source";
      const note = typeof entry.note === "string" && entry.note ? entry.note : "No provenance note was recorded.";
      rows.push('<div class="row"><div><b>' + escapeHtml(labelFor(field)) + '</b><small>Source: ' + escapeHtml(source) + '</small><small>' + escapeHtml(note) + '</small></div><strong>' + escapeHtml(labelFor(source)) + '</strong></div>');
    });
    root.innerHTML = rows.join("");
  }

  function setFitControlsDisabled() {
    const confirmation = $("specFitAcknowledgeConfirm");
    const button = $("specFitAcknowledgeButton");
    if (confirmation) { confirmation.checked = false; confirmation.disabled = true; }
    if (button) button.disabled = true;
    const form = $("specFitAcknowledgmentForm");
    if (form) form.hidden = true;
  }

  function renderFitLoading() {
    setText("specFitStatus", "Loading deterministic fit for this exact revision and hash…");
    setText("specFitAckStatus", "Fit acknowledgment is unavailable until fit and stored acknowledgment are loaded.");
    const summary = $("specFitEvaluation");
    const requirements = $("specFitRequirements");
    if (summary) summary.innerHTML = '<div class="empty">Loading the current revision fit…</div>';
    if (requirements) requirements.innerHTML = '<div class="empty">Fit requirements have not been loaded.</div>';
    setFitControlsDisabled();
  }

  function renderFitFailure(message) {
    fitState = { revision_id: current ? current.revision_id : "", content_hash: current ? current.content_hash : "", evaluation: null, acknowledgment: null, blockers: [], loading: false, error: message };
    setText("specFitStatus", message || "Fit evaluation is unavailable. No acknowledgment can be recorded.");
    setText("specFitAckStatus", "Fit acknowledgment is unavailable until fit and stored acknowledgment are verified.");
    const summary = $("specFitEvaluation");
    const requirements = $("specFitRequirements");
    if (summary) summary.innerHTML = '<div class="empty">No fit summary is available. Reload the revision before acknowledging.</div>';
    if (requirements) requirements.innerHTML = '<div class="empty">No requirement classification is available.</div>';
    setFitControlsDisabled();
  }

  function updateFitAcknowledgeControls() {
    const confirmation = $("specFitAcknowledgeConfirm");
    const button = $("specFitAcknowledgeButton");
    const form = $("specFitAcknowledgmentForm");
    if (!confirmation || !button || !form) return;
    const matching = Boolean(current && fitState.evaluation && !fitState.error && !fitState.loading &&
      fitState.revision_id === current.revision_id && fitState.content_hash === current.content_hash);
    const unsaved = matching && hasUnsavedChanges();
    const hasBlockers = matching && fitState.blockers.length > 0;
    const acknowledged = matching && Boolean(fitState.acknowledgment);
    const eligible = matching && hasBlockers && !acknowledged && !unsaved;
    if (unsaved && confirmation.checked) confirmation.checked = false;
    form.hidden = !eligible;
    confirmation.disabled = !eligible;
    button.disabled = !eligible || !confirmation.checked;
    if (unsaved) {
      setText("specFitStatus", "Unsaved specification edits are present. Fit below is bound only to saved revision " + fitState.revision_id + " (" + fitState.blockers.length + " blocking requirement(s)); save as a new revision and review its fit before acknowledging.");
      setText("specFitAckStatus", acknowledged
        ? "The stored acknowledgment covers the saved revision only; it does not cover unsaved edits."
        : "Unsaved specification edits are present. Save them as a new revision and review its fit before acknowledging.");
    } else if (matching) {
      setText("specFitStatus", fitState.blockers.length
        ? "Blocking requirements detected: " + fitState.blockers.length + ". The listed missing functionality will not be delivered by this template."
        : "No blocking template gaps were identified for this revision. This is not a demand, legal, provider, or generated-application quality validation.");
      setText("specFitAckStatus", acknowledged
        ? "Acknowledged for exact revision " + current.revision_id + " on " + friendlyDate(fitState.acknowledgment.created_at) + ". The stored blocking set matches the evaluation above."
        : (fitState.blockers.length
          ? "No acknowledgment is recorded for this revision and hash."
          : "No fit acknowledgment is needed because this evaluation has no blocking requirements."));
    }
  }

  function renderFit() {
    const evaluation = fitState.evaluation;
    if (!current || !evaluation || fitState.error || fitState.revision_id !== current.revision_id || fitState.content_hash !== current.content_hash) {
      renderFitFailure("Fit evaluation does not match the current specification revision. No acknowledgment is available.");
      return;
    }
    const blockers = fitState.blockers;
    const summary = $("specFitEvaluation");
    const requirements = $("specFitRequirements");
    setText("specFitStatus", blockers.length
      ? "Blocking requirements detected: " + blockers.length + ". The listed missing functionality will not be delivered by this template."
      : "No blocking template gaps were identified for this revision. This is not a demand, legal, provider, or generated-application quality validation.");
    if (summary) {
      summary.innerHTML = '<div class="row"><div><b>Selected template: ' + escapeHtml(evaluation.template_id) + '</b><small>Evaluated revision ' + escapeHtml(evaluation.revision_id) + ' · SHA-256 ' + escapeHtml(evaluation.revision_hash) + '</small><small>' + escapeHtml(evaluation.rationale || "Deterministic template fit evaluation.") + '</small></div><strong>' + (blockers.length ? escapeHtml(String(blockers.length)) + ' blocking' : 'no blocking gaps') + '</strong></div>';
    }
    if (requirements) {
      const items = Array.isArray(evaluation.requirements) ? evaluation.requirements : [];
      requirements.innerHTML = items.length
        ? items.map((item) => {
            const isBlocking = item.status === "partially_supported" || item.status === "unsupported";
            const evidence = Array.isArray(item.evidence) ? item.evidence : [];
            const details = isBlocking
              ? '<small><b>Missing functionality:</b> ' + escapeHtml(item.missing) + '</small>'
              : '<small>' + escapeHtml(item.reason || "Supported by the selected template.") + '</small>' +
                (evidence.length ? '<small>Evidence: ' + escapeHtml(evidence.join(", ")) + '</small>' : '');
            return '<div class="row"><div><b>' + escapeHtml(item.text) + '</b><small>Requirement ' + escapeHtml(item.requirement_id) + ' · ' + escapeHtml(labelFor(item.status)) + '</small>' + details + '</div><strong>' + escapeHtml(labelFor(item.status)) + '</strong></div>';
          }).join("")
        : '<div class="empty">This revision has no classifiable fit requirements. No acknowledgment can be recorded.</div>';
    }
    if (fitState.acknowledgment) {
      setText("specFitAckStatus", "Acknowledged for exact revision " + current.revision_id + " on " + friendlyDate(fitState.acknowledgment.created_at) + ". The stored blocking set matches the evaluation above.");
    } else if (!blockers.length) {
      setText("specFitAckStatus", "No fit acknowledgment is needed because this evaluation has no blocking requirements.");
    } else {
      setText("specFitAckStatus", "No acknowledgment is recorded for this revision and hash.");
    }
    updateFitAcknowledgeControls();
  }

  async function refreshFit() {
    const spec = current;
    if (!spec || !apiState.account) return;
    const requestId = ++fitRequestSequence;
    fitState = { revision_id: spec.revision_id, content_hash: spec.content_hash, evaluation: null, acknowledgment: null, blockers: [], loading: true, error: "" };
    renderFitLoading();
    const revisionQuery = "?revision_id=" + encodeURIComponent(spec.revision_id);
    const root = endpoint + "/" + encodeURIComponent(spec.id);
    try {
      const [fitResult, acknowledgmentResult] = await Promise.all([
        apiJson(root + "/fit" + revisionQuery),
        apiJson(root + "/fit/acknowledgment" + revisionQuery),
      ]);
      if (requestId !== fitRequestSequence || !current || current.id !== spec.id ||
          current.revision_id !== spec.revision_id || current.content_hash !== spec.content_hash) return;
      const evaluation = fitResult && fitResult.fit;
      const blockers = validateFitEvaluation(evaluation, spec);
      if (!acknowledgmentResult || !Object.prototype.hasOwnProperty.call(acknowledgmentResult, "fit_acknowledgment")) {
        throw new Error("Stored fit acknowledgment state is unavailable; acknowledgment is disabled.");
      }
      const acknowledgment = acknowledgmentResult.fit_acknowledgment;
      if (acknowledgment !== null && !fitAcknowledgmentMatches(acknowledgment, spec, blockers)) {
        throw new Error("Stored acknowledgment does not match this exact revision and blocking set. Reload before continuing.");
      }
      fitState = { revision_id: spec.revision_id, content_hash: spec.content_hash, evaluation, acknowledgment, blockers, loading: false, error: "" };
      renderFit();
    } catch (err) {
      if (requestId !== fitRequestSequence || !current || current.id !== spec.id ||
          current.revision_id !== spec.revision_id || current.content_hash !== spec.content_hash) return;
      renderFitFailure("Fit evaluation unavailable: " + (err && err.message ? err.message : "unexpected error") + " No acknowledgment can be recorded.");
    }
  }

  async function acknowledgeFit() {
    const spec = current;
    const confirmation = $("specFitAcknowledgeConfirm");
    const button = $("specFitAcknowledgeButton");
    if (!spec || !confirmation || !confirmation.checked || !button ||
        !fitState.evaluation || fitState.error || fitState.loading ||
        fitState.revision_id !== spec.revision_id || fitState.content_hash !== spec.content_hash ||
        !fitState.blockers.length || hasUnsavedChanges()) return;
    const blockers = fitState.blockers.map((item) => ({
      requirement_id: item.requirement_id,
      status: item.status,
      missing: item.missing,
    }));
    button.disabled = true;
    setText("specFitAckStatus", "Submitting acknowledgment for this exact revision and blocking set…");
    try {
      const result = await apiJson(endpoint + "/" + encodeURIComponent(spec.id) + "/fit/acknowledge", {
        method: "POST",
        headers: headers(),
        body: JSON.stringify({
          revision_id: spec.revision_id,
          content_hash: spec.content_hash,
          blocking_requirements: blockers,
          confirmed: true,
        }),
      });
      if (!current || current.id !== spec.id || current.revision_id !== spec.revision_id || current.content_hash !== spec.content_hash) return;
      if (!fitAcknowledgmentMatches(result && result.fit_acknowledgment, spec, blockers)) {
        throw new Error("The server did not return a matching persisted acknowledgment.");
      }
      fitState.acknowledgment = result.fit_acknowledgment;
      confirmation.checked = false;
      renderFit();
      showToast("Fit gaps acknowledged for this exact revision. The unsupported functionality remains absent.", "success");
    } catch (err) {
      if (current && current.id === spec.id && current.revision_id === spec.revision_id && current.content_hash === spec.content_hash) {
        setText("specFitAckStatus", "Acknowledgment was not confirmed: " + (err && err.message ? err.message : "request failed") + ". Reload fit before retrying.");
        if (err && err.code === "fit_revision_stale") await openSpecification(spec.id);
        else await refreshFit();
      }
      showToast(err.message || "Fit acknowledgment failed.", "error");
    } finally {
      if (current && current.id === spec.id && current.revision_id === spec.revision_id && current.content_hash === spec.content_hash) updateFitAcknowledgeControls();
    }
  }

  function switchTab(name, focus) {
    document.querySelectorAll("[data-spec-tab]").forEach((tab) => {
      const selected = tab.dataset.specTab === name;
      tab.setAttribute("aria-selected", String(selected));
      tab.tabIndex = selected ? 0 : -1;
      if (selected && focus) tab.focus();
    });
    document.querySelectorAll("[data-spec-pane]").forEach((pane) => {
      pane.hidden = pane.dataset.specPane !== name;
    });
    if (name === "fit" && current && (fitState.error || fitState.revision_id !== current.revision_id || fitState.content_hash !== current.content_hash)) {
      refreshFit();
    }
  }

  function featureCard(feature, index) {
    const f = feature || {};
    const requirements = Array.isArray(f.requirements) ? f.requirements.join("\n") : "";
    return '<article class="spec-feature-card" data-spec-feature>' +
      '<label class="spec-feature-include"><input type="checkbox" data-feature-included ' + (f.included === false ? "" : "checked") + '> Include in proposed release</label>' +
      '<div class="form-actions"><button type="button" class="button ghost" data-feature-remove aria-label="Remove feature ' + (index + 1) + '">Remove feature</button></div>' +
      '<label class="live-field">Feature name<input data-feature-name maxlength="160" value="' + escapeHtml(f.name || "") + '"></label>' +
      '<label class="live-field">Priority<select data-feature-priority><option value="must"' + (f.priority === "must" ? " selected" : "") + '>Must</option><option value="should"' + ((f.priority || "should") === "should" ? " selected" : "") + '>Should</option><option value="could"' + (f.priority === "could" ? " selected" : "") + '>Could</option></select></label>' +
      '<label class="live-field spec-span-2">Description<textarea data-feature-description rows="2" maxlength="800">' + escapeHtml(f.description || "") + '</textarea></label>' +
      '<label class="live-field spec-feature-requirements">Testable requirements (one per line)<textarea data-feature-requirements rows="3" maxlength="4000">' + escapeHtml(requirements) + '</textarea></label>' +
      '</article>';
  }

  function renderFeatures(features) {
    const root = $("specFeatureList");
    if (!root) return;
    const items = Array.isArray(features) ? features : [];
    root.innerHTML = items.length
      ? items.map(featureCard).join("")
      : '<div class="empty">No feature proposals. Add at least one feature to continue.</div>';
  }

  function renderResearch(content) {
    const market = content.market_research || {};
    const factRoot = $("specVerifiedFacts");
    const assumptionRoot = $("specAssumptions");
    const competitorRoot = $("specCompetitors");
    const provenanceRoot = $("specProvenance");
    const facts = Array.isArray(market.verified_facts) ? market.verified_facts : [];
    const assumptions = Array.isArray(market.assumptions) ? market.assumptions : [];
    const competitors = Array.isArray(market.competitor_analysis) ? market.competitor_analysis : [];
    if (factRoot) {
      factRoot.innerHTML = facts.length
        ? facts.map((fact) => '<div class="row"><div><b>' + escapeHtml(fact.claim || "Observed source metadata") + '</b><small><a href="' + escapeHtml(fact.source_url || "") + '" target="_blank" rel="noopener noreferrer">' + escapeHtml(fact.source_url || "Source") + '</a> · checked ' + escapeHtml(friendlyDate(fact.checked_at)) + '</small><small>' + escapeHtml(fact.verification_method || "") + ' · limits: ' + escapeHtml(fact.limitations || "") + '</small></div><strong>source checked</strong></div>').join("")
        : '<div class="empty">No source-checked observations are attached. Do not treat market demand or competitor claims as verified.</div>';
    }
    if (assumptionRoot) {
      assumptionRoot.innerHTML = assumptions.length
        ? assumptions.map((item) => '<div class="row"><div><b>Assumption</b><small>' + escapeHtml(item) + '</small></div><strong>unverified</strong></div>').join("")
        : '<div class="empty">No research assumptions recorded.</div>';
    }
    if (competitorRoot) {
      competitorRoot.innerHTML = competitors.length
        ? competitors.map((item) => '<div class="row"><div><b>' + escapeHtml(item.name || "Public signal") + '</b><small>' + escapeHtml(item.signal || "") + '</small><small><a href="' + escapeHtml(item.url || "") + '" target="_blank" rel="noopener noreferrer">' + escapeHtml(item.url || "Source") + '</a> · ' + escapeHtml(item.limitations || "") + '</small></div><strong>signal only</strong></div>').join("")
        : '<div class="empty">No reliable competitor signals were found or attached. No competitor metrics are inferred.</div>';
    }
    if (provenanceRoot) {
      const provenance = current && current.provenance ? current.provenance : {};
      const fields = Object.keys(provenance);
      provenanceRoot.innerHTML = fields.length
        ? fields.map((field) => {
            const item = provenance[field] || {};
            const source = item.source || "ai_assumption";
            return '<details class="spec-provenance"><summary><strong>' + escapeHtml(labelFor(field)) + '</strong><span class="pill provenance-' + escapeHtml(source) + '">' + escapeHtml(labelFor(source)) + '</span></summary><p>' + escapeHtml(item.note || "") + '</p>' + (item.evidence_url ? '<p><a href="' + escapeHtml(item.evidence_url) + '" target="_blank" rel="noopener noreferrer">Evidence source</a>' + (item.verified_at ? ' · checked ' + escapeHtml(friendlyDate(item.verified_at)) : "") + '</p>' : "") + '</details>';
          }).join("")
        : '<div class="empty">Field provenance will appear when a specification is loaded.</div>';
    }
  }

  function hasUnsavedChanges() {
    if (!current) return false;
    try {
      const edited = formPayload();
      return Object.keys(edited).some((field) => stableJson(edited[field]) !== stableJson(current.content[field]));
    } catch (_) {
      return true;
    }
  }

  function renderFactoryQueue(spec) {
    const confirmation = $("specFactoryQueueConfirm");
    const button = $("specFactoryQueueButton");
    const message = $("specFactoryQueueMessage");
    if (!confirmation || !button) return;
    const hasUnsaved = hasUnsavedChanges();
    const canQueue = Boolean(spec && spec.approved && spec.product_id && !hasUnsaved);
    const queued = spec && queuedJobs.get(spec.revision_id);
    confirmation.disabled = !canQueue || Boolean(queued);
    if (!canQueue) confirmation.checked = false;
    button.disabled = !canQueue || !confirmation.checked || Boolean(queued);
    if (!message) return;
    if (queued) {
      message.textContent = "Queued job " + queued.id + " · " + (queued.stage || "generation_queued") + ". Generation has not been started here.";
    } else if (!spec || !spec.approved) {
      message.textContent = "Approve the current exact revision before queueing.";
    } else if (!spec.product_id) {
      message.textContent = "This specification is not linked to a product. Create a linked draft to enable factory queueing.";
    } else if (hasUnsaved) {
      message.textContent = "Save edits as a new revision and approve its hash before queueing.";
    } else if (!confirmation.checked) {
      message.textContent = "Confirm the linked product and exact revision to enable queueing.";
    } else {
      message.textContent = "Ready to queue the approved revision for " + (spec.product_name || "this product") + ".";
    }
  }

  function resetProviderConsent() {
    providerReadiness = null;
    providerGenerationId = "";
    const disclosure = $("specProviderDisclosure");
    if (disclosure) { disclosure.hidden = true; disclosure.textContent = ""; }
    const consentLabel = $("specProviderConsentLabel");
    const consent = $("specProviderConsentConfirm");
    if (consentLabel) consentLabel.hidden = true;
    if (consent) consent.checked = false;
    const generate = $("specProviderGenerateButton");
    if (generate) generate.disabled = true;
    const revoke = $("specProviderRevokeButton");
    if (revoke) revoke.hidden = true;
    setText("specProviderGenerationMessage", "No provider request has been made. Review the disclosure to continue.");
  }

  function updateProviderConsentControls() {
    const consent = $("specProviderConsentConfirm");
    const generate = $("specProviderGenerateButton");
    if (!generate) return;
    const needsConsent = Boolean(providerReadiness && providerReadiness.requires_explicit_consent);
    generate.disabled = !providerReadiness || Boolean(providerGenerationId) ||
      (needsConsent && !(consent && consent.checked));
  }

  // Consent outlives the page. Without this, a reload would leave the owner no
  // way to revoke a run that is still waiting or running.
  async function restoreActiveGeneration() {
    const spec = current;
    if (!spec || !apiState.account) return;
    try {
      const result = await apiJson(specUrl("generations"));
      if (current !== spec || providerGenerationId) return;
      const active = (result.generations || []).find((item) =>
        ["queued", "generating"].includes(item.status) && ["ollama", "openai"].includes(item.provider));
      if (!active) return;
      providerGenerationId = active.generation_id;
      const revoke = $("specProviderRevokeButton");
      if (revoke) revoke.hidden = false;
      updateProviderConsentControls();
      setText("specProviderGenerationMessage",
        "Generation " + active.generation_id + " is " + active.status + ". You can revoke its provider consent.");
    } catch (err) {
      if (current === spec) {
        setText("specProviderGenerationMessage", "Earlier generations could not be checked: " + err.message);
      }
    }
  }

  async function loadProviderDisclosure() {
    if (!current || !apiState.account) throw new Error("Sign in and open a specification first.");
    const readiness = await apiJson(specUrl("generation"));
    if (!readiness || readiness.revision_id !== current.revision_id || readiness.revision_hash !== current.content_hash) {
      throw new Error("The disclosure does not match this exact specification revision. Reload and review again.");
    }
    providerReadiness = readiness;
    providerGenerationId = "";
    const disclosure = $("specProviderDisclosure");
    const label = $("specProviderConsentLabel");
    const consent = $("specProviderConsentConfirm");
    const revoke = $("specProviderRevokeButton");
    if (disclosure) {
      disclosure.hidden = false;
      disclosure.textContent = readiness.disclosure
        ? readiness.disclosure.text
        : "Configured provider: " + readiness.provider + " · mode: " + readiness.mode +
          ". This is a simulated fixture mode; no external-provider disclosure is required.";
    }
    if (label) label.hidden = !readiness.requires_explicit_consent;
    if (consent) consent.checked = false;
    if (revoke) revoke.hidden = true;
    updateProviderConsentControls();
    setText("specProviderGenerationMessage",
      readiness.provider + " · " + (readiness.model || "model unavailable") + " · " + readiness.mode +
      " · up to " + readiness.provider_call_ceiling + " calls · no network probe performed.");
  }

  async function queueProviderGeneration() {
    if (!current || !providerReadiness || providerReadiness.revision_id !== current.revision_id ||
        providerReadiness.revision_hash !== current.content_hash) {
      throw new Error("Review the current revision's disclosure again before queueing.");
    }
    const consentControl = $("specProviderConsentConfirm");
    if (providerReadiness.requires_explicit_consent && !(consentControl && consentControl.checked)) {
      throw new Error("Read and explicitly confirm the provider disclosure before queueing.");
    }
    const payload = {
      mode: "ai",
      expected_revision_id: providerReadiness.revision_id,
      expected_hash: providerReadiness.revision_hash,
    };
    if (providerReadiness.requires_explicit_consent) {
      const disclosure = providerReadiness.disclosure;
      payload.provider_consent = {
        confirmed: true,
        provider: providerReadiness.provider,
        model: providerReadiness.model,
        mode: providerReadiness.mode,
        revision_id: providerReadiness.revision_id,
        revision_hash: providerReadiness.revision_hash,
        provider_config_sha256: disclosure.provider_config_sha256,
        disclosure_version: disclosure.version,
        disclosure_sha256: disclosure.sha256,
      };
    }
    const result = await apiJson(specUrl("generation"), {
      method: "POST", headers: headers(), body: JSON.stringify(payload),
    });
    providerGenerationId = String(result.generation_id || "");
    if (!providerGenerationId) throw new Error("The server did not return a durable generation ID.");
    const revoke = $("specProviderRevokeButton");
    if (revoke) revoke.hidden = !providerReadiness.requires_explicit_consent;
    const persisted = await apiJson("/api/v1/workspace/generation/" + encodeURIComponent(providerGenerationId));
    if (!persisted || persisted.generation_id !== providerGenerationId || persisted.status !== result.status) {
      throw new Error("The accepted generation could not be read back with its persisted status.");
    }
    setText("specProviderGenerationMessage",
      "Generation " + providerGenerationId + " is persisted as " + persisted.status +
      ". This is queue acceptance only; provider output/build/QA are not yet verified.");
    return persisted;
  }

  async function revokeProviderConsent() {
    if (!providerGenerationId) throw new Error("No accepted provider generation is selected.");
    const result = await apiJson("/api/v1/workspace/generation/" + encodeURIComponent(providerGenerationId) + "/consent/revoke", {
      method: "POST", headers: headers(), body: "{}",
    });
    setText("specProviderGenerationMessage",
      result.changed ? "Provider consent revoked. Existing artifacts are retained; future provider calls are blocked." :
        "Provider consent was already revoked. Existing artifacts are retained.");
    const revoke = $("specProviderRevokeButton");
    if (revoke) revoke.hidden = true;
  }

  function renderValidation(spec) {
    const validation = spec.validation || {};
    const errorRoot = $("specValidationErrors");
    const warningRoot = $("specValidationWarnings");
    if (errorRoot) {
      errorRoot.innerHTML = Array.isArray(validation.errors) && validation.errors.length
        ? validation.errors.map((item) => '<div>' + escapeHtml(item) + '</div>').join("")
        : '<div class="spec-validation-ok">Sufficiency checks passed. Review the warnings and evidence before approval.</div>';
    }
    if (warningRoot) {
      warningRoot.innerHTML = Array.isArray(validation.warnings) && validation.warnings.length
        ? validation.warnings.map((item) => '<div>' + escapeHtml(item) + '</div>').join("")
        : '<div>No research limitations are currently reported.</div>';
    }
    const hasUnsaved = hasUnsavedChanges();
    const unsavedNotice = $("specUnsavedNotice");
    if (unsavedNotice) {
      unsavedNotice.hidden = !hasUnsaved;
      unsavedNotice.textContent = hasUnsaved
        ? "You have unsaved edits. Save them as a new revision, review its hash, then approve that exact revision."
        : "";
    }
    const generationNotice = $("specGenerationIntegrityNotice");
    const legacyGeneration = Boolean(spec && spec.generation_integrity_verified === false);
    if (generationNotice) {
      generationNotice.hidden = !legacyGeneration;
      generationNotice.textContent = legacyGeneration
        ? "Legacy v34 snapshot: its generation metadata was not covered by the original revision hash and cannot be authenticated retroactively. Review it carefully; saving a new revision binds the displayed metadata into the hash."
        : "";
    }
    const approve = $("specApproveButton");
    if (approve) {
      approve.disabled = !validation.can_approve || spec.approved || hasUnsaved || !($("specApproveConfirm") && $("specApproveConfirm").checked);
      approve.textContent = spec.approved ? "Revision approved" : "Approve this revision";
    }
    updateFitAcknowledgeControls();
  }

  function renderUnlockFields(spec) {
    const root = $("specUnlockFields");
    if (!root) return;
    const fields = Array.isArray(spec.protected_fields) ? spec.protected_fields : (spec.locked_fields || []);
    root.innerHTML = fields.length
      ? fields.map((field) => '<label><input type="checkbox" data-spec-unlock="' + escapeHtml(field) + '"> Unlock ' + escapeHtml(labelFor(field)) + ' before the next regeneration</label>').join("")
      : '<div class="empty">No fields are currently protected. Changes you save will be protected by default.</div>';
  }

  function renderSpec(spec) {
    if (!spec || !spec.content) return;
    current = spec;
    resetProviderConsent();
    void restoreActiveGeneration();
    fitRequestSequence += 1;
    fitState = { revision_id: spec.revision_id, content_hash: spec.content_hash, evaluation: null, acknowledgment: null, blockers: [], loading: false, error: "" };
    renderGenerationProvenance(spec);
    const content = spec.content;
    $("specCreatePanel").hidden = true;
    $("specActiveWorkspace").hidden = false;
    setText("specCurrentTitle", content.product_name || "Specification review");
    setText("specCurrentMeta", [spec.product_type, "revision " + spec.revision_number, spec.approval_status || "pending approval", spec.product_id ? "linked product" : "not linked to a product"].join(" · "));
    setText("specRevisionHash", "Revision " + spec.revision_id + " · SHA-256 " + spec.content_hash + " · draft schema v" + spec.schema_version);

    setValue("specName", content.product_name);
    setValue("specDescription", content.description);
    setValue("specCustomers", (content.target_customers || []).join("\n"));
    setValue("specProblem", content.customer_problem);
    setValue("specCategory", content.product_category);
    renderFeatures(content.features);
    setValue("specRolesJson", prettyJson(content.user_roles));
    setValue("specJourneysJson", prettyJson(content.user_journeys));
    setValue("specNavigationJson", prettyJson(content.page_navigation));

    const ui = content.ui_design || {};
    setValue("specUiStyle", ui.style);
    setValue("specUiLayout", ui.layout);
    setValue("specUiComponents", (ui.components || []).join("\n"));
    setValue("specUiInteraction", ui.interaction_guidelines);
    setValue("specUiResponsive", ui.responsive_behavior);

    const brand = content.brand_identity || {};
    setValue("specDesignTemplate", content.design_template || "editorial");
    setValue("specBrandName", brand.brand_name || "Creator Studio");
    setValue("specCreatorName", brand.creator_name || "Creator not supplied");
    setValue("specBrandTagline", brand.tagline || "A practical, editable product draft");
    setValue("specBrandPrimary", brand.primary_color || "#1F2937");
    setValue("specBrandAccent", brand.accent_color || "#B45309");
    setValue("specBrandLicense", brand.license_note || "");

    const tech = content.technology_recommendations || {};
    setValue("specFrontend", tech.frontend);
    setValue("specBackend", tech.backend);
    setValue("specDatabase", tech.database);
    setValue("specHosting", tech.hosting);
    setValue("specTechRationale", tech.rationale);
    setValue("specDbRequirements", (content.database_requirements || []).join("\n"));
    setValue("specApiRequirements", (content.api_requirements || []).join("\n"));

    setValue("specSecurity", (content.security_requirements || []).join("\n"));
    setValue("specAccessibility", (content.accessibility_requirements || []).join("\n"));
    setValue("specAcceptance", (content.acceptance_criteria || []).join("\n"));
    setValue("specInfrastructure", (content.infrastructure_requirements || []).join("\n"));
    setValue("specMonetization", (content.monetization_strategy || []).join("\n"));
    const complexity = content.estimated_build_complexity || {};
    setValue("specComplexityLevel", complexity.level || "medium");
    setValue("specPersonDays", complexity.estimated_person_days == null ? "" : complexity.estimated_person_days);
    setValue("specComplexityRationale", complexity.rationale);

    const market = content.market_research || {};
    setValue("specEvidenceUrls", (market.verified_facts || []).map((item) => item.source_url).join("\n"));
    setValue("specCompetitorQuery", "");
    renderResearch(content);
    renderUnlockFields(spec);
    if ($("specApproveConfirm")) $("specApproveConfirm").checked = false;
    if ($("specFactoryQueueConfirm")) $("specFactoryQueueConfirm").checked = false;
    renderValidation(spec);
    renderFactoryQueue(spec);
    setText("specSaveMessage", "");
    setText("specResearchMessage", "");
    if ($("specFitAcknowledgeConfirm")) $("specFitAcknowledgeConfirm").checked = false;
    switchTab("research", false);
    refreshFit();
    refreshHistory();
  }

  function jsonField(id, label) {
    try {
      const value = JSON.parse($(id).value || "[]");
      if (!Array.isArray(value)) throw new Error("must be a JSON array");
      return value;
    } catch (err) {
      throw new Error(label + " must be a valid JSON array: " + err.message);
    }
  }

  function formPayload() {
    const days = Number($("specPersonDays").value || 0);
    if (!Number.isInteger(days) || days < 0 || days > 365) throw new Error("Estimated person-days must be an integer from 0 to 365.");
    const features = Array.from(document.querySelectorAll("[data-spec-feature]")).map((card) => ({
      name: card.querySelector("[data-feature-name]").value.trim(),
      description: card.querySelector("[data-feature-description]").value.trim(),
      priority: card.querySelector("[data-feature-priority]").value,
      requirements: lines(card.querySelector("[data-feature-requirements]").value),
      included: card.querySelector("[data-feature-included]").checked,
    }));
    return {
      product_name: $("specName").value.trim(),
      description: $("specDescription").value.trim(),
      target_customers: lines($("specCustomers").value),
      customer_problem: $("specProblem").value.trim(),
      product_category: $("specCategory").value.trim(),
      design_template: $("specDesignTemplate").value,
      brand_identity: {
        brand_name: $("specBrandName").value.trim(),
        creator_name: $("specCreatorName").value.trim(),
        tagline: $("specBrandTagline").value.trim(),
        primary_color: $("specBrandPrimary").value.toUpperCase(),
        accent_color: $("specBrandAccent").value.toUpperCase(),
        license_note: $("specBrandLicense").value.trim(),
      },
      features,
      user_roles: jsonField("specRolesJson", "User roles"),
      user_journeys: jsonField("specJourneysJson", "User journeys"),
      page_navigation: jsonField("specNavigationJson", "Page navigation"),
      ui_design: {
        style: $("specUiStyle").value.trim(),
        layout: $("specUiLayout").value.trim(),
        components: lines($("specUiComponents").value),
        interaction_guidelines: $("specUiInteraction").value.trim(),
        responsive_behavior: $("specUiResponsive").value.trim(),
      },
      technology_recommendations: {
        frontend: $("specFrontend").value.trim(),
        backend: $("specBackend").value.trim(),
        database: $("specDatabase").value.trim(),
        hosting: $("specHosting").value.trim(),
        rationale: $("specTechRationale").value.trim(),
      },
      database_requirements: lines($("specDbRequirements").value),
      api_requirements: lines($("specApiRequirements").value),
      security_requirements: lines($("specSecurity").value),
      accessibility_requirements: lines($("specAccessibility").value),
      acceptance_criteria: lines($("specAcceptance").value),
      estimated_build_complexity: {
        level: $("specComplexityLevel").value,
        rationale: $("specComplexityRationale").value.trim(),
        estimated_person_days: days,
      },
      infrastructure_requirements: lines($("specInfrastructure").value),
      monetization_strategy: lines($("specMonetization").value),
    };
  }

  function renderSavedList(items) {
    const root = $("specSavedList");
    if (!root) return;
    savedItems = Array.isArray(items) ? items : [];
    root.innerHTML = savedItems.length
      ? savedItems.map((item) => '<article class="live-record"><div class="live-record-main"><strong>' + escapeHtml(item.product_name || "Untitled specification") + '</strong><small>' + escapeHtml(item.product_type || "product") + ' · revision ' + escapeHtml(String(item.revision_number || 0)) + ' · ' + escapeHtml(item.approval_status || "pending") + ' · updated ' + escapeHtml(friendlyDate(item.updated_at)) + '</small><small>Target: ' + escapeHtml((item.target_customers || []).join(", ") || "not set") + '</small></div><div class="live-record-actions"><button type="button" class="button" data-spec-open="' + escapeHtml(item.id) + '">Review specification</button></div></article>').join("")
      : '<div class="empty">No saved specifications yet. Describe an idea above to create the first planning draft.</div>';
  }

  async function refreshList() {
    if (!apiState.account) return;
    try {
      const result = await apiJson(endpoint + "?limit=50");
      renderSavedList(result.items || []);
      const overview = $("specOverviewStatus");
      if (overview) overview.innerHTML = '<div class="row"><div><b>' + (result.items || []).length + ' saved specification(s)</b><small>Private to your signed-in workspace. Product specs remain separate from generated products.</small></div><strong>versioned</strong></div>';
    } catch (err) {
      const root = $("specSavedList");
      if (root) root.innerHTML = '<div class="empty">Specifications unavailable: ' + escapeHtml(err.message) + '</div>';
    }
  }

  async function refreshHistory() {
    if (!current || !apiState.account) return;
    const root = $("specHistoryList");
    if (!root) return;
    try {
      const result = await apiJson(endpoint + "/" + encodeURIComponent(current.id) + "/revisions");
      const items = result.items || [];
      root.innerHTML = items.length
        ? items.map((item) => '<article class="live-record"><div class="live-record-main"><strong>Revision ' + escapeHtml(String(item.revision_number)) + ' · ' + escapeHtml(item.approval_status || "pending") + '</strong><small>' + escapeHtml(friendlyDate(item.created_at)) + ' · SHA-256 ' + escapeHtml(item.content_hash) + '</small><small>Generation: ' + escapeHtml((item.generation && item.generation.mode) || "draft") + ' · ' + (item.generation_integrity_verified === false ? 'legacy generation metadata not hash-bound' : 'generation metadata hash-bound') + ' · protected fields: ' + escapeHtml((item.locked_fields || []).length ? item.locked_fields.map(labelFor).join(", ") : "none recorded") + '</small></div><div class="live-record-actions"><button type="button" class="button ghost" data-spec-history-revision="' + escapeHtml(item.revision_id) + '">View immutable snapshot</button></div></article>').join("")
        : '<div class="empty">No revisions recorded.</div>';
    } catch (err) {
      root.innerHTML = '<div class="empty">Revision history unavailable: ' + escapeHtml(err.message) + '</div>';
    }
  }

  async function refresh() {
    if (!apiState.account) { clear(); return; }
    const root = $("specSavedList");
    if (root) root.innerHTML = '<div class="empty">Loading saved specifications…</div>';
    await refreshList();
  }

  async function openSpecification(id) {
    try {
      const result = await apiJson(endpoint + "/" + encodeURIComponent(id));
      renderSpec(result.specification);
      await refreshList();
      const workspace = $("specActiveWorkspace");
      if (workspace) workspace.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (err) { showToast(err.message, "error"); }
  }

  function clear() {
    resetProviderConsent();
    current = null;
    fitRequestSequence += 1;
    fitState = { revision_id: "", content_hash: "", evaluation: null, acknowledgment: null, blockers: [], loading: false, error: "" };
    setFitControlsDisabled();
    const generationRoot = $("specGenerationProvenance");
    if (generationRoot) generationRoot.innerHTML = '<div class="empty">Sign in to view draft provenance.</div>';
    setText("specFitStatus", "Sign in to view fit evaluation.");
    setText("specFitAckStatus", "Fit acknowledgment is unavailable.");
    const fitSummary = $("specFitEvaluation");
    const fitRequirements = $("specFitRequirements");
    if (fitSummary) fitSummary.innerHTML = '<div class="empty">Sign in to view fit evaluation.</div>';
    if (fitRequirements) fitRequirements.innerHTML = '<div class="empty">Sign in to view fit requirements.</div>';
    queuedJobs.clear();
    const create = $("specCreatePanel"), workspace = $("specActiveWorkspace");
    if (create) create.hidden = false;
    if (workspace) workspace.hidden = true;
    const saved = $("specSavedList");
    if (saved) saved.innerHTML = '<div class="empty">Sign in to view saved specifications.</div>';
    const overview = $("specOverviewStatus");
    if (overview) overview.innerHTML = '<div class="empty">Sign in to create or review private product specifications.</div>';
    const history = $("specHistoryList");
    if (history) history.innerHTML = '<div class="empty">Load a specification to view revision history.</div>';
    const historyDetail = $("specHistoryDetail");
    if (historyDetail) { historyDetail.hidden = true; historyDetail.textContent = ""; }
    const form = $("specCreateForm");
    if (form) form.reset();
    const editor = $("specEditorForm");
    if (editor) editor.reset();
    const researchForm = $("specResearchForm");
    if (researchForm) researchForm.reset();
  }

  function specUrl(action) { return endpoint + "/" + encodeURIComponent(current.id) + (action ? "/" + action : ""); }

  function bind() {
    const disclosureButton = $("specProviderDisclosureButton");
    if (disclosureButton) disclosureButton.addEventListener("click", async () => {
      disclosureButton.disabled = true;
      try { await loadProviderDisclosure(); }
      catch (err) {
        providerReadiness = null;
        updateProviderConsentControls();
        setText("specProviderGenerationMessage", err.message);
        showToast(err.message, "error");
      } finally { disclosureButton.disabled = false; }
    });
    const consentConfirm = $("specProviderConsentConfirm");
    if (consentConfirm) consentConfirm.addEventListener("change", updateProviderConsentControls);
    const generateButton = $("specProviderGenerateButton");
    if (generateButton) generateButton.addEventListener("click", async () => {
      generateButton.disabled = true;
      try {
        await queueProviderGeneration();
        showToast("Generation acceptance persisted. Output remains unverified until worker evidence is read back.", "success");
      } catch (err) {
        setText("specProviderGenerationMessage", err.message);
        showToast(err.message, "error");
      } finally { updateProviderConsentControls(); }
    });
    const revokeButton = $("specProviderRevokeButton");
    if (revokeButton) revokeButton.addEventListener("click", async () => {
      revokeButton.disabled = true;
      try { await revokeProviderConsent(); }
      catch (err) {
        setText("specProviderGenerationMessage", err.message);
        showToast(err.message, "error");
      } finally { revokeButton.disabled = false; }
    });

    const createForm = $("specCreateForm");
    if (createForm) createForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (!apiState.account) { showToast("Sign in first.", "error"); return; }
      const button = $("specCreateButton"), message = $("specCreateMessage");
      if (button) button.disabled = true;
      if (message) message.textContent = "Creating a draft…";
      try {
        const body = {
          idea: $("specIdeaInput").value.trim(),
          product_type: $("specTypeInput").value,
        };
        const productId = $("specProductInput").value;
        if (productId) body.product_id = productId;
        const result = await apiJson(endpoint, { method: "POST", headers: headers(), body: JSON.stringify(body) });
        renderSpec(result.specification);
        setValue("specRegenerateIdea", "");
        await refreshList();
        await refreshHistory();
        showToast("Specification draft created. Review research, assumptions and every section.", "success");
      } catch (err) {
        if (message) message.textContent = err.message;
        showToast(err.message, "error");
      } finally { if (button) button.disabled = false; }
    });

    const refreshButton = $("specRefreshButton");
    if (refreshButton) refreshButton.addEventListener("click", refresh);

    const saved = $("specSavedList");
    if (saved) saved.addEventListener("click", (event) => {
      const button = event.target.closest("[data-spec-open]");
      if (button) openSpecification(button.dataset.specOpen);
    });

    document.querySelectorAll("[data-spec-tab]").forEach((tab) => tab.addEventListener("click", () => switchTab(tab.dataset.specTab, false)));
    const fitConfirmation = $("specFitAcknowledgeConfirm");
    if (fitConfirmation) fitConfirmation.addEventListener("change", updateFitAcknowledgeControls);
    const fitAcknowledgeButton = $("specFitAcknowledgeButton");
    if (fitAcknowledgeButton) fitAcknowledgeButton.addEventListener("click", acknowledgeFit);
    const tablist = document.querySelector("[role=tablist][aria-label='Specification workflow']");
    if (tablist) tablist.addEventListener("keydown", (event) => {
      if (!["ArrowRight", "ArrowLeft", "Home", "End"].includes(event.key)) return;
      const tabs = Array.from(tablist.querySelectorAll("[role=tab]"));
      const active = tabs.findIndex((tab) => tab.getAttribute("aria-selected") === "true");
      let next = event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1 : (active + (event.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length;
      event.preventDefault();
      switchTab(tabs[next].dataset.specTab, true);
    });

    const editor = $("specEditorForm");
    if (editor) {
      const refreshApprovalControls = () => {
        if (!current) return;
        renderValidation(current);
        renderFactoryQueue(current);
      };
      editor.addEventListener("input", refreshApprovalControls);
      editor.addEventListener("change", refreshApprovalControls);
    }
    if (editor) editor.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (!current) return;
      const message = $("specSaveMessage"), button = $("specSaveButton");
      if (button) button.disabled = true;
      if (message) message.textContent = "Validating edited fields…";
      try {
        const desired = formPayload();
        const patch = {};
        Object.keys(desired).forEach((field) => {
          if (stableJson(desired[field]) !== stableJson(current.content[field])) patch[field] = desired[field];
        });
        const unlockFields = Array.from(document.querySelectorAll("[data-spec-unlock]:checked")).map((el) => el.dataset.specUnlock);
        if (!Object.keys(patch).length && !unlockFields.length) {
          if (message) message.textContent = "No changes to save.";
          return;
        }
        const result = await apiJson(specUrl(""), {
          method: "PATCH",
          headers: headers(),
          body: JSON.stringify({
            patch,
            expected_revision_id: current.revision_id,
            expected_hash: current.content_hash,
            unlock_fields: unlockFields,
          }),
        });
        renderSpec(result.specification);
        await refreshList();
        await refreshHistory();
        showToast("Changes saved as a new immutable revision.", "success");
      } catch (err) {
        if (message) message.textContent = err.message;
        showToast(err.message, "error");
      } finally { if (button) button.disabled = false; }
    });

    const featureRoot = $("specFeatureList");
    if (featureRoot) featureRoot.addEventListener("click", (event) => {
      const remove = event.target.closest("[data-feature-remove]");
      if (!remove) return;
      const card = remove.closest("[data-spec-feature]");
      if (card) card.remove();
    });
    const addFeature = $("specAddFeature");
    if (addFeature) addFeature.addEventListener("click", () => {
      const root = $("specFeatureList");
      if (!root) return;
      const existing = root.querySelectorAll("[data-spec-feature]").length;
      if (existing >= 40) { showToast("The specification supports at most 40 features.", "error"); return; }
      if (existing === 0) root.innerHTML = "";
      root.insertAdjacentHTML("beforeend", featureCard({ name: "New feature", description: "", priority: "should", requirements: [], included: true }, existing));
      root.querySelector("[data-spec-feature]:last-child [data-feature-name]")?.focus();
    });

    const researchForm = $("specResearchForm");
    if (researchForm) researchForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (!current) return;
      const button = researchForm.querySelector("button[type=submit]"), message = $("specResearchMessage");
      if (button) button.disabled = true;
      if (message) message.textContent = "Checking public research sources…";
      try {
        const evidenceUrls = lines($("specEvidenceUrls").value);
        if (evidenceUrls.length > 20) throw new Error("Use at most 20 evidence URLs.");
        const result = await apiJson(specUrl("research"), {
          method: "POST",
          headers: headers(),
          body: JSON.stringify({
            expected_revision_id: current.revision_id,
            expected_hash: current.content_hash,
            evidence_urls: evidenceUrls,
            competitor_query: $("specCompetitorQuery").value.trim(),
          }),
        });
        renderSpec(result.specification);
        await refreshList();
        await refreshHistory();
        showToast("Research observations added as a new revision. Evidence limitations remain visible.", "success");
      } catch (err) {
        if (message) message.textContent = err.message;
        showToast(err.message, "error");
      } finally { if (button) button.disabled = false; }
    });

    const confirm = $("specApproveConfirm");
    if (confirm) confirm.addEventListener("change", () => { if (current) renderValidation(current); });
    const queueConfirm = $("specFactoryQueueConfirm");
    if (queueConfirm) queueConfirm.addEventListener("change", () => { if (current) renderFactoryQueue(current); });
    const queueButton = $("specFactoryQueueButton");
    if (queueButton) queueButton.addEventListener("click", async () => {
      if (!current || !current.approved || !current.product_id || !queueConfirm || !queueConfirm.checked) return;
      const boundRevision = current;
      queueButton.disabled = true;
      setText("specFactoryQueueMessage", "Verifying exact approved revision and queueing a factory job…");
      try {
        const result = await apiJson(specUrl("factory-job"), {
          method: "POST",
          headers: headers(),
          body: JSON.stringify({ revision_id: boundRevision.revision_id, content_hash: boundRevision.content_hash }),
        });
        const job = result.job || {};
        queuedJobs.set(boundRevision.revision_id, job);
        queueConfirm.checked = false;
        renderFactoryQueue(current);
        await refreshList();
        showToast("Factory job queued and bound to the approved revision. Generation has not been started in Spec Studio.", "success");
      } catch (err) {
        setText("specFactoryQueueMessage", err.message);
        showToast(err.message, "error");
        if (current) renderFactoryQueue(current);
      }
    });
    const approve = $("specApproveButton");
    if (approve) approve.addEventListener("click", async () => {
      if (!current || !$("specApproveConfirm").checked) return;
      approve.disabled = true;
      try {
        const result = await apiJson(specUrl("approve"), {
          method: "POST",
          headers: headers(),
          body: JSON.stringify({ revision_id: current.revision_id, content_hash: current.content_hash, confirmed: true }),
        });
        renderSpec(result.specification);
        await refreshList();
        await refreshHistory();
        showToast("Exact specification revision approved. No build or product code was generated.", "success");
      } catch (err) { showToast(err.message, "error"); if (current) renderValidation(current); }
    });

    const reject = $("specRejectButton");
    if (reject) reject.addEventListener("click", async () => {
      if (!current || !window.confirm("Reject this exact specification revision?")) return;
      const reason = window.prompt("Optional reason (up to 500 characters):", "");
      if (reason === null) return;
      reject.disabled = true;
      try {
        const result = await apiJson(specUrl("reject"), {
          method: "POST",
          headers: headers(),
          body: JSON.stringify({ revision_id: current.revision_id, content_hash: current.content_hash, confirmed: true, reason: reason.slice(0, 500) }),
        });
        renderSpec(result.specification);
        await refreshList();
        await refreshHistory();
        showToast("Specification revision rejected and recorded in history.", "success");
      } catch (err) { showToast(err.message, "error"); }
      finally { reject.disabled = false; }
    });

    const regenerate = $("specRegenerateButton");
    if (regenerate) regenerate.addEventListener("click", async () => {
      if (!current) return;
      if (!window.confirm("Regenerate unlocked planning suggestions? This creates a new revision and does not start a build.")) return;
      regenerate.disabled = true;
      try {
        const result = await apiJson(specUrl("regenerate"), {
          method: "POST",
          headers: headers(),
          body: JSON.stringify({
            expected_revision_id: current.revision_id,
            expected_hash: current.content_hash,
            idea: $("specRegenerateIdea").value.trim() || undefined,
          }),
        });
        renderSpec(result.specification);
        await refreshList();
        await refreshHistory();
        showToast("A new draft revision was created. Protected owner decisions were preserved.", "success");
      } catch (err) { showToast(err.message, "error"); }
      finally { regenerate.disabled = false; }
    });

    const history = $("specHistoryList");
    if (history) history.addEventListener("click", async (event) => {
      const button = event.target.closest("[data-spec-history-revision]");
      if (!button || !current) return;
      try {
        const result = await apiJson(specUrl("revisions") + "/" + encodeURIComponent(button.dataset.specHistoryRevision));
        const item = result.revision;
        const detail = $("specHistoryDetail");
        if (detail) {
          detail.hidden = false;
          detail.innerHTML = '<strong>Immutable revision ' + escapeHtml(String(item.revision_number)) + ' · ' + escapeHtml(item.approval_status || "pending") + '</strong><p class="spec-hash">' + escapeHtml(item.content_hash) + '</p><pre>' + escapeHtml(JSON.stringify({ content: item.content, provenance: item.provenance, locked_fields: item.locked_fields, generation: item.generation, generation_integrity_verified: item.generation_integrity_verified }, null, 2)) + '</pre>';
        }
      } catch (err) { showToast(err.message, "error"); }
    });

    const close = $("specCloseButton");
    if (close) close.addEventListener("click", () => {
      current = null;
      fitRequestSequence += 1;
      fitState = { revision_id: "", content_hash: "", evaluation: null, acknowledgment: null, blockers: [], loading: false, error: "" };
      setFitControlsDisabled();
      $("specCreatePanel").hidden = false;
      $("specActiveWorkspace").hidden = true;
      setText("specCreateMessage", "");
    });
  }

  function init() {
    bind();
    if (!apiState.account) clear();
  }

  window.ProductSpecifications = { init, refresh, clear };
})();
