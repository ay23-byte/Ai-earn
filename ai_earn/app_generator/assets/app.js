"use strict";
(() => {
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || "";
  const menu = document.querySelector("[data-menu-toggle]");
  if (menu) menu.addEventListener("click", () => {
    const open = menu.getAttribute("aria-expanded") !== "true";
    menu.setAttribute("aria-expanded", String(open));
  });

  const request = async (url, options = {}) => {
    const response = await fetch(url, {
      credentials: "same-origin",
      ...options,
      headers: {
        Accept: "application/json",
        ...(options.body ? { "Content-Type": "application/json" } : {}),
        ...(options.method && options.method !== "GET" ? { "X-CSRF-Token": csrf } : {}),
        ...(options.headers || {})
      }
    });
    let payload = {};
    try { payload = await response.json(); } catch (_) { payload = {}; }
    if (!response.ok) throw new Error((payload.error && payload.error.message) || "The request could not be completed.");
    return payload;
  };

  const setStatus = (node, message, isError = false) => {
    if (!node) return;
    node.textContent = message;
    node.classList.toggle("error-text", Boolean(isError));
  };

  const renderRecords = async (panel) => {
    const kind = panel.dataset.recordKind;
    const list = panel.querySelector("[data-record-list]");
    const status = panel.querySelector("[data-list-status]");
    setStatus(status, "Loading saved records…");
    try {
      const result = await request("/api/records?kind=" + encodeURIComponent(kind));
      list.replaceChildren();
      for (const item of result.items || []) {
        const li = document.createElement("li");
        li.className = "record-item";
        const name = document.createElement("strong");
        name.textContent = item.name;
        const detail = document.createElement("span");
        detail.textContent = item.description;
        const meta = document.createElement("small");
        meta.textContent = "Saved " + new Date(item.created_at * 1000).toLocaleString();
        li.append(name, detail, document.createElement("br"), meta);
        if (item.owner_display_name) {
          const owner = document.createElement("small");
          owner.textContent = "Owner: " + item.owner_display_name;
          li.append(document.createElement("br"), owner);
        }
        list.append(li);
      }
      setStatus(status, (result.items || []).length ? "Records loaded." : "No records yet. Add one to get started.");
    } catch (error) {
      list.replaceChildren();
      setStatus(status, error.message, true);
    }
  };

  document.querySelectorAll("[data-record-panel]").forEach((panel) => {
    renderRecords(panel);
    panel.querySelector("[data-refresh-records]")?.addEventListener("click", () => renderRecords(panel));
  });

  document.querySelectorAll("[data-api-form]").forEach((form) => {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (!form.reportValidity()) return;
      const status = form.querySelector("[data-form-status]");
      const button = form.querySelector("button[type=submit]");
      if (button) { button.disabled = true; button.dataset.oldText = button.textContent; button.textContent = "Sending…"; }
      setStatus(status, "Submitting securely…");
      try {
        const data = Object.fromEntries(new FormData(form).entries());
        delete data.csrf;
        const route = form.dataset.apiForm;
        const result = await request(form.action, { method: "POST", body: JSON.stringify(data) });
        if (route === "login" || route === "register") {
          setStatus(status, "Signed in. Opening your workspace…");
          window.location.assign(result.redirect || "/app");
          return;
        }
        form.reset();
        setStatus(status, result.message || "Your message was saved.");
      } catch (error) {
        setStatus(status, error.message, true);
      } finally {
        if (button) { button.disabled = false; button.textContent = button.dataset.oldText || "Submit"; }
      }
    });
  });

  document.querySelectorAll("[data-record-form]").forEach((form) => {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (!form.reportValidity()) return;
      const status = form.querySelector("[data-form-status]");
      const button = form.querySelector("button[type=submit]");
      if (button) { button.disabled = true; button.dataset.oldText = button.textContent; button.textContent = "Saving…"; }
      setStatus(status, "Saving to your account…");
      try {
        const values = Object.fromEntries(new FormData(form).entries());
        const data = { kind: form.dataset.recordKind, name: values.name, description: values.description };
        const result = await request("/api/records", { method: "POST", body: JSON.stringify(data) });
        form.reset();
        setStatus(status, result.message || "Saved.");
        document.querySelectorAll("[data-record-panel][data-record-kind='" + CSS.escape(data.kind) + "']").forEach(renderRecords);
      } catch (error) {
        setStatus(status, error.message, true);
      } finally {
        if (button) { button.disabled = false; button.textContent = button.dataset.oldText || "Save"; }
      }
    });
  });

  const catalog = document.querySelector("[data-catalog-kind]");
  if (catalog) {
    const status = document.getElementById("catalog-status");
    const loadCatalog = async () => {
      setStatus(status, "Loading catalog…");
      try {
        const result = await request("/api/catalog?kind=" + encodeURIComponent(catalog.dataset.catalogKind));
        catalog.replaceChildren();
        for (const item of result.items || []) {
          const article = document.createElement("article");
          article.className = "card catalog-card";
          const eyebrow = document.createElement("p");
          eyebrow.className = "eyebrow";
          eyebrow.textContent = item.is_sample ? "Sample record — review before use" : "Available";
          const heading = document.createElement("h2");
          heading.textContent = item.name;
          const body = document.createElement("p");
          body.textContent = item.description;
          const button = document.createElement("button");
          button.type = "button";
          button.className = "button secondary";
          button.textContent = catalog.dataset.catalogAction;
          button.addEventListener("click", async () => {
            try {
              const kind = catalog.dataset.catalogKind === "course" ? "enrollment" : "cart_item";
              await request("/api/records", { method: "POST", body: JSON.stringify({ kind, name: item.name, description: "Catalog item " + item.id }) });
              setStatus(status, "Saved to your account. No payment was collected.");
            } catch (error) {
              setStatus(status, error.message + (error.message.includes("sign in") ? " Use the sign-in link first." : ""), true);
            }
          });
          article.append(eyebrow, heading, body, button);
          catalog.append(article);
        }
        setStatus(status, result.items?.length ? "Catalog loaded." : "No catalog items are available yet.");
      } catch (error) { setStatus(status, error.message, true); }
    };
    loadCatalog();
  }

  const overview = document.getElementById("admin-overview");
  if (overview) {
    request("/api/admin/overview").then((result) => {
      overview.replaceChildren();
      for (const [label, value] of Object.entries(result.metrics || {})) {
        const tile = document.createElement("div");
        tile.className = "metric";
        const number = document.createElement("strong");
        number.textContent = String(value);
        const caption = document.createElement("span");
        caption.textContent = label;
        tile.append(number, caption);
        overview.append(tile);
      }
    }).catch((error) => setStatus(overview, error.message, true));
  }

  const usersList = document.getElementById("admin-users");
  if (usersList) {
    const status = document.getElementById("admin-users-status");
    request("/api/admin/users").then((result) => {
      usersList.replaceChildren();
      for (const user of result.users || []) {
        const item = document.createElement("li");
        item.className = "record-item";
        const name = document.createElement("strong");
        name.textContent = user.email;
        const role = document.createElement("small");
        role.textContent = "Role: " + user.role;
        item.append(name, role);
        usersList.append(item);
      }
      setStatus(status, "Account list loaded.");
    }).catch((error) => setStatus(status, error.message, true));
  }

  const contactsList = document.getElementById("admin-contacts");
  if (contactsList) {
    const status = document.getElementById("admin-contacts-status");
    request("/api/admin/contacts").then((result) => {
      contactsList.replaceChildren();
      for (const message of result.messages || []) {
        const item = document.createElement("li");
        item.className = "record-item";
        const sender = document.createElement("strong");
        sender.textContent = message.name + " · " + message.email;
        const content = document.createElement("p");
        content.textContent = message.message;
        const meta = document.createElement("small");
        meta.textContent = "Received " + new Date(message.created_at * 1000).toLocaleString();
        item.append(sender, content, meta);
        contactsList.append(item);
      }
      setStatus(status, (result.messages || []).length ? "Contact messages loaded." : "No contact messages yet.");
    }).catch((error) => setStatus(status, error.message, true));
  }

  document.querySelectorAll("[data-logout-form]").forEach((form) => {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      try { await request("/api/auth/logout", { method: "POST", body: "{}" }); window.location.assign("/"); }
      catch (error) { const status = form.querySelector("[data-form-status]"); setStatus(status, error.message, true); }
    });
  });
})();
