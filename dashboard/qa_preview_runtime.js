(() => {
  "use strict";

  const root = document.getElementById("qa-preview-root");
  const payloadNode = document.getElementById("qa-preview-model");
  if (!root || !payloadNode || window.parent === window) return;

  const payload = JSON.parse(payloadNode.textContent || "{}");
  const product = payload.product && typeof payload.product === "object" ? payload.product : {};
  const routes = Array.isArray(product.routes) ? product.routes.slice(0, 24) : [];
  const channel = String(payload.channel || root.dataset.channel || "");
  const errorMessages = [];
  const networkAttempts = [];
  let currentRoute = routes[0]?.path || "/";
  let currentViewport = "desktop";

  const bounded = (value, max = 180) => String(value || "").replace(/[\u0000-\u001f\u007f]/g, " ").slice(0, max);
  const node = (tag, className, text) => {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined && text !== null) element.textContent = String(text);
    return element;
  };
  const postToParent = (type, fields = {}) => {
    window.parent.postMessage({ channel, type, ...fields }, "*");
  };
  const addError = (value) => {
    if (errorMessages.length < 8) errorMessages.push(bounded(value, 180) || "Preview runtime error");
  };

  window.addEventListener("error", (event) => addError(event.message || "window error"));
  window.addEventListener("unhandledrejection", (event) => addError(event.reason?.message || event.reason || "unhandled rejection"));
  document.addEventListener("securitypolicyviolation", (event) => addError("CSP blocked " + event.effectiveDirective));
  const originalConsoleError = console.error.bind(console);
  console.error = (...args) => {
    addError(args.map((item) => typeof item === "string" ? item : "console.error").join(" "));
    originalConsoleError(...args);
  };
  if (typeof window.fetch === "function") {
    window.fetch = () => {
      networkAttempts.push("fetch");
      return Promise.reject(new TypeError("Network access is disabled in the Product QA preview."));
    };
  }
  if (window.XMLHttpRequest) {
    window.XMLHttpRequest.prototype.open = function() {
      networkAttempts.push("XMLHttpRequest");
      throw new TypeError("Network access is disabled in the Product QA preview.");
    };
  }

  const features = Array.isArray(product.features) ? product.features.slice(0, 12) : [];
  const pageKind = (route) => ["home", "contact", "login", "register", "workspace", "admin", "requests"].includes(route.kind) ? route.kind : "page";

  function addFeatures(parent) {
    if (!features.length) return;
    const grid = node("div", "qa-preview-feature-grid");
    features.forEach((feature) => {
      if (!feature || typeof feature !== "object") return;
      const card = node("article", "qa-preview-feature");
      card.append(node("h2", "", bounded(feature.name || "Capability", 100)));
      card.append(node("p", "", bounded(feature.description || "Approved capability.", 240)));
      grid.append(card);
    });
    if (grid.childElementCount) parent.append(grid);
  }

  function buildForm(kind) {
    const form = node("form", "qa-preview-form");
    form.dataset.qaPreviewForm = kind;
    const fields = kind === "contact"
      ? [["name", "Your name", "text", true], ["email", "Email address", "email", true], ["message", "How can we help?", "textarea", true]]
      : kind === "register"
        ? [["name", "Name", "text", true], ["email", "Email address", "email", true], ["password", "Password", "password", true]]
        : [["email", "Email address", "email", true], ["password", "Password", "password", true]];
    fields.forEach(([name, labelText, type, required]) => {
      const label = node("label", "", labelText);
      const control = type === "textarea" ? node("textarea", "") : node("input", "");
      control.name = name;
      control.id = "preview-" + kind + "-" + name;
      control.required = Boolean(required);
      if (type !== "textarea") control.type = type;
      if (name === "password") control.minLength = 12;
      label.htmlFor = control.id;
      label.append(control);
      form.append(label);
    });
    const submit = node("button", "qa-preview-action", kind === "contact" ? "Preview message" : kind === "register" ? "Preview registration" : "Preview sign in");
    submit.type = "submit";
    form.append(submit);
    const status = node("p", "qa-preview-status", "Preview only. Nothing will be submitted or saved.");
    status.setAttribute("role", "status");
    status.setAttribute("aria-live", "polite");
    form.append(status);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (!form.checkValidity()) {
        status.textContent = "Please correct the required fields before continuing.";
        return;
      }
      status.textContent = "Preview interaction confirmed. No request was sent and no data was saved.";
    });
    return form;
  }

  function renderRoute(routePath) {
    const route = routes.find((item) => item && item.path === routePath) || routes[0];
    if (!route) return false;
    currentRoute = route.path;
    const shell = node("div", "qa-preview-shell");
    const header = node("header", "qa-preview-header");
    header.append(node("p", "qa-preview-brand", bounded(product.title || "Product preview", 120)));
    const nav = node("nav", "qa-preview-nav");
    nav.setAttribute("aria-label", "Preview page navigation");
    routes.forEach((item) => {
      if (!item || typeof item.path !== "string") return;
      const button = node("button", "", bounded(item.label || item.title || item.path, 100));
      button.type = "button";
      button.dataset.qaRoute = item.path;
      if (item.path === route.path) button.setAttribute("aria-current", "page");
      button.addEventListener("click", () => renderRoute(item.path));
      nav.append(button);
    });
    header.append(nav);
    shell.append(header);

    const main = node("main", "qa-preview-main");
    main.dataset.qaPreviewMain = "true";
    const kind = pageKind(route);
    if (kind === "home") {
      const hero = node("section", "qa-preview-hero");
      hero.append(node("p", "eyebrow", bounded(product.template_name || "Approved product preview", 120)));
      hero.append(node("h1", "", bounded(product.title || route.title || "Product", 160)));
      hero.append(node("p", "qa-preview-description", bounded(product.description || "A preview of the approved product specification.", 500)));
      const audience = Array.isArray(product.target_audience) ? product.target_audience.slice(0, 4).map((item) => bounded(item, 100)) : [];
      if (audience.length) hero.append(node("p", "qa-preview-audience", "Designed for " + audience.join(", ")));
      const cta = node("button", "qa-preview-action", "Explore the contact page");
      cta.type = "button";
      cta.addEventListener("click", () => {
        const contact = routes.find((item) => item.kind === "contact");
        if (contact) renderRoute(contact.path);
      });
      hero.append(cta);
      main.append(hero);
      addFeatures(main);
    } else if (["contact", "login", "register"].includes(kind)) {
      const section = node("section", "qa-preview-page");
      section.append(node("p", "eyebrow", kind === "contact" ? "Local preview interaction" : "Isolated account preview"));
      section.append(node("h1", "", bounded(route.title || route.label || "Preview", 160)));
      section.append(node("p", "qa-preview-description", kind === "contact"
        ? "Try required fields and email validation. This preview never sends or stores the message."
        : "Generated account screens are represented for layout review only. This does not authenticate or create accounts."));
      section.append(buildForm(kind));
      main.append(section);
    } else {
      const section = node("section", "qa-preview-page");
      section.append(node("p", "eyebrow", bounded(product.template_name || "Approved product preview", 120)));
      section.append(node("h1", "", bounded(route.title || route.label || "Product page", 160)));
      section.append(node("p", "qa-preview-description", bounded(product.description || "Preview content derived from the approved specification.", 500)));
      if (["workspace", "admin", "requests"].includes(kind)) {
        section.append(node("p", "qa-preview-notice", "Private workspace preview. No user session, production record, or administrator data is loaded."));
        if (kind === "workspace" || kind === "requests") section.append(buildForm("contact"));
      }
      addFeatures(section);
      main.append(section);
    }
    shell.append(main);
    shell.append(node("footer", "qa-preview-footer", "Isolated-origin Product QA preview · demo-only interactions · no external network or production writes"));
    root.replaceChildren(shell);
    postToParent("qa-preview-route", { path: bounded(route.path, 200) });
    return true;
  }

  function checkResult(id, passed, evidence, failure) {
    return {
      id,
      status: passed ? "passed" : "failed",
      evidence: bounded(evidence, 200),
      failure_details: passed ? "" : bounded(failure || "The preview check failed.", 200),
    };
  }

  function waitForFrameWidth(viewport) {
    const widths = { desktop: 1280, tablet: 768, mobile: 390 };
    const width = widths[viewport];
    if (!width) return Promise.resolve({ width: window.innerWidth, scroll: document.documentElement.scrollWidth, failure: "Unsupported viewport." });
    const requestId = channel + "-" + Math.random().toString(36).slice(2, 12);
    return new Promise((resolve) => {
      let settled = false;
      const finish = (failure) => {
        if (settled) return;
        settled = true;
        window.removeEventListener("message", receive);
        if (failure) {
          resolve({ width: window.innerWidth, scroll: document.documentElement.scrollWidth, failure });
          return;
        }
        requestAnimationFrame(() => requestAnimationFrame(() => {
          resolve({
            width: window.innerWidth,
            scroll: Math.max(document.documentElement.scrollWidth, document.body?.scrollWidth || 0),
            failure: "",
          });
        }));
      };
      const receive = (event) => {
        if (event.source !== window.parent || event.data?.channel !== channel || event.data?.type !== "qa-preview-viewport-ready" || event.data?.request_id !== requestId) return;
        finish("");
      };
      window.addEventListener("message", receive);
      setTimeout(() => finish("Parent viewport acknowledgement timed out."), 2500);
      postToParent("qa-preview-viewport-request", { request_id: requestId, width, viewport });
    });
  }

  async function runBrowserChecks(requestedViewport) {
    const started = performance.now();
    const navigationFailures = [];
    let interactionPassed = false;
    let interactionFailure = "The approved preview has no contact form route.";
    let interactionEvidence = "";
    for (const route of routes) {
      const button = Array.from(root.querySelectorAll("[data-qa-route]" )).find((item) => item.dataset.qaRoute === route.path);
      if (!button) {
        navigationFailures.push("Missing preview route control " + bounded(route.path, 70));
        continue;
      }
      button.click();
      if (currentRoute !== route.path || !root.querySelector("main h1")) navigationFailures.push("Preview route did not render: " + bounded(route.path, 70));
    }

    const contactRoute = routes.find((route) => route.kind === "contact");
    if (contactRoute) {
      renderRoute(contactRoute.path);
      const form = root.querySelector('form[data-qa-preview-form="contact"]');
      const name = form?.querySelector('[name="name"]');
      const email = form?.querySelector('[name="email"]');
      const message = form?.querySelector('[name="message"]');
      if (form && name && email && message) {
        const emptyRejected = !form.checkValidity();
        name.value = "Preview QA";
        email.value = "not-an-email";
        message.value = "Form state QA only.";
        const badEmailRejected = !form.checkValidity();
        email.value = "qa@example.test";
        const validAccepted = form.checkValidity();
        form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
        const status = form.querySelector('[role="status"]')?.textContent || "";
        interactionPassed = emptyRejected && badEmailRejected && validAccepted && status.includes("No request was sent") && networkAttempts.length === 0;
        interactionEvidence = "Required fields and email validation were exercised in the isolated data-only preview; submit stayed local with no network request or persistence.";
        interactionFailure = "Required-field/email validation failed, or the preview form attempted network access or persistence.";
      } else {
        interactionFailure = "The contact form preview did not render all expected controls.";
      }
    }

    renderRoute(routes[0]?.path || "/");
    const main = root.querySelector("main[data-qa-preview-main]");
    const nav = root.querySelector('nav[aria-label="Preview page navigation"]');
    const headingCount = main?.querySelectorAll("h1").length || 0;
    const controls = Array.from(root.querySelectorAll("button,input,textarea,select"));
    const unlabeled = controls.filter((control) => {
      if (control.tagName === "BUTTON") return !(control.textContent.trim() || control.getAttribute("aria-label"));
      if (!control.id) return !(control.closest("label") || control.getAttribute("aria-label"));
      return !(root.querySelector('label[for="' + CSS.escape(control.id) + '"]') || control.closest("label") || control.getAttribute("aria-label"));
    });
    const focusable = controls.every((control) => control.disabled || control.tabIndex >= 0);
    let visibleFocusRule = false;
    try {
      for (const sheet of Array.from(document.styleSheets)) {
        for (const rule of Array.from(sheet.cssRules || [])) {
          if (String(rule.cssText || "").includes(":focus-visible")) visibleFocusRule = true;
        }
      }
    } catch (_) { visibleFocusRule = false; }
    const accessibilityPassed = Boolean(main && nav && nav.getAttribute("aria-label") && headingCount === 1 && !unlabeled.length && focusable && visibleFocusRule);

    const startViewport = Object.prototype.hasOwnProperty.call({ desktop: 1, tablet: 1, mobile: 1 }, requestedViewport) ? requestedViewport : "desktop";
    const overflow = [];
    for (const viewport of ["desktop", "tablet", "mobile"]) {
      const measurement = await waitForFrameWidth(viewport);
      if (measurement.failure || Math.abs(measurement.width - ({ desktop: 1280, tablet: 768, mobile: 390 }[viewport])) > 2 || measurement.scroll > measurement.width + 2) {
        overflow.push(viewport + ": " + (measurement.failure || (measurement.scroll + "px content in " + measurement.width + "px viewport")));
      }
    }
    await waitForFrameWidth(startViewport);
    const elapsed = Math.round(performance.now() - started);
    const runtimePassed = errorMessages.length === 0;
    const interactionOk = interactionPassed;
    const responsivenessPassed = overflow.length === 0;
    const results = [
      checkResult("browser_console_errors", runtimePassed, runtimePassed ? "No uncaught preview window error, unhandled rejection, CSP violation, or console.error was observed. DevTools-only messages are not instrumented." : errorMessages.slice(0, 3).join("; "), "Preview runtime errors: " + errorMessages.slice(0, 3).join("; ")),
      checkResult("browser_interactions", interactionOk, interactionEvidence, interactionFailure),
      checkResult("browser_accessibility", accessibilityPassed, accessibilityPassed ? "The data-only preview has a named navigation landmark, one page heading, labeled controls, keyboard-focusable buttons, and visible focus styling. Contrast and assistive-technology behavior are not measured." : "Landmark, heading, control label, keyboard focus, or visible focus checks failed.", "Review the preview landmarks, headings, control names, keyboard focus, and focus-visible styles."),
      checkResult("browser_responsiveness", responsivenessPassed, responsivenessPassed ? "The isolated renderer completed desktop (1280px), tablet (768px), and mobile (390px) iframe viewport measurements without horizontal overflow." : overflow.join("; "), "Preview viewport issues: " + overflow.join("; ")),
      checkResult("browser_navigation", navigationFailures.length === 0, navigationFailures.length ? navigationFailures.join("; ") : "Visited all " + routes.length + " approved specification routes in the sandboxed preview; each rendered a page heading.", "Preview navigation issues: " + navigationFailures.join("; ")),
      checkResult("browser_performance", elapsed <= 1500, "Data-only route, interaction, and viewport checks completed in " + elapsed + " ms. This is isolated preview-render timing, not live network or generated-app LCP.", elapsed > 1500 ? "Isolated preview checks exceeded the 1500 ms client budget." : ""),
    ];
    postToParent("qa-preview-results", { checks: results, routes_checked: routes.length, renderer: "sandboxed_data_only", elapsed_ms: elapsed });
  }

  window.addEventListener("message", (event) => {
    if (event.source !== window.parent || event.data?.channel !== channel) return;
    if (event.data?.type === "qa-preview-set-viewport") {
      if (["desktop", "tablet", "mobile"].includes(event.data.viewport)) currentViewport = event.data.viewport;
      return;
    }
    if (event.data?.type === "qa-preview-run-browser-checks") {
      runBrowserChecks(event.data.viewport || currentViewport).catch((error) => {
        addError(error?.message || error || "Browser QA runner failed");
        postToParent("qa-preview-results", { checks: [], error: bounded(error?.message || error, 180) });
      });
      return;
    }
    if (event.data?.type === "qa-preview-navigate" && typeof event.data.path === "string") renderRoute(event.data.path);
  });

  renderRoute(currentRoute);
  postToParent("qa-preview-ready", { route_count: routes.length, renderer: "sandboxed_data_only" });
})();
