"""README, license, attribution, and product-manifest generator."""
from __future__ import annotations

import json
from typing import Any, Mapping


GENERATOR_VERSION = "1.0.0"


def generate_documentation_files(config: Mapping[str, Any]) -> dict[str, bytes]:
    title = str(config["site_title"])
    template = str(config["template_name"])
    features = config.get("features", [])
    feature_text = "\n".join(f"- **{item['name']}** — {item['description']}" for item in features)
    if not feature_text:
        feature_text = "- Accessible pages and validated forms based on the approved product specification."
    auth_text = (
        "Authentication is enabled. Public sign-up is **off by default**; create the first administrator with the hidden-password CLI prompt."
        if config["auth_enabled"]
        else "This informational website has no user-account or password endpoints."
    )
    record_text = ", ".join(config.get("record_kinds", [])) or "contact submissions only"
    account_setup = (
        f'''For a private template, bootstrap an administrator (no default credentials are created):

```sh
python app.py create-admin admin@example.test
```

The password is requested through a hidden prompt. To provision a non-admin account or a template role such as instructor, use the operator-only command:

```sh
python app.py create-user learner@example.test --role {config['default_role']}
```

'''
        if config["auth_enabled"]
        else "This template does not create accounts and has no administrator bootstrap command.\n\n"
    )
    readme = f'''# {title}

A runnable {template.lower()} generated from an approved product specification. This is a working application scaffold: routes, forms, API handlers, database migrations, validation, role checks (where applicable), and tests are included.

## Supported stack

- {config['technology']['selected']['runtime']}
- {config['technology']['selected']['frontend']}
- {config['technology']['selected']['backend']}
- {config['technology']['selected']['database']}
- No third-party runtime dependencies. Python 3.11 or later is required.

Requested framework/database recommendations are recorded in `product-manifest.json`. Unsupported choices are not downloaded or executed; this generated project uses only the supported stack above.

## Quick start

```sh
python3 --version
python3 -m venv .venv
. .venv/bin/activate
python -m unittest discover -s tests -v
python app.py serve
```

Open <http://127.0.0.1:8000/>. The bundled server binds to loopback by default and is for local development only. Copy `.env.example` and export the selected values into your shell; the application does not load `.env` files implicitly. The default database is `./data/application.sqlite3`; private database and WAL files are excluded from Git.

To compile all Python modules before a release:

```sh
python -m compileall -q app.py app tests
```

## Authentication and roles

{auth_text}

{account_setup}Passwords are stored using PBKDF2-HMAC-SHA256 with a per-user random salt. Sessions are random, server-side, hashed in the database, and protected by HttpOnly/SameSite cookies and CSRF tokens. Public registration is disabled until `ALLOW_SIGNUP=true` is deliberately configured. Role checks are enforced in the server/API, not only in the UI.

## Application behavior

{feature_text}

Template-specific record kinds: `{record_text}`. Contact submissions are saved locally for the site operator; the application does not send email by default. Generated pages include a local catalog/workspace experience and accessible loading, success, error, empty, and 404 states.

## Database and migrations

SQLite migrations are in `app/migrations/`. The application applies versioned SQL migrations on startup and enforces foreign keys, bounded fields, and parameterized queries. Set `DATABASE_PATH` to a private writable location before launch when the default project-local path is not appropriate. Back up the database before upgrades and test restores before production use.

## Configuration and production

`.env.example` contains names and safe local defaults, never live secrets. Public registration, external email, payment processing, and payment collection are not configured. E-commerce/cart and plan pages are local workflow examples only; **no card fields, checkout endpoint, subscription charge, or payment credentials are generated**.

`python app.py serve` uses Python's development-only `wsgiref` server and refuses to start with `APP_ENV=production`. For production, deploy the `app.server:application` WSGI callable behind a maintained WSGI server and TLS-terminating reverse proxy; set `APP_ENV=production`, `COOKIE_SECURE=true`, `ALLOW_SIGNUP=false`, use a private durable database path, configure backups, and review the security checklist. This scaffold is not a production certification.

## Build, tests, and releases

- Build/compile: `python -m compileall -q app.py app tests`
- Tests: `python -m unittest discover -s tests -v`
- Project metadata: `pyproject.toml`
- Dependency manifest: `requirements.txt`
- Dependency lock: `requirements.lock` (no third-party dependencies; Python standard library only)
- Product manifest and selected technology profile: `product-manifest.json`

## License and attribution

See `LICENSE` and `ATTRIBUTION.md`. No third-party JavaScript, images, fonts, or runtime packages are bundled. Review and replace this license before distributing the project if your organization requires different terms.
'''
    license_text = f'''Copyright (c) 2026, the operator deploying {title}.
All rights reserved.

This generated project is provided for use by its operator. No rights are granted to third-party marks, names, or content supplied through the product specification. The operator is responsible for reviewing and replacing these terms before redistribution.
'''
    attribution = '''# Attribution and third-party notices

The generated application contains no third-party runtime packages, remote fonts, stock photography, or external JavaScript libraries. Its server runtime uses the Python standard library. The generated layout and component source is part of the Ai-earn application generator. Product names, descriptions, and feature text are data from the approved specification and must be reviewed by the operator.

If you add dependencies, images, fonts, or copied code, record their source, version, license, and required notices here before distribution.
'''
    manifest = {
        "manifest_version": 1,
        "generator": "Ai-earn Website and SaaS Generator",
        "generator_version": GENERATOR_VERSION,
        "application_name": title,
        "template_id": config["id"],
        "template_name": template,
        "technology": config["technology"],
        "auth_enabled": bool(config["auth_enabled"]),
        "default_role": config["default_role"],
        "roles": config["roles"],
        "routes": [{"path": page["path"], "label": page["label"], "roles": page.get("roles", [])} for page in config["pages"]],
        "record_kinds": config.get("record_kinds", []),
        "security_defaults": {
            "signup_enabled_by_default": False,
            "payment_processing": False,
            "card_data_collection": False,
            "csrf_protection": True,
            "role_checks_server_side": bool(config["auth_enabled"]),
            "loopback_bind_default": True,
        },
        "build_command": "python -m compileall -q app.py app tests",
        "test_command": "python -m unittest discover -s tests -v",
        "runtime_dependencies": [],
        "external_assets": [],
    }
    return {
        "README.md": readme.encode("utf-8"),
        "LICENSE": license_text.encode("utf-8"),
        "ATTRIBUTION.md": attribution.encode("utf-8"),
        "product-manifest.json": (json.dumps(manifest, ensure_ascii=True, sort_keys=True, indent=2) + "\n").encode("utf-8"),
    }
