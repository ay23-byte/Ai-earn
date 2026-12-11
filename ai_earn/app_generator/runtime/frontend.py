"""Server-rendered pages for all generated website and SaaS templates."""
from __future__ import annotations

from typing import Any, Mapping

from .components import card, e, layout
from .settings import APP


def _features() -> str:
    items = APP["features"]
    return '<div class="card-grid">' + "".join(
        card(item["name"], item["description"], eyebrow=f"Capability {index + 1}")
        for index, item in enumerate(items)
    ) + "</div>"


def _contact_form(csrf: str) -> str:
    return f'''<form class="form-card" id="contact-form" data-api-form="contact" action="/api/contact" method="post">
<input type="hidden" name="csrf" value="{e(csrf)}">
<label for="contact-name">Your name</label><input id="contact-name" name="name" autocomplete="name" maxlength="100" required>
<label for="contact-email">Email address</label><input id="contact-email" name="email" type="email" autocomplete="email" maxlength="254" required>
<label for="contact-message">How can we help?</label><textarea id="contact-message" name="message" rows="5" maxlength="2000" required></textarea>
<button class="button primary" type="submit">Send message</button><p class="form-status" data-form-status role="status" aria-live="polite"></p>
</form>'''


def _auth_form(page_kind: str, csrf: str) -> str:
    if page_kind == "register" and not APP["allow_signup"]:
        return '<section class="panel"><h1>Account creation is disabled</h1><p>An administrator has not enabled self-registration. Ask the site operator to create an account.</p><a class="button" href="/">Return home</a></section>'
    register = page_kind == "register"
    title = "Create your account" if register else "Sign in to your account"
    extra = '<label for="auth-name">Name</label><input id="auth-name" name="name" autocomplete="name" maxlength="100" required>' if register else ""
    register_notice = '<p class="muted">Public registration assigns only the default member role. It cannot grant administrator access.</p>' if register else ""
    other = '<p>Already registered? <a href="/login">Sign in</a></p>' if register else '<p>Need an account? <a href="/register">Register</a></p>'
    return f'''<section class="narrow-panel"><p class="eyebrow">Private workspace</p><h1>{title}</h1>{register_notice}
<form class="form-card" id="auth-form" data-api-form="{('register' if register else 'login')}" action="/api/auth/{('register' if register else 'login')}" method="post">
<input type="hidden" name="csrf" value="{e(csrf)}">{extra}
<label for="auth-email">Email address</label><input id="auth-email" name="email" type="email" autocomplete="email" maxlength="254" required>
<label for="auth-password">Password</label><input id="auth-password" name="password" type="password" autocomplete="{('new-password' if register else 'current-password')}" minlength="12" maxlength="128" required>
<button class="button primary" type="submit">{('Create account' if register else 'Sign in')}</button><p class="form-status" data-form-status role="status" aria-live="polite"></p>
</form>{other}</section>'''


def _record_form(kind: str, title: str, button: str, csrf: str, *, description: str = "") -> str:
    description_html = f"<p>{e(description)}</p>" if description else ""
    return f'''<form class="form-card record-form" data-record-form data-record-kind="{e(kind)}" action="/api/records" method="post">
<input type="hidden" name="csrf" value="{e(csrf)}"><input type="hidden" name="kind" value="{e(kind)}"><h2>{e(title)}</h2>{description_html}
<label>Title<input name="name" maxlength="120" required></label>
<label>Details<textarea name="description" rows="3" maxlength="1000" required></textarea></label>
<button class="button primary" type="submit">{e(button)}</button><p class="form-status" data-form-status role="status" aria-live="polite"></p>
</form>'''


def _record_panel(title: str, kind: str) -> str:
    return f'''<section class="panel" data-record-panel data-record-kind="{e(kind)}"><div class="section-heading"><div><p class="eyebrow">Saved to your account</p><h2>{e(title)}</h2></div><button class="button secondary" type="button" data-refresh-records>Refresh</button></div>
<p class="form-status" data-list-status role="status" aria-live="polite">Loading your records…</p><ul class="record-list" data-record-list></ul></section>'''


def _catalog_panel() -> str:
    if APP["id"] == "online_course_platform":
        kind, action = "course", "Enroll"
        detail = "Choose a course. Enrollment is stored for your signed-in account; sample catalog items are identified as samples."
    else:
        kind, action = "product", "Add to cart"
        detail = "Browse the catalog and save an item to your cart. This starter does not accept payments or card data."
    return f'''<section class="panel"><p class="eyebrow">Catalog</p><h2>Available {('courses' if kind == 'course' else 'items')}</h2><p>{detail}</p>
<p id="catalog-status" class="form-status" role="status" aria-live="polite">Loading catalog…</p><div id="catalog-list" class="card-grid" data-catalog-kind="{kind}" data-catalog-action="{action}"></div></section>'''


def _body(page: Mapping[str, Any], csrf: str, user: Mapping[str, Any] | None) -> str:
    kind = page["kind"]
    title = page["title"]
    if kind == "home":
        cta_path = "/app" if APP["auth_enabled"] and user else "/courses" if APP["id"] == "online_course_platform" else "/shop" if APP["id"] == "ecommerce_storefront" else "/contact"
        cta_label = "Open your workspace" if APP["auth_enabled"] and user else "Explore the catalog" if APP["id"] in {"online_course_platform", "ecommerce_storefront"} else "Start a conversation"
        hero = f'''<section class="hero"><p class="eyebrow">{e(APP['template_name'])}</p><h1>{e(APP['site_title'])}</h1><p class="hero-copy">{e(APP['site_description'])}</p><p class="audience">Designed for {e(', '.join(APP['target_audience']))}</p><a class="button primary" href="{e(cta_path)}">{e(cta_label)}</a></section>'''
        return hero + f'<section class="section-block"><div class="section-heading"><div><p class="eyebrow">A useful first release</p><h2>Built around your workflow</h2></div></div>{_features()}</section><section class="callout"><h2>Start with a clear next step</h2><p>{e(APP["customer_problem"] or APP["site_description"])}</p><a href="/contact" class="text-link">Talk with the team</a></section>'
    if kind in {"services", "features", "work"}:
        heading = "Selected work" if kind == "work" else "What you can do" if kind == "features" else "Services designed around outcomes"
        return f'<section class="page-intro"><p class="eyebrow">{e(APP["template_name"])}</p><h1>{e(title)}</h1><p>{e(APP["site_description"])}</p></section><h2>{e(heading)}</h2>{_features()}<section class="callout"><h2>Have a specific goal?</h2><p>Share the outcome you need and receive a clear next step.</p><a class="button secondary" href="/contact">Get in touch</a></section>'
    if kind == "about":
        return f'<section class="page-intro"><p class="eyebrow">Our approach</p><h1>{e(title)}</h1><p>{e(APP["site_description"])}</p></section><section class="panel"><h2>Who this is for</h2><p>{e(", ".join(APP["target_audience"]))}</p><h2>Problem we are solving</h2><p>{e(APP["customer_problem"] or "The product brief identifies a workflow to improve. Validate the details with representative users.")}</p></section>{_features()}'
    if kind == "contact":
        return f'<section class="page-intro"><p class="eyebrow">We will follow up</p><h1>{e(title)}</h1><p>Share a short message. It is stored in this application\'s local database for the site operator; no external email is sent by default.</p></section>{_contact_form(csrf)}'
    if kind == "pricing":
        return f'''<section class="page-intro"><p class="eyebrow">Plan information</p><h1>{e(title)}</h1><p>Choose a plan for planning purposes. Billing and payment processing are not configured in this generated application.</p></section>
<div class="card-grid"><article class="card"><p class="eyebrow">Start</p><h2>Starter</h2><p>Explore the core workflow with a small team.</p><a class="button secondary" href="{('/register' if APP['auth_enabled'] else '/contact')}">{('Create account' if APP['auth_enabled'] else 'Ask about access')}</a></article><article class="card featured"><p class="eyebrow">Grow</p><h2>Team</h2><p>Review team workflows and decide what support is needed.</p><a class="button secondary" href="/contact">Discuss the team plan</a></article></div>
<p class="notice">No card details are collected. Do not treat a local plan selection as a paid subscription.</p>'''
    if kind == "catalog":
        return f'<section class="page-intro"><p class="eyebrow">{e(APP["template_name"])}</p><h1>{e(title)}</h1><p>{e(APP["site_description"])}</p></section>{_catalog_panel()}'
    if kind == "workspace":
        record_kind = "cart_item" if APP["id"] == "ecommerce_storefront" else "workspace_item" if APP["id"] in {"admin_dashboard", "subscription_saas"} else "learning_note" if APP["id"] == "online_course_platform" else "support_request"
        if APP["id"] == "ecommerce_storefront":
            intro = "Your saved cart items. This preview deliberately stops before payment collection or order charging."
            form = ""
        elif APP["id"] == "online_course_platform":
            intro = "Review course enrollments and keep private learning notes. Coursework is stored under your signed-in account; an administrator can review submissions."
            return (
                f'<section class="page-intro"><p class="eyebrow">Private learning space</p><h1>{e(title)}</h1><p>{e(intro)}</p></section>'
                + _record_panel("Your enrollments", "enrollment")
                + _record_form("learning_note", "Add a learning note", "Save note", csrf)
                + _record_panel("Your learning notes", "learning_note")
                + _record_form("coursework", "Add coursework", "Save coursework", csrf)
                + _record_panel("Your coursework", "coursework")
            )
        elif APP["id"] == "customer_portal":
            intro = "View requests associated with your account. Only an administrator can review requests across users."
            form = ""
        else:
            intro = "Create and review records belonging to your signed-in account. Administrator-only routes remain protected by server-side role checks."
            form = _record_form(record_kind, "Add a workspace item", "Save item", csrf)
        return f'<section class="page-intro"><p class="eyebrow">Private workspace</p><h1>{e(title)}</h1><p>{e(intro)}</p></section>{form}{_record_panel("Your saved activity", record_kind)}'
    if kind == "coursework":
        return (
            f'<section class="page-intro"><p class="eyebrow">Student workspace</p><h1>{e(title)}</h1>'
            '<p>Submit coursework for review. Student records are private to the account owner; administrators can review submissions.</p></section>'
            + _record_form("coursework", "New coursework submission", "Submit coursework", csrf)
            + _record_panel("Coursework submissions", "coursework")
        )
    if kind == "requests":
        return f'<section class="page-intro"><p class="eyebrow">Customer support</p><h1>{e(title)}</h1><p>Requests are saved to the application database. They are not sent to an external support system.</p></section>{_record_form("support_request", "Create a support request", "Submit request", csrf)}{_record_panel("Your requests", "support_request")}'
    if kind == "admin":
        extra = ""
        if APP["id"] == "ecommerce_storefront":
            extra = _record_form("product", "Add a catalog item", "Publish catalog item", csrf) + _record_panel("Public catalog items", "product")
        elif APP["id"] == "customer_portal":
            extra = _record_panel("Customer requests", "support_request")
        elif APP["id"] == "admin_dashboard":
            extra = _record_panel("Workspace items", "workspace_item")
        elif APP["id"] == "online_course_platform":
            extra = (
                _record_panel("Course catalog", "course")
                + _record_panel("Student coursework submissions", "coursework")
            )
        return f'<section class="page-intro"><p class="eyebrow">Administrator only</p><h1>{e(title)}</h1><p>Usage counts are computed from the local database. This page never exposes passwords or session tokens.</p></section><div id="admin-overview" class="metric-grid" aria-live="polite"><p class="form-status">Loading overview…</p></div><section class="panel"><h2>Accounts</h2><p class="form-status" id="admin-users-status" role="status" aria-live="polite">Loading account list…</p><ul id="admin-users" class="record-list"></ul></section><section class="panel"><h2>Contact messages</h2><p class="form-status" id="admin-contacts-status" role="status" aria-live="polite">Loading contact messages…</p><ul id="admin-contacts" class="record-list"></ul></section>{extra}'
    if kind == "instructor":
        return f'<section class="page-intro"><p class="eyebrow">Instructor tools</p><h1>{e(title)}</h1><p>Manage reviewed course catalog records. Public registration never grants instructor or administrator roles.</p></section>{_record_form("course", "Add a course", "Save course", csrf)}{_record_panel("Course records", "course")}'
    if kind == "settings":
        return f'''<section class="page-intro"><p class="eyebrow">Account settings</p><h1>{e(title)}</h1><p>Manage a local plan preference. No billing provider, payment form, or paid subscription is enabled.</p></section>
<form class="form-card record-form" data-record-form data-record-kind="plan_preference" action="/api/records" method="post"><input type="hidden" name="csrf" value="{e(csrf)}"><input type="hidden" name="kind" value="plan_preference"><h2>Plan preference</h2><label for="plan-name">Select a plan</label><select id="plan-name" name="name"><option value="starter">Starter</option><option value="team">Team</option></select><label for="plan-details">Reason or requirements</label><textarea id="plan-details" name="description" rows="3" maxlength="500" required></textarea><button class="button primary" type="submit">Save preference</button><p class="form-status" data-form-status role="status" aria-live="polite"></p></form>{_record_panel("Saved plan preferences", "plan_preference")}'''
    if kind in {"login", "register"}:
        return _auth_form(kind, csrf)
    return f'<section class="panel"><h1>{e(title)}</h1><p>Page content is not available.</p><a href="/">Return home</a></section>'


def render_page(
    page: Mapping[str, Any],
    *,
    csrf_token: str,
    user: Mapping[str, Any] | None,
    status: int = 200,
) -> bytes:
    body = _body(page, csrf_token, user)
    description = APP["site_description"]
    if page["kind"] == "contact":
        description = f"Contact {APP['site_title']} with a validated form."
    return layout(
        title=page["title"],
        description=description,
        path=page["path"],
        body=body,
        csrf_token=csrf_token,
        user=user,
        status=status,
        private=bool(user or page.get("roles") or page["kind"] in {"login", "register"}),
    )


def render_not_found(*, csrf_token: str, user: Mapping[str, Any] | None) -> bytes:
    body = '<section class="panel"><p class="eyebrow">404</p><h1>Page not found</h1><p>The page may have moved or you may not have access to that route.</p><a class="button secondary" href="/">Return home</a></section>'
    return layout(title="Page not found", description="The requested page was not found.", path="/404", body=body, csrf_token=csrf_token, user=user, status=404)


def render_forbidden(*, csrf_token: str, user: Mapping[str, Any] | None) -> bytes:
    body = '<section class="panel"><p class="eyebrow">403</p><h1>Access restricted</h1><p>Your account role does not allow this action. Contact the site administrator if you need access.</p><a class="button secondary" href="/">Return home</a></section>'
    return layout(title="Access restricted", description="Access to this area is restricted.", path="/forbidden", body=body, csrf_token=csrf_token, user=user, status=403)
