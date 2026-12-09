"""Small escaped HTML components shared by generated server-rendered pages."""
from __future__ import annotations

from html import escape
from typing import Any, Mapping

from .settings import APP


def e(value: Any) -> str:
    return escape(str(value if value is not None else ""), quote=True)


def navigation(active_path: str, user: Mapping[str, Any] | None, csrf_token: str) -> str:
    links: list[str] = []
    role = str(user.get("role", "")) if user else ""
    for page in APP["pages"]:
        allowed = page.get("roles") or []
        if allowed and (not user or role not in allowed):
            continue
        path = e(page["path"])
        label = e(page["label"])
        current = ' aria-current="page"' if page["path"] == active_path else ""
        links.append(f'<a href="{path}"{current}>{label}</a>')
    if APP["auth_enabled"]:
        if user:
            links.append(
                '<form class="nav-inline" data-logout-form action="/api/auth/logout" method="post">'
                f'<input type="hidden" name="csrf" value="{e(csrf_token)}">'
                '<button class="nav-link" type="submit">Sign out</button>'
                '<span class="form-status" role="status" aria-live="polite"></span></form>'
            )
        else:
            links.append('<a href="/login">Sign in</a>')
            links.append('<a class="nav-cta" href="/register">Create account</a>')
    return "".join(links)


def card(title: str, body: str, *, eyebrow: str = "") -> str:
    marker = f'<p class="eyebrow">{e(eyebrow)}</p>' if eyebrow else ""
    return f'<article class="card">{marker}<h3>{e(title)}</h3><p>{e(body)}</p></article>'


def layout(
    *,
    title: str,
    description: str,
    path: str,
    body: str,
    csrf_token: str,
    user: Mapping[str, Any] | None,
    status: int = 200,
    private: bool = False,
) -> bytes:
    full_title = f"{e(title)} · {e(APP['site_title'])}"
    description = e(description[:300])
    csrf = e(csrf_token)
    robots = "noindex,nofollow" if private or status >= 400 else "index,follow"
    alert = ""
    if status >= 400:
        alert = '<p class="notice error" role="alert">This page could not be loaded. Review the message below or return to the overview.</p>'
    signed_in = f'<span class="user-chip">{e(user.get("email"))}</span>' if user else ""
    html = f'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="{description}">
<meta name="robots" content="{robots}">
<meta property="og:title" content="{full_title}">
<meta property="og:description" content="{description}">
<meta name="csrf-token" content="{csrf}">
<title>{full_title}</title>
<link rel="stylesheet" href="/static/styles.css">
<script defer src="/static/app.js"></script>
</head>
<body>
<a class="skip-link" href="#main">Skip to content</a>
<header class="site-header">
  <a class="brand" href="/" aria-label="{e(APP['site_title'])} home"><span class="brand-mark" aria-hidden="true">A</span><span>{e(APP['site_title'])}</span></a>
  <button class="menu-toggle" type="button" aria-expanded="false" aria-controls="primary-nav" data-menu-toggle><span class="sr-only">Toggle navigation</span><span aria-hidden="true">☰</span></button>
  <nav id="primary-nav" class="primary-nav" aria-label="Primary">{navigation(path, user, csrf_token)}</nav>
  {signed_in}
</header>
<main id="main" class="page-shell">{alert}{body}</main>
<footer class="site-footer"><p>{e(APP['site_title'])}</p><p>Built with accessible, dependency-free web technology. Contact and account data stay in the configured local database.</p><p><a href="/contact">Contact</a> · <a href="/">Home</a></p></footer>
</body>
</html>'''
    return html.encode("utf-8")
