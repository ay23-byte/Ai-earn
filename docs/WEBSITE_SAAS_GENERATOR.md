# Website and SaaS application generator

The application generator converts approved product-specification data into a runnable, self-contained Python/SQLite project. It is a project generator, not an HTML screenshot or static landing-page stub.

## Supported application templates

- `business_website`
- `professional_portfolio`
- `saas_landing_page`
- `admin_dashboard`
- `online_course_platform`
- `ecommerce_storefront`
- `customer_portal`
- `subscription_saas`

Template selection first honors an exact allow-listed `template_id` when one is supplied; otherwise it uses the product category and approved specification text. Unsupported template IDs are not interpreted as code and cannot create arbitrary files or dependencies. Framework recommendations are recorded in the project manifest, but only the supported profile is generated.

## Supported profile

Generated projects use Python 3.11+ standard-library WSGI, semantic HTML, responsive CSS, browser JavaScript without third-party libraries, and SQLite with versioned SQL migrations. This intentionally narrow stack can be built and tested offline. No external package installation or dependency resolution occurs during generation.

The output includes modular frontend, API, authentication/session, database, configuration, UI component, documentation, and test files. The project ZIP is deterministic, bounded, reopened and integrity-checked before it is returned.

## Factory integration

A website project is built only from the exact current product-specification revision approved by its owner. `ProductFactory` verifies the revision/hash and retains the existing authorization and job lifecycle controls. The approved product name, description, category, customer segments, features, roles, journeys, and supported technology hints are passed to the allow-listed selector as data. Product text is escaped or rendered with safe DOM APIs; it is never executed as source code.

The generated project is stored as the `website_app/` folder within the factory ZIP. Extract the ZIP and then:

```sh
cd website_app
python3 -m venv .venv
. .venv/bin/activate
python -m unittest discover -s tests -v
python app.py serve
```

For authentication-enabled templates, public registration is off by default. Create the initial administrator through `python app.py create-admin admin@example.test`, which requests the password through a hidden local prompt. The e-commerce template provides a catalog and owner-scoped cart records only; it never collects payment-card data or processes charges. Subscription plans are local preferences only. No payment provider or email integration is configured.

## Runtime safeguards and limitations

- PBKDF2-HMAC-SHA256 password hashes use per-account random salts. Session tokens are random, server-side, hashed, expiring, and issued through HttpOnly/SameSite cookies. Mutations require CSRF validation.
- Public signup is disabled by default; signup can only assign the template's normal member role. Role checks are enforced on the server and API, including admin-only routes.
- Database values are stored using parameterized SQL, and displayed user-provided data is escaped. API payloads have size/field limits, validation, stable errors, and security response headers.
- Local contact submissions are stored in the configured SQLite database; no external email is sent. Catalog data and example records are explicitly marked as samples.
- `python app.py serve` runs Python's development-only `wsgiref` server and refuses `APP_ENV=production`. Production deployment requires a maintained WSGI server, TLS, durable private storage, backups, monitoring, and an operator security review. The generated code is a starter, not a production certification.
- Generated applications have no third-party runtime dependencies, remote fonts, images, or JavaScript. The project includes a private-by-default environment example, dependency manifest, no-dependency lock note, product manifest, README, license, attribution notes, migrations, and automated behavior tests.

## Verification

Run focused generator tests with:

```sh
python -m unittest discover -s tests -p 'test_app_generator.py' -v
```

They build all eight templates, verify the factory packaging integration, compile projects, run generated tests, launch generated servers, and check HTTP health/page/static-asset responses. Product-specification and existing factory regression suites should also pass.

Factory QA, the non-executing data-only website preview, owner-review evidence, exact-diff repair, and publication gates are described in [Product QA, Preview, and Publication Gates](PRODUCT_QA.md). The dashboard preview is not the generated app or a live deployment.
