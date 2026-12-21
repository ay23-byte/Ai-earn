"""Authenticated workspace HTTP facade over existing owner-scoped domain services."""
from __future__ import annotations
import secrets
from typing import Any
from urllib.parse import parse_qs
from .agent_orchestrator import AgentOrchestrator
from .communications import Communications
from .connectors.drive import DriveConnector
from .connectors.github import GitHubConnector
from .connectors.gmail import GmailConnector
from .crm import ActivityTimeline, CustomerNotes, CustomerProjects, CustomerRequirements
from .customers import Customers
from .deployment_engine import DeploymentEngine
from .finance import (
    ChargebackRecords,
    ExpenseRecords,
    FeeRecords,
    FinancialReports,
    FxDifferences,
    PaymentRecords,
    RefundRecords,
)
from .followups import Followups
from .invoices import Invoices
from .ledger import Ledger
from .marketplace_engine import MarketplaceEngine
from .onboarding import OnboardingChecklist
from .opportunities import Opportunities
from .opportunity_agent import OpportunityAgent
from .opportunity_intel import OpportunityIntelService
from .order_drafts import OrderDrafts
from .generation.errors import ERROR_STATUS as GENERATION_ERROR_STATUS
from .generation.errors import generation_error_status
from .generation.inspection import GenerationNotFound
from .product_factory import ProductFactory
from .product_lifecycle import (
    ProductLifecycleError,
    ProductLifecycleNotFound,
    ProductLifecycleService,
    ProductLifecycleValidationError,
)
from .product_research import ProductResearchEngine
from .product_specifications import ProductSpecificationEngine
from .product_workspace import ProductDocumentation, ProductIdeas
from .products import Products
from .project_tasks import ProjectTasks
from .reporting_reconciliation import ReportingReconciliation
from .revenue_analytics import RevenueAnalytics
from .service_workspace import PortfolioPresentation, Proposals, ServiceEditor, ServiceTemplates
from .services import Services
from .settlement_reconciliation import SettlementReconciliation
from .state_audit import StateAudit
from .state_storage import LATEST_SCHEMA_VERSION
from .storage.artifact_store import ArtifactStore
from .storage.backend import schema_version as _schema_version


class WorkspaceAPIError(Exception):
    """A safe client-facing workspace API error."""


class WorkspaceAPI:
    def __init__(
        self,
        auth,
        state,
        *,
        artifact_store: ArtifactStore | None = None,
        generation_provider: object | None = None,
        enable_preview: bool = True,
    ):
        self._auth = auth
        self._state = state
        self._artifact_store = artifact_store
        # Injected, never discovered: which AI provider serves this workspace is a
        # deployment decision, and a workspace with none must refuse generation
        # (409 generation_provider_unavailable) rather than silently pick one.
        self._generation_provider = generation_provider
        # The supervisor is created on first preview request so no reaper thread or
        # sandbox machinery exists for workspaces that never preview anything.
        self._preview_supervisor: object | None = None
        self._enable_preview = enable_preview
        self.opportunities = Opportunities(auth, state)
        self.services = Services(auth, state)
        self.service_editor = ServiceEditor(auth, state)
        self.proposals = Proposals(auth, state)
        self.customers = Customers(auth, state)
        self.customer_projects = CustomerProjects(auth, state)
        self.customer_notes = CustomerNotes(auth, state)
        self.customer_requirements = CustomerRequirements(auth, state)
        self.customer_timeline = ActivityTimeline(auth, state)
        self.service_templates = ServiceTemplates()
        self.portfolio = PortfolioPresentation(auth, state)
        self.products = Products(auth, state)
        self.product_ideas = ProductIdeas(auth, state)
        self.product_docs = ProductDocumentation(auth, state)
        self.tasks = ProjectTasks(auth, state)
        self.followups = Followups(auth, state)
        self.communications = Communications(auth, state)
        self.orders = OrderDrafts(auth, state)
        self.invoices = Invoices(auth, state)
        self.payments = PaymentRecords(auth, state)
        self.refunds = RefundRecords(auth, state)
        self.fees = FeeRecords(auth, state)
        self.expenses = ExpenseRecords(auth, state)
        self.chargebacks = ChargebackRecords(auth, state)
        self.fx_differences = FxDifferences(auth, state)
        self.financial_reports = FinancialReports(auth, state)
        self.ledger = Ledger(auth, state)
        self.onboarding = OnboardingChecklist(auth, state)
        self.audit = StateAudit(auth, state)
        self.analytics = RevenueAnalytics(auth, state)
        self.intel = OpportunityIntelService(auth, state)
        self.opp_agent = OpportunityAgent(auth, state)
        self.product_research = ProductResearchEngine(auth, state)
        self.product_factory = ProductFactory(auth, state, artifact_store=artifact_store)
        self.product_specifications = ProductSpecificationEngine(
            auth,
            state,
            research_engine=self.product_research,
            product_factory=self.product_factory,
        )
        # Install the deterministic fit evaluator. Without this the engine has no
        # fit source and every acknowledgment is reported unavailable rather than
        # being checked.
        self.product_specifications.set_fit_evaluator_from_module()
        self.product_lifecycle = ProductLifecycleService(
            auth,
            state,
            ideas=self.product_ideas,
            products=self.products,
            specifications=self.product_specifications,
            factory=self.product_factory,
            artifact_store=self.artifact_store,
            generation_routes=lambda: self.generation_routes,
        )
        self.marketplace = MarketplaceEngine(auth, state, artifact_store=artifact_store)
        self.deployments = DeploymentEngine(
            auth,
            state,
            marketplace=self.marketplace,
            artifact_store=self.marketplace._artifact_store,
        )
        self.orchestrator = AgentOrchestrator(auth, state)
        self.reconciliation = ReportingReconciliation(auth, state)
        self.settlement = SettlementReconciliation(auth, state)

    def _resource_services(self) -> dict[str, Any]:
        candidates = {
            "opportunities": getattr(self, "opportunities", None),
            "services": getattr(self, "services", None),
            "proposals": getattr(self, "proposals", None),
            "customers": getattr(self, "customers", None),
            "products": getattr(self, "products", None),
            "product-ideas": getattr(self, "product_ideas", None),
            "tasks": getattr(self, "tasks", None),
            "followups": getattr(self, "followups", None),
            "communications": getattr(self, "communications", None),
            "orders": getattr(self, "orders", None),
            "invoices": getattr(self, "invoices", None),
            "payments": getattr(self, "payments", None),
            "refunds": getattr(self, "refunds", None),
            "fees": getattr(self, "fees", None),
            "expenses": getattr(self, "expenses", None),
            "chargebacks": getattr(self, "chargebacks", None),
            "fx-differences": getattr(self, "fx_differences", None),
            "ledger": getattr(self, "ledger", None),
        }
        return {k: v for k, v in candidates.items() if v is not None}

    @property
    def artifact_store(self) -> ArtifactStore | None:
        """The store the factory already resolved, or the injected one."""
        if self._artifact_store is not None:
            return self._artifact_store
        return getattr(self.product_factory, "_artifact_store", None)

    @property
    def preview_supervisor(self):
        """Lazily-created sandbox supervisor, or ``None`` when preview is disabled.

        A workspace constructed with ``enable_preview=False`` reports preview as
        unavailable (503) -- the same explicit refusal as a host that cannot
        isolate -- instead of serving the project from this process (FR-020).
        """
        if not self._enable_preview:
            return None
        if self._preview_supervisor is None:
            from .generation.preview import PreviewSupervisor

            self._preview_supervisor = PreviewSupervisor()
        return self._preview_supervisor

    @property
    def generation_routes(self):
        routes = getattr(self, "_generation_routes", None)
        if routes is None:
            from .generation.routes import GenerationRoutes

            routes = GenerationRoutes(api=self)
            self._generation_routes = routes
        return routes

    @staticmethod
    def _key(payload: dict, operation_key: str | None) -> str:
        key = operation_key or payload.get("operation_key") or secrets.token_urlsafe(24)
        if not isinstance(key, str) or not 8 <= len(key) <= 128:
            raise WorkspaceAPIError("A valid idempotency key is required.")
        return key

    @staticmethod
    def _only(payload: dict, allowed: set[str]) -> dict:
        if set(payload) - allowed - {"operation_key"}:
            raise WorkspaceAPIError("Request contains unsupported fields.")
        return {k: v for k, v in payload.items() if k in allowed}

    @staticmethod
    def _page(query: dict[str, list[str]]) -> dict:
        result: dict[str, Any] = {}
        if "after_id" in query:
            result["after_id"] = query["after_id"][0]
        if "limit" in query:
            try:
                result["limit"] = int(query["limit"][0])
            except (TypeError, ValueError) as exc:
                raise WorkspaceAPIError("Invalid page size.") from exc
        if "status" in query:
            result["status"] = query["status"][0]
        return result

    @staticmethod
    def _int_param(query: dict[str, list[str]], name: str, default: int) -> int:
        if name not in query:
            return default
        try:
            return int(query[name][0])
        except (TypeError, ValueError) as exc:
            raise WorkspaceAPIError(f"Invalid {name}.") from exc

    @staticmethod
    def _bool_value(values: dict, name: str, default: bool) -> bool:
        """Accept JSON booleans only; strings such as \"false\" must not become truthy."""
        value = values.get(name, default)
        if type(value) is not bool:
            raise WorkspaceAPIError(f"{name} must be a boolean.")
        return value

    def invoice_pdf(self, token: str, invoice_id: str) -> tuple[int, bytes | dict, str]:
        """Return (status, pdf_bytes_or_error_dict, safe_filename)."""
        try:
            record = self.invoices.get(token, invoice_id)
            pdf_bytes = self.invoices.pdf_stub(token, invoice_id)
            raw_number = str(record.get("invoice_number") or invoice_id)
            safe_name = "".join(c for c in raw_number if c.isalnum() or c in "-_") or "invoice"
            return 200, pdf_bytes, f"{safe_name}.pdf"
        except Exception as exc:
            if type(exc).__name__ == "AccessDenied":
                return 404, self._error("not_found", "Record not found."), ""
            if type(exc).__name__ == "InvoiceError":
                return 400, self._error("domain_validation", str(exc)), ""
            return 503, self._error("workspace_unavailable", "Invoice PDF is temporarily unavailable."), ""

    def customers_csv(self, token: str) -> tuple[int, bytes | dict]:
        """Return (status, csv_bytes_or_error_dict) for authenticated owner's customers."""
        try:
            csv_text = self.customers.export_csv(token)
            return 200, csv_text.encode("utf-8")
        except Exception as exc:
            if type(exc).__name__ == "AccessDenied":
                return 404, self._error("not_found", "Record not found.")
            if type(exc).__name__ == "CustomerError":
                return 400, self._error("domain_validation", str(exc))
            return 503, self._error("workspace_unavailable", "Customer CSV export is temporarily unavailable.")

    def analytics_csv(self, token: str, *, from_ts: int = 0, to_ts: int = 4_102_444_800) -> tuple[int, bytes | dict]:
        """Return (status, csv_bytes_or_error_dict) for authenticated owner's revenue analytics."""
        try:
            analytics = getattr(self, "analytics", None)
            if analytics is None:
                return 503, self._error("workspace_unavailable", "Analytics export is unavailable.")
            csv_text = analytics.export_report(token, from_ts=from_ts, to_ts=to_ts, fmt="csv")
            return 200, csv_text.encode("utf-8")
        except Exception as exc:
            if type(exc).__name__ == "AccessDenied":
                return 404, self._error("not_found", "Record not found.")
            if type(exc).__name__ in {"RevenueAnalyticsError", "AnalyticsError"}:
                return 400, self._error("domain_validation", str(exc))
            return 503, self._error("workspace_unavailable", "Analytics CSV export is temporarily unavailable.")

    def factory_package_zip(self, token: str, job_id: str) -> tuple[int, bytes | dict, str]:
        """Return (status, zip_bytes_or_error_dict, safe_filename) for a generated product job."""
        try:
            factory = getattr(self, "product_factory", None)
            if factory is None:
                return 503, self._error("workspace_unavailable", "Product factory is unavailable."), ""
            data, filename = factory.read_package_bytes(token, job_id)
            safe_name = "".join(c for c in filename if c.isalnum() or c in "-_.") or "deliverable.zip"
            return 200, data, safe_name
        except Exception as exc:
            if type(exc).__name__ == "AccessDenied":
                return 404, self._error("not_found", "Record not found."), ""
            if type(exc).__name__ in {"ProductFactoryError", "ArtifactStoreError"}:
                return 400, self._error("domain_validation", str(exc)), ""
            return 503, self._error("workspace_unavailable", "Package download is temporarily unavailable."), ""

    def deployment_export_zip(self, token: str, release_id: str) -> tuple[int, bytes | dict, str]:
        """Return an owner-authorized manual deployment export archive."""
        try:
            data, filename = self.deployments.download_export(token, release_id)
            return 200, data, filename
        except Exception as exc:
            if type(exc).__name__ == "AccessDenied":
                return 404, self._error("not_found", "Record not found."), ""
            if type(exc).__name__ in {"DeploymentError", "ArtifactStoreError"}:
                return 400, self._error("domain_validation", str(exc)), ""
            return 503, self._error("workspace_unavailable", "Deployment export is temporarily unavailable."), ""

    def factory_package_download_url(
        self, token: str, job_id: str, *, expires_in: int = 300
    ) -> tuple[int, dict]:
        """Return a short-lived presigned GET URL when backed by S3ArtifactStore."""
        try:
            factory = getattr(self, "product_factory", None)
            if factory is None:
                return 503, self._error("workspace_unavailable", "Product factory is unavailable.")
            verification = factory.verify_package(token, job_id)
            job = factory.get_job(token, job_id)
            package_ref = str(job.get("package_path") or "")
            if not package_ref:
                return 400, self._error("domain_validation", "Package artifact is not built yet.")
            qa_report = job.get("qa_report") if isinstance(job.get("qa_report"), dict) else {}
            recorded_sha = qa_report.get("package_sha256")
            if recorded_sha and recorded_sha != verification.get("package_sha256"):
                return 400, self._error("domain_validation", "Package SHA-256 changed while preparing the verified download.")
            store = getattr(factory, "_artifact_store", None)
            presigner = getattr(store, "presigned_get_url", None)
            if store is None or not callable(presigner):
                return 400, self._error("presign_unsupported", "Active artifact store does not issue presigned URLs.")
            owner_id = str(self._auth.profile(token)["id"])
            url = presigner(owner_id, package_ref, expires_in=expires_in)
            return 200, {
                "ok": True,
                "data": {
                    "download_url": url,
                    "expires_in": expires_in,
                    "filename": store.display_name(package_ref),
                },
                "error": None,
            }
        except Exception as exc:
            if type(exc).__name__ == "AccessDenied":
                return 404, self._error("not_found", "Record not found.")
            if type(exc).__name__ in {"ProductFactoryError", "ArtifactStoreError"}:
                return 400, self._error("domain_validation", str(exc))
            return 503, self._error("workspace_unavailable", "Presigned download is temporarily unavailable.")

    @staticmethod
    def _sandbox_connector(kind: str):
        # Deterministic local sandbox connector (no live external network calls).
        stub_key = "earnos-local-sandbox-connector-key-32bytes"
        if kind == "gmail":
            return GmailConnector(api_key=stub_key)
        if kind == "drive":
            return DriveConnector(api_key=stub_key)
        if kind == "github":
            return GitHubConnector(api_key=stub_key)
        raise WorkspaceAPIError("Connector is not supported.")

    def dispatch(
        self,
        method: str,
        path: str,
        token: str,
        payload: dict | None = None,
        query: str = "",
        operation_key: str | None = None,
    ) -> tuple[int, dict]:
        parts = [part for part in path.split("/") if part]
        if len(parts) < 4 or parts[:3] != ["api", "v1", "workspace"]:
            return 404, self._error("not_found", "Workspace route not found.")
        resource = parts[3]
        payload = payload or {}
        if not isinstance(payload, dict):
            return 400, self._error("invalid_request", "A JSON object is required.")
        params = parse_qs(query, keep_blank_values=False)
        ident = parts[4] if len(parts) >= 5 else None
        try:
            key = self._key(payload, operation_key) if method in {"POST", "PATCH", "DELETE"} else ""

            if resource in {"onboarding", "audit", "analytics", "diagnostics"} and (method != "GET" or len(parts) != 4):
                return 405, self._error("method_not_allowed", f"{resource} is read-only.")

            if resource == "onboarding" and method == "GET" and len(parts) == 4:
                onboarding = getattr(self, "onboarding", None)
                if onboarding is None:
                    raise WorkspaceAPIError("Onboarding is unavailable.")
                return 200, self._ok(onboarding.get(token))

            if resource == "audit" and method == "GET" and len(parts) == 4:
                audit = getattr(self, "audit", None)
                if audit is None:
                    raise WorkspaceAPIError("Audit log is unavailable.")
                after_seq = self._int_param(params, "after_sequence", 0)
                limit = self._int_param(params, "limit", 50)
                rows = audit.list_owner_events(token, after_sequence=after_seq, limit=limit)
                return 200, self._ok({
                    "items": rows,
                    "count": len(rows),
                    "next_sequence": rows[-1]["sequence"] if len(rows) == limit else None,
                })

            if resource == "analytics" and method == "GET" and len(parts) == 4:
                analytics = getattr(self, "analytics", None)
                if analytics is None:
                    raise WorkspaceAPIError("Analytics is unavailable.")
                from_ts = self._int_param(params, "from_ts", 0)
                to_ts = self._int_param(params, "to_ts", 4_102_444_800)
                return 200, self._ok({"revenue_analytics": analytics.dashboard(token, from_ts=from_ts, to_ts=to_ts)})

            if resource == "diagnostics" and method == "GET" and len(parts) == 4:
                state = getattr(self, "_state", None)
                auth = getattr(self, "_auth", None)
                if state is None or auth is None:
                    raise WorkspaceAPIError("Diagnostics unavailable.")
                auth.profile(token)
                with state.transaction() as conn:
                    schema_version = _schema_version(conn)
                return 200, self._ok({
                    "schema_version": schema_version,
                    "latest_schema_version": LATEST_SCHEMA_VERSION,
                    "live_payments_blocked": True,
                    "loopback_only": True,
                    "read_only_boundaries": True,
                })

            if resource == "portfolio":
                if method != "GET" or len(parts) != 4:
                    return 405, self._error("method_not_allowed", "portfolio is read-only.")
                portfolio = getattr(self, "portfolio", None)
                if portfolio is None:
                    raise WorkspaceAPIError("Portfolio is unavailable.")
                service_id = params["service_id"][0] if "service_id" in params else None
                return 200, self._ok(portfolio.render(token, service_id=service_id))

            if resource == "products" and len(parts) == 6 and parts[5] in {"docs", "ai-docs"}:
                product_id = parts[4]
                docs = getattr(self, "product_docs", None)
                if docs is None:
                    raise WorkspaceAPIError("Product docs are unavailable.")
                if parts[5] == "docs" and method == "GET":
                    rows = docs.list(token, product_id)
                    return 200, self._ok({"items": rows, "count": len(rows)})
                if parts[5] == "ai-docs" and method == "POST":
                    values = self._only(payload, {"prompt"})
                    did = docs.generate_ai_draft(
                        token, product_id, operation_key=key, prompt=values.get("prompt") or None
                    )
                    return 201, self._ok({"id": did, "doc": docs.get(token, did)})
                return 405, self._error("method_not_allowed", "Product docs method is not supported.")

            if resource == "service-templates":
                templates = getattr(self, "service_templates", None) or ServiceTemplates()
                if method == "GET" and len(parts) == 4:
                    items = []
                    for tid in templates.list_templates():
                        tpl = templates.get_template(tid)
                        tpl["id"] = tid
                        items.append(tpl)
                    return 200, self._ok({"items": items, "count": len(items)})
                if method == "POST" and len(parts) == 6 and parts[5] == "create":
                    values = self._only(payload, {"title", "price_paise"})
                    sid = templates.create_service_from_template(
                        self._auth, self._state, token, parts[4], operation_key=key, **values
                    )
                    return 201, self._ok({"id": sid, "template_id": parts[4]})
                return 405, self._error("method_not_allowed", "Service template route is not supported.")

            if resource == "proposals" and len(parts) == 5 and parts[4] == "ai-draft":
                if method != "POST":
                    return 405, self._error("method_not_allowed", "Proposal AI draft requires POST.")
                values = self._only(payload, {"service_id", "customer_id", "prompt"})
                if not isinstance(values.get("service_id"), str) or not values["service_id"]:
                    raise WorkspaceAPIError("service_id is required.")
                pid = self.proposals.generate_ai_draft(
                    token,
                    values["service_id"],
                    operation_key=key,
                    customer_id=values.get("customer_id") or None,
                    prompt=values.get("prompt") or None,
                )
                return 201, self._ok({"id": pid, "ai_generated": True})

            if resource == "connectors":
                auth = getattr(self, "_auth", None)
                if auth is not None:
                    auth.profile(token)
                if method == "GET" and len(parts) == 4:
                    return 200, self._ok({
                        "items": [
                            {"id": "gmail", "name": "Gmail Leads", "mode": "sandbox", "scopes": ["gmail.readonly"], "status": "ready"},
                            {"id": "drive", "name": "Google Drive Briefs", "mode": "sandbox", "scopes": ["drive.readonly"], "status": "ready"},
                            {"id": "github", "name": "GitHub Issues", "mode": "sandbox", "scopes": ["public_repo"], "status": "ready"},
                        ],
                        "count": 3,
                    })
                if method == "POST" and len(parts) == 6 and parts[5] in {"preview", "import"}:
                    kind = parts[4].lower()
                    values = self._only(payload, {"limit"})
                    limit = values.get("limit", 5)
                    if type(limit) is not int or not 1 <= limit <= 20:
                        raise WorkspaceAPIError("limit must be an integer 1..20.")
                    conn_stub = self._sandbox_connector(kind)
                    conn_stub.validate_config()
                    if parts[5] == "preview":
                        items = conn_stub.fetch(limit=limit)
                        return 200, self._ok({"connector": kind, "mode": "sandbox", "items": items, "count": len(items)})
                    prefix = "conn_" + kind + "_" + key[:24]
                    ids = self.opportunities.import_from_connector(token, conn_stub, limit=limit, operation_key_prefix=prefix)
                    return 201, self._ok({"connector": kind, "imported_ids": ids, "count": len(ids)})
                return 405, self._error("method_not_allowed", "Connector route is not supported.")

            if resource == "customers" and len(parts) == 5 and parts[4] == "import":
                if method != "POST":
                    return 405, self._error("method_not_allowed", "Customer CSV import requires POST.")
                values = self._only(payload, {"csv_text"})
                if not isinstance(values.get("csv_text"), str) or not values["csv_text"].strip():
                    raise WorkspaceAPIError("csv_text is required.")
                res = self.customers.import_csv(token, values["csv_text"], operation_key_prefix="webcsv_" + key[:24])
                return 201, self._ok({"created": res.get("created", []), "count": len(res.get("created", []))})

            if resource == "customers" and len(parts) == 6 and parts[5] == "timeline":
                if method != "GET":
                    return 405, self._error("method_not_allowed", "Customer timeline is read-only.")
                timeline = getattr(self, "customer_timeline", None)
                if timeline is None:
                    raise WorkspaceAPIError("Customer timeline is unavailable.")
                limit = self._int_param(params, "limit", 100)
                rows = timeline.get(token, parts[4], limit=limit)
                return 200, self._ok({"items": rows, "count": len(rows)})

            if resource == "customers" and len(parts) == 6 and parts[5] in {"notes", "requirements"}:
                customer_id = parts[4]
                field = "note" if parts[5] == "notes" else "requirement"
                service = self.customer_notes if field == "note" else self.customer_requirements
                if method == "GET":
                    rows = service.list(token, customer_id)
                    return 200, self._ok({"items": rows, "count": len(rows)})
                if method == "POST":
                    values = self._only(payload, {field})
                    if set(values) != {field}:
                        raise WorkspaceAPIError(field + " is required.")
                    return 201, self._ok({"id": service.add(token, customer_id, values[field], operation_key=key)})
                return 405, self._error("method_not_allowed", "Client detail method is not supported.")

            if resource == "projects":
                if method == "GET" and len(parts) == 4:
                    page = self._page(params)
                    rows = self.customer_projects.list_all(token, **page)
                    return 200, self._ok({
                        "items": rows,
                        "count": len(rows),
                        "next_cursor": rows[-1]["id"] if len(rows) == page.get("limit", 20) else None,
                    })
                if method == "POST" and len(parts) == 4:
                    values = self._only(payload, {"customer_id", "title", "description", "priority", "deadline_at", "estimated_duration_seconds"})
                    if not isinstance(values.get("customer_id"), str) or not values["customer_id"]:
                        raise WorkspaceAPIError("customer_id is required.")
                    if not isinstance(values.get("title"), str) or not values["title"].strip():
                        raise WorkspaceAPIError("title is required.")
                    self.customers.get(token, values["customer_id"])
                    import hashlib
                    suffix = hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]
                    task_id = self.tasks.create(
                        token,
                        values["title"],
                        description=values.get("description", ""),
                        priority=values.get("priority", 5),
                        deadline_at=values.get("deadline_at", 0),
                        estimated_duration_seconds=values.get("estimated_duration_seconds", 0),
                        operation_key="p3-task-" + suffix,
                    )
                    link_id = self.customer_projects.link(
                        token, values["customer_id"], task_id, operation_key="p3-link-" + suffix
                    )
                    return 201, self._ok({"id": task_id, "task_id": task_id, "link_id": link_id})
                if method == "POST" and len(parts) == 7 and parts[5] == "actions":
                    return 200, self._ok({"id": self._project_action(parts[6], token, ident or "", payload, key), "action": parts[6]})
                return 405, self._error("method_not_allowed", "Project route is not supported.")

            if resource == "intel":
                intel = getattr(self, "intel", None)
                if intel is None:
                    raise WorkspaceAPIError("Opportunity intelligence is unavailable.")
                if len(parts) == 5 and parts[4] == "profile":
                    if method == "GET":
                        return 200, self._ok({"profile": intel.get_profile(token)})
                    if method == "POST":
                        values = self._only(payload, {"skills", "preferred_categories", "min_budget_paise", "max_hours_per_week", "bio", "headline", "hourly_rate_paise"})
                        skills = values.get("skills") if "skills" in values else []
                        bio = values.get("bio") if "bio" in values else values.get("headline", "")
                        min_budget = values.get("min_budget_paise") if "min_budget_paise" in values else values.get("hourly_rate_paise", 0)
                        prof = intel.update_profile(
                            token,
                            skills=skills,
                            preferred_categories=values.get("preferred_categories"),
                            min_budget_paise=min_budget,
                            max_hours_per_week=values.get("max_hours_per_week", 20),
                            bio=bio,
                        )
                        return 200, self._ok({"profile": prof})
                if len(parts) == 5 and parts[4] == "sources":
                    if method == "GET":
                        return 200, self._ok({"items": intel.list_sources(token)})
                    if method == "POST":
                        values = self._only(payload, {"source_id", "source_kind", "adapter_kind", "source_name", "config", "categories", "schedule_minutes"})
                        skind = values.get("source_kind") or values.get("adapter_kind")
                        sname = values.get("source_name")
                        if not skind or not sname:
                            raise WorkspaceAPIError("source_kind and source_name are required.")
                        cfg = dict(values.get("config") or {})
                        if skind == "rss_feed" and "feed_url" not in cfg and "url" in cfg:
                            cfg["feed_url"] = cfg.pop("url")
                        if skind == "github_public" and "query" not in cfg and "repo" in cfg:
                            cfg["query"] = f"repo:{cfg['repo']} is:issue is:open"
                        sid = values.get("source_id") or ("".join(c if c.isalnum() or c in "-_" else "-" for c in sname.lower()).strip("-")[:48] or skind)
                        src = intel.register_source(
                            token,
                            source_id=sid,
                            source_name=sname,
                            source_kind=skind,
                            config=cfg,
                            categories=values.get("categories"),
                            schedule_minutes=values.get("schedule_minutes", 60),
                        )
                        return 201, self._ok({"source": src, "id": src["id"]})
                if len(parts) == 6 and parts[4] == "sources" and parts[5] == "run-due" and method == "POST":
                    values = self._only(payload, {"limit_per_source"})
                    return 200, self._ok({"runs": intel.run_due_syncs(token, limit_per_source=values.get("limit_per_source", 15))})
                if len(parts) == 7 and parts[4] == "sources" and method == "POST":
                    src_id, act = parts[5], parts[6]
                    if act == "sync":
                        values = self._only(payload, {"limit"})
                        return 200, self._ok(intel.sync_source(token, src_id, limit=values.get("limit", 15)))
                    if act in {"pause", "resume", "revoke"}:
                        return 200, self._ok({"source": intel.set_source_state(token, src_id, act)})
                if len(parts) == 5 and parts[4] == "radar" and method == "GET":
                    limit = self._int_param(params, "limit", 30)
                    return 200, self._ok({"items": intel.rank_radar(token, limit=limit)})
                if len(parts) == 5 and parts[4] == "import-url" and method == "POST":
                    values = self._only(
                        payload,
                        {"title", "source_url", "budget_paise", "deadline_at", "risk_level", "skill_tags", "allow_title_duplicate"},
                    )
                    if not values.get("title") or not values.get("source_url"):
                        raise WorkspaceAPIError("title and source_url are required.")
                    res = intel.import_manual_url(
                        token,
                        title=values["title"],
                        source_url=values["source_url"],
                        budget_paise=values.get("budget_paise", 0),
                        deadline_at=values.get("deadline_at", 0),
                        risk_level=values.get("risk_level", "unknown"),
                        skill_tags=values.get("skill_tags", ""),
                        allow_title_duplicate=self._bool_value(values, "allow_title_duplicate", False),
                    )
                    return (200 if res.get("deduplicated") else 201), self._ok(res)
                if len(parts) == 5 and parts[4] == "duplicates" and method == "GET":
                    return 200, self._ok(intel.find_duplicates(token))
                if len(parts) == 6 and parts[4] == "duplicates" and parts[5] == "link" and method == "POST":
                    values = self._only(payload, {"opportunity_id", "canonical_opportunity_id", "match_reason"})
                    if not values.get("opportunity_id") or not values.get("canonical_opportunity_id"):
                        raise WorkspaceAPIError("opportunity_id and canonical_opportunity_id are required.")
                    link = intel.link_duplicate(
                        token,
                        values["opportunity_id"],
                        values["canonical_opportunity_id"],
                        match_reason=str(values.get("match_reason") or "manual_merge"),
                    )
                    return 200, self._ok({"link": link})
                if len(parts) == 5 and parts[4] == "sync-runs" and method == "GET":
                    limit = self._int_param(params, "limit", 20)
                    return 200, self._ok({"items": intel.list_sync_runs(token, limit=limit)})
                if len(parts) == 7 and parts[4] == "sync-runs" and parts[6] == "cancel" and method == "POST":
                    return 200, self._ok({"sync_run": intel.cancel_sync_run(token, parts[5])})
                return 404, self._error("not_found", "Intelligence route not found.")

            if resource == "opp-agent":
                agent = getattr(self, "opp_agent", None)
                if agent is None:
                    raise WorkspaceAPIError("Opportunity agent is unavailable.")
                if len(parts) == 5 and parts[4] == "analyses" and method == "GET":
                    limit = self._int_param(params, "limit", 30)
                    opp_id = params["opportunity_id"][0] if "opportunity_id" in params else None
                    return 200, self._ok({"items": agent.list_analyses(token, opportunity_id=opp_id, limit=limit)})
                if len(parts) == 5 and parts[4] == "analyze" and method == "POST":
                    values = self._only(payload, {"opportunity_id", "extra_notes"})
                    if not values.get("opportunity_id"):
                        raise WorkspaceAPIError("opportunity_id is required.")
                    return 201, self._ok({"analysis": agent.analyze(token, values["opportunity_id"], extra_notes=values.get("extra_notes", ""))})
                if len(parts) == 5 and parts[4] == "draft" and method == "POST":
                    values = self._only(payload, {"opportunity_id", "service_id", "customer_id", "allow_multiple"})
                    if not values.get("opportunity_id"):
                        raise WorkspaceAPIError("opportunity_id is required.")
                    return 201, self._ok(
                        agent.prepare_application_draft(
                            token,
                            values["opportunity_id"],
                            service_id=values.get("service_id"),
                            customer_id=values.get("customer_id"),
                            operation_key=key,
                            allow_multiple=self._bool_value(values, "allow_multiple", False),
                        )
                    )
                return 404, self._error("not_found", "Opportunity agent route not found.")

            if resource == "product-lifecycles":
                lifecycle = getattr(self, "product_lifecycle", None)
                if lifecycle is None:
                    raise WorkspaceAPIError("Product lifecycle workspace is unavailable.")
                if len(parts) == 4:
                    if method == "GET":
                        limit = self._int_param(params, "limit", 50)
                        state_filter = params["state"][0] if "state" in params else None
                        rows = lifecycle.list(token, state=state_filter, limit=limit)
                        return 200, self._ok({"items": rows, "count": len(rows)})
                    if method == "POST":
                        values = self._only(payload, {"idea_id", "max_repair_attempts"})
                        record = lifecycle.create(
                            token,
                            idea_id=values.get("idea_id"),
                            operation_key=key,
                            max_repair_attempts=values.get("max_repair_attempts", 3),
                        )
                        return 201, self._ok({"lifecycle": record, "id": record["id"]})
                    return 405, self._error("method_not_allowed", "Product lifecycle collection supports GET and POST.")
                if len(parts) == 5 and method == "GET":
                    return 200, self._ok({"lifecycle": lifecycle.get(token, parts[4])})
                if len(parts) == 6 and method == "POST":
                    action = parts[5]
                    if action == "requirements":
                        values = self._only(payload, {"requirements"})
                        result = lifecycle.set_requirements(
                            token, parts[4], requirements=values.get("requirements"), operation_key=key
                        )
                        return 200, self._ok({"lifecycle": result})
                    if action == "specification":
                        values = self._only(payload, {"product_type"})
                        result = lifecycle.create_specification(
                            token, parts[4], product_type=values.get("product_type"), operation_key=key
                        )
                        return 201, self._ok({"lifecycle": result})
                    if action == "preview-ready":
                        if payload and set(payload) - {"operation_key"}:
                            raise WorkspaceAPIError("Preview readiness accepts no additional fields.")
                        return 200, self._ok({"lifecycle": lifecycle.prepare_preview(token, parts[4], operation_key=key)})
                    if action == "reject":
                        values = self._only(payload, {"reason", "confirmed"})
                        result = lifecycle.reject(
                            token,
                            parts[4],
                            reason=values.get("reason"),
                            confirmed=self._bool_value(values, "confirmed", False),
                            operation_key=key,
                        )
                        return 200, self._ok({"lifecycle": result})
                    if action == "cancel":
                        if payload and set(payload) - {"operation_key"}:
                            raise WorkspaceAPIError("Lifecycle cancellation accepts no additional fields.")
                        return 200, self._ok({"lifecycle": lifecycle.cancel(token, parts[4], operation_key=key)})
                    if action == "reconcile":
                        if payload and set(payload) - {"operation_key"}:
                            raise WorkspaceAPIError("Lifecycle reconciliation accepts no additional fields.")
                        lifecycle.reconcile(token, parts[4])
                        return 200, self._ok({"lifecycle": lifecycle.get(token, parts[4], recover=False)})
                    return 404, self._error("not_found", "Product lifecycle action not found.")
                if len(parts) == 7 and method == "POST":
                    lifecycle_id = parts[4]
                    group, action = parts[5], parts[6]
                    if group == "specification" and action == "approve":
                        values = self._only(payload, {"revision_id", "revision_hash", "confirmed"})
                        return 200, self._ok({"result": lifecycle.approve_specification(
                            token,
                            lifecycle_id,
                            revision_id=values.get("revision_id"),
                            revision_hash=values.get("revision_hash"),
                            confirmed=self._bool_value(values, "confirmed", False),
                            operation_key=key,
                        )})
                    if group == "fit" and action == "evaluate":
                        if payload and set(payload) - {"operation_key"}:
                            raise WorkspaceAPIError("Fit evaluation accepts no additional fields.")
                        return 200, self._ok({"lifecycle": lifecycle.evaluate_fit(
                            token, lifecycle_id, operation_key=key
                        )})
                    if group == "fit" and action == "acknowledge":
                        values = self._only(payload, {
                            "revision_id", "revision_hash", "blocking_requirements", "confirmed"
                        })
                        return 200, self._ok({"lifecycle": lifecycle.acknowledge_fit(
                            token,
                            lifecycle_id,
                            revision_id=values.get("revision_id"),
                            revision_hash=values.get("revision_hash"),
                            blocking_requirements=values.get("blocking_requirements"),
                            confirmed=self._bool_value(values, "confirmed", False),
                            operation_key=key,
                        )})
                    if group == "generation" and action == "queue":
                        values = self._only(payload, {"engine", "provider_consent"})
                        result = lifecycle.queue_generation(
                            token,
                            lifecycle_id,
                            engine=values.get("engine", "ai"),
                            provider_consent=values.get("provider_consent"),
                            operation_key=key,
                        )
                        accepted_status = result.get("generation", {}).get("accepted_status")
                        return (accepted_status if accepted_status in {200, 202} else 201), self._ok({"lifecycle": result})
                    if group == "generation" and action == "run":
                        if payload and set(payload) - {"operation_key"}:
                            raise WorkspaceAPIError("Generation execution accepts no additional fields.")
                        return 200, self._ok({"lifecycle": lifecycle.run_factory_generation(
                            token, lifecycle_id, operation_key=key
                        )})
                    if group == "repair" and action == "proposal":
                        values = self._only(payload, {"check_id"})
                        return 200, self._ok({"repair": lifecycle.repair_proposal(
                            token, lifecycle_id, check_id=values.get("check_id")
                        )})
                    if group == "repair" and action == "apply":
                        values = self._only(payload, {"check_id", "confirmed", "confirmation_sha256"})
                        return 200, self._ok({"lifecycle": lifecycle.apply_repair(
                            token,
                            lifecycle_id,
                            check_id=values.get("check_id"),
                            confirmed=self._bool_value(values, "confirmed", False),
                            confirmation_sha256=values.get("confirmation_sha256"),
                            operation_key=key,
                        )})
                    if group == "repair" and action == "recover":
                        if payload and set(payload) - {"operation_key"}:
                            raise WorkspaceAPIError("Repair recovery accepts no additional fields.")
                        return 200, self._ok({"lifecycle": lifecycle.run_repair_recovery(token, lifecycle_id)})
                    if group == "release" and action == "approve":
                        values = self._only(payload, {
                            "revision_id", "revision_hash", "artifact_sha256", "confirmed"
                        })
                        return 200, self._ok({"lifecycle": lifecycle.approve_release(
                            token,
                            lifecycle_id,
                            revision_id=values.get("revision_id"),
                            revision_hash=values.get("revision_hash"),
                            artifact_sha256=values.get("artifact_sha256"),
                            confirmed=self._bool_value(values, "confirmed", False),
                            operation_key=key,
                        )})
                return 404, self._error("not_found", "Product lifecycle route not found.")

            if resource == "product-specifications":
                engine = getattr(self, "product_specifications", None)
                if engine is None:
                    raise WorkspaceAPIError("Product specification workspace is unavailable.")
                if len(parts) == 4:
                    if method == "GET":
                        limit = self._int_param(params, "limit", 30)
                        product_filter = params["product_id"][0] if "product_id" in params else None
                        return 200, self._ok({"items": engine.list(token, limit=limit, product_id=product_filter)})
                    if method == "POST":
                        values = self._only(payload, {"idea", "product_type", "product_id", "idea_id", "research_report_id"})
                        if not isinstance(values.get("idea"), str) or not isinstance(values.get("product_type"), str):
                            raise WorkspaceAPIError("idea and product_type are required.")
                        result = engine.create(
                            token,
                            idea=values["idea"],
                            product_type=values["product_type"],
                            operation_key=key,
                            product_id=values.get("product_id"),
                            idea_id=values.get("idea_id"),
                            research_report_id=values.get("research_report_id"),
                        )
                        return 201, self._ok({"id": result["id"], "specification": result})
                if len(parts) == 5 and method == "GET":
                    return 200, self._ok({"specification": engine.get(token, parts[4])})
                if len(parts) == 6 and parts[5] == "fit" and method == "GET":
                    revision_id = params["revision_id"][0] if "revision_id" in params else None
                    return 200, self._ok({"fit": engine.fit_evaluation(token, parts[4], revision_id=revision_id)})
                if len(parts) == 7 and parts[5] == "fit" and parts[6] == "acknowledgment" and method == "GET":
                    revision_id = params["revision_id"][0] if "revision_id" in params else None
                    return 200, self._ok({
                        "fit_acknowledgment": engine.fit_acknowledgment(
                            token, parts[4], revision_id=revision_id
                        )
                    })
                if len(parts) == 7 and parts[5] == "fit" and parts[6] == "proposal" and method == "POST":
                    values = self._only(payload, {"revision_id"})
                    return 200, self._ok({
                        "proposal": engine.fit_proposal(
                            token, parts[4], revision_id=values.get("revision_id")
                        )
                    })
                if len(parts) == 7 and parts[5] == "fit" and parts[6] == "acknowledge" and method == "POST":
                    values = self._only(
                        payload,
                        {"revision_id", "content_hash", "blocking_requirements", "confirmed"},
                    )
                    blocking = values.get("blocking_requirements")
                    if not isinstance(blocking, list):
                        raise WorkspaceAPIError("blocking_requirements is required.")
                    for entry in blocking:
                        if not isinstance(entry, dict):
                            raise WorkspaceAPIError("blocking_requirements entries must be objects.")
                        # Unknown extra fields are rejected rather than ignored (contracts §3).
                        if set(entry) - {"requirement_id", "status", "missing"}:
                            raise WorkspaceAPIError("blocking_requirements entries accept only requirement_id, status and missing.")
                    result = engine.acknowledge_fit(
                        token,
                        parts[4],
                        revision_id=values.get("revision_id"),
                        content_hash=values.get("content_hash"),
                        blocking_requirements=blocking,
                        confirmed=self._bool_value(values, "confirmed", False),
                        operation_key=key,
                    )
                    return 201, self._ok({
                        "id": result["id"],
                        "specification": result,
                        "fit_acknowledgment": engine.fit_acknowledgment(token, parts[4]),
                    })
                if len(parts) == 6 and parts[5] == "revisions" and method == "GET":
                    limit = self._int_param(params, "limit", 50)
                    return 200, self._ok({"items": engine.revisions(token, parts[4], limit=limit)})
                if len(parts) == 7 and parts[5] == "revisions" and method == "GET":
                    return 200, self._ok({"revision": engine.get_revision(token, parts[4], parts[6])})
                if len(parts) == 5 and method == "PATCH":
                    values = self._only(payload, {"patch", "expected_revision_id", "expected_hash", "lock_fields", "unlock_fields"})
                    if not isinstance(values.get("patch"), dict) or not values.get("expected_revision_id") or not values.get("expected_hash"):
                        raise WorkspaceAPIError("patch, expected_revision_id, and expected_hash are required.")
                    result = engine.patch(
                        token,
                        parts[4],
                        patch=values["patch"],
                        operation_key=key,
                        expected_revision_id=values["expected_revision_id"],
                        expected_hash=values["expected_hash"],
                        lock_fields=values.get("lock_fields"),
                        unlock_fields=values.get("unlock_fields"),
                    )
                    return 200, self._ok({"specification": result})
                if len(parts) == 6 and method == "POST":
                    action = parts[5]
                    if action == "regenerate":
                        values = self._only(payload, {"expected_revision_id", "expected_hash", "idea"})
                        result = engine.regenerate(
                            token,
                            parts[4],
                            operation_key=key,
                            expected_revision_id=values.get("expected_revision_id"),
                            expected_hash=values.get("expected_hash"),
                            idea=values.get("idea"),
                        )
                        return 200, self._ok({"specification": result})
                    if action == "research":
                        values = self._only(payload, {"expected_revision_id", "expected_hash", "evidence_urls", "competitor_query"})
                        result = engine.run_research(
                            token,
                            parts[4],
                            operation_key=key,
                            expected_revision_id=values.get("expected_revision_id"),
                            expected_hash=values.get("expected_hash"),
                            evidence_urls=values.get("evidence_urls"),
                            competitor_query=values.get("competitor_query", ""),
                        )
                        return 200, self._ok({"specification": result})
                    if action == "approve":
                        values = self._only(payload, {"revision_id", "content_hash", "confirmed"})
                        result = engine.approve(
                            token,
                            parts[4],
                            revision_id=values.get("revision_id"),
                            content_hash=values.get("content_hash"),
                            confirmed=self._bool_value(values, "confirmed", False),
                            operation_key=key,
                        )
                        return 200, self._ok({"specification": result})
                    if action == "reject":
                        values = self._only(payload, {"revision_id", "content_hash", "confirmed", "reason"})
                        result = engine.reject(
                            token,
                            parts[4],
                            revision_id=values.get("revision_id"),
                            content_hash=values.get("content_hash"),
                            confirmed=self._bool_value(values, "confirmed", False),
                            reason=values.get("reason", ""),
                            operation_key=key,
                        )
                        return 200, self._ok({"specification": result})
                    if action == "factory-job":
                        values = self._only(payload, {"revision_id", "content_hash"})
                        job = engine.queue_factory_job(
                            token,
                            parts[4],
                            revision_id=values.get("revision_id"),
                            content_hash=values.get("content_hash"),
                            operation_key=key,
                        )
                        return 201, self._ok({"job": job, "id": job["id"]})
                # The generation disclosure and acceptance routes live under the
                # specification resource. GET is configuration-only and performs
                # no provider availability probe; POST requires the exact consent
                # returned by this response for the acknowledged revision.
                if len(parts) == 6 and parts[5] == "generation" and method == "GET":
                    return self.generation_routes.readiness(token, parts[4])
                if len(parts) == 6 and parts[5] == "generation" and method == "POST":
                    return self.generation_routes.create(token, parts[4], payload, key)
                # Route 6: generation history for this specification.
                if len(parts) == 6 and parts[5] == "generations" and method == "GET":
                    return self.generation_routes.history(token, parts[4])
                # Route 7: diff between two of this specification's generations.
                if len(parts) == 9 and parts[5] == "generations" and parts[7] == "diff" and method == "GET":
                    return self.generation_routes.diff(token, parts[4], parts[6], parts[8])
                return 404, self._error("not_found", "Product specification route not found.")

            if resource == "product-research":
                pr = getattr(self, "product_research", None)
                if pr is None:
                    raise WorkspaceAPIError("Product research is unavailable.")
                if len(parts) == 4 and method == "GET":
                    limit = self._int_param(params, "limit", 30)
                    idea_id = params["idea_id"][0] if "idea_id" in params else None
                    return 200, self._ok({"items": pr.list_reports(token, idea_id=idea_id, limit=limit)})
                if len(parts) == 4 and method == "POST":
                    values = self._only(
                        payload,
                        {
                            "idea_id", "customer_problem", "target_buyer", "alternatives",
                            "pricing_notes", "demand_indicators", "evidence_urls",
                            "competitor_query", "verify_evidence",
                            "effort_hours", "cost_paise", "factors", "use_ai_summary",
                            "title", "problem", "target_customer", "product_type", "proposed_price_paise",
                        },
                    )
                    prob = values.get("customer_problem") or values.get("problem") or values.get("title")
                    buyer = values.get("target_buyer") or values.get("target_customer")
                    if not prob or not buyer:
                        raise WorkspaceAPIError("customer_problem and target_buyer are required.")
                    default_pricing = "Suggested range pending validation"
                    if "proposed_price_paise" in values and isinstance(values["proposed_price_paise"], int):
                        default_pricing = f"Proposed INR {values['proposed_price_paise'] / 100:.2f} ({values.get('product_type') or 'digital_product'})"
                    rep = pr.create_report(
                        token,
                        idea_id=values.get("idea_id"),
                        customer_problem=prob,
                        target_buyer=buyer,
                        alternatives=values.get("alternatives"),
                        pricing_notes=values.get("pricing_notes", default_pricing),
                        demand_indicators=values.get("demand_indicators", "Pending evidence check"),
                        evidence_urls=values.get("evidence_urls"),
                        competitor_query=str(values.get("competitor_query") or ""),
                        verify_evidence=self._bool_value(values, "verify_evidence", True),
                        effort_hours=values.get("effort_hours", 16),
                        cost_paise=values.get("cost_paise", 0),
                        factors=values.get("factors"),
                        use_ai_summary=self._bool_value(values, "use_ai_summary", False),
                    )
                    return 201, self._ok({"report": rep, "id": rep["id"]})
                if len(parts) == 6 and parts[5] == "verify" and method == "POST":
                    return 200, self._ok({"report": pr.verify_report_evidence(token, parts[4])})
                if len(parts) == 6 and parts[5] == "freshness" and method == "GET":
                    max_age = self._int_param(params, "max_age_seconds", 14 * 86400)
                    return 200, self._ok({"freshness": pr.check_freshness(token, parts[4], max_age_seconds=max_age)})
                return 404, self._error("not_found", "Product research route not found.")

            if resource == "factory":
                factory = getattr(self, "product_factory", None)
                if factory is None:
                    raise WorkspaceAPIError("Product factory is unavailable.")
                if len(parts) == 5 and parts[4] == "jobs":
                    if method == "GET":
                        limit = self._int_param(params, "limit", 30)
                        product_filter = params["product_id"][0] if "product_id" in params else None
                        return 200, self._ok({"items": factory.list_jobs(token, product_id=product_filter, limit=limit)})
                    if method == "POST":
                        values = self._only(payload, {"product_id", "product_type", "specification_id", "revision_id", "revision_hash"})
                        required = {"product_id", "product_type", "specification_id", "revision_id", "revision_hash"}
                        if set(values) != required:
                            raise WorkspaceAPIError("A product, product_type, and exact approved specification revision are required.")
                        job = factory.create_job(
                            token,
                            product_id=values["product_id"],
                            product_type=values["product_type"],
                            specification_id=values["specification_id"],
                            revision_id=values["revision_id"],
                            revision_hash=values["revision_hash"],
                            operation_key=key,
                        )
                        return 201, self._ok({"job": job, "id": job["id"]})
                if len(parts) == 7 and parts[4] == "jobs":
                    jid, act = parts[5], parts[6]
                    if method == "GET" and act == "preview":
                        return 200, self._ok({"preview": factory.preview_job(token, jid)})
                    if method == "GET" and act == "repair-proposal":
                        check_id = params.get("check_id", [""])[0]
                        if not check_id:
                            raise WorkspaceAPIError("check_id is required.")
                        return 200, self._ok({"proposal": factory.preview_safe_repair(token, jid, check_id)})
                    if method == "GET" and act == "browser-qa":
                        return 200, self._ok({"evidence": factory.read_browser_qa(token, jid)})
                    if method == "POST" and act == "browser-qa":
                        values = self._only(payload, {
                            "checks", "screenshots", "specification_revision_id",
                            "specification_revision_hash", "package_sha256", "observation_source",
                        })
                        checks = values.get("checks")
                        screenshots = values.get("screenshots", [])
                        binding_fields = (
                            "specification_revision_id",
                            "specification_revision_hash",
                            "package_sha256",
                        )
                        if not all(isinstance(values.get(name), str) and values[name] for name in binding_fields):
                            raise WorkspaceAPIError("The exact specification revision and package digest are required.")
                        observation_source = values.get("observation_source")
                        if not isinstance(observation_source, str) or observation_source not in {
                            "sandboxed_data_preview",
                            "generated_application_chromium",
                            "manual_owner_review",
                        }:
                            raise WorkspaceAPIError("A supported observation_source owner claim is required.")
                        if not isinstance(checks, list) or not 1 <= len(checks) <= 7 or not isinstance(screenshots, list):
                            raise WorkspaceAPIError("checks and screenshots must be bounded arrays.")
                        return 200, self._ok({"job": factory.record_browser_qa(
                            token,
                            jid,
                            checks=checks,
                            screenshots=screenshots,
                            specification_revision_id=values["specification_revision_id"],
                            specification_revision_hash=values["specification_revision_hash"],
                            package_sha256=values["package_sha256"],
                            observation_source=observation_source,
                        )})
                    if method == "POST" and act == "repair":
                        values = self._only(payload, {"check_id", "confirmed", "confirmation_sha256"})
                        if not isinstance(values.get("check_id"), str) or not isinstance(values.get("confirmed"), bool) or not isinstance(values.get("confirmation_sha256"), str):
                            raise WorkspaceAPIError("check_id, confirmed, and confirmation_sha256 are required.")
                        return 200, self._ok({"job": factory.apply_safe_repair(
                            token,
                            jid,
                            check_id=values["check_id"],
                            confirmed=values["confirmed"],
                            confirmation_sha256=values["confirmation_sha256"],
                        )})
                    if method == "POST" and act == "run":
                        return 200, self._ok({"job": factory.run_job(token, jid)})
                    if method == "POST" and act == "approve":
                        return 200, self._ok({"job": factory.approve_job(token, jid)})
                    if method == "POST" and act == "verify":
                        return 200, self._ok({"verification": factory.verify_package(token, jid)})
                    if method == "POST" and act == "retry":
                        values = self._only(payload, {"spec"})
                        return 200, self._ok({"job": factory.retry_job(token, jid, spec=values.get("spec"))})
                return 404, self._error("not_found", "Product factory route not found.")

            if resource == "deployments":
                deployments = getattr(self, "deployments", None)
                if deployments is None:
                    raise WorkspaceAPIError("Deployment preparation is unavailable.")
                if len(parts) == 4 and method == "GET":
                    product_filter = params["product_id"][0] if "product_id" in params else None
                    limit = self._int_param(params, "limit", 50)
                    return 200, self._ok({
                        "items": deployments.list_releases(token, product_id=product_filter, limit=limit)
                    })
                if len(parts) == 5 and parts[4] == "releases":
                    if method == "GET":
                        product_filter = params["product_id"][0] if "product_id" in params else None
                        limit = self._int_param(params, "limit", 50)
                        return 200, self._ok({
                            "items": deployments.list_releases(token, product_id=product_filter, limit=limit)
                        })
                    if method == "POST":
                        values = self._only(payload, {
                            "product_id", "target", "domain", "https_required", "public_env",
                            "secret_env_names", "cost_estimate_minor", "cost_currency", "cost_period", "cost_basis",
                        })
                        if not values.get("product_id") or not values.get("target"):
                            raise WorkspaceAPIError("product_id and target are required.")
                        release = deployments.create_release(token, operation_key=key, **values)
                        return 201, self._ok({"release": release, "id": release["id"]})
                if len(parts) == 6 and parts[4] == "releases" and method == "GET":
                    return 200, self._ok({"release": deployments.get_release(token, parts[5])})
                if len(parts) == 7 and parts[4] == "releases" and method == "POST":
                    release_id, action = parts[5], parts[6]
                    if action == "approve":
                        values = self._only(payload, {"confirmed"})
                        release = deployments.approve_release(
                            token, release_id, confirmed=self._bool_value(values, "confirmed", False), operation_key=key
                        )
                        return 200, self._ok({"release": release})
                    if action == "health-check":
                        self._only(payload, set())
                        return 200, self._ok({"release": deployments.health_check(token, release_id)})
                    if action == "rollback":
                        self._only(payload, set())
                        release = deployments.create_rollback(token, release_id, operation_key=key)
                        return 201, self._ok({"release": release, "id": release["id"]})
                return 404, self._error("not_found", "Deployment route not found.")

            if resource == "marketplace":
                mp = getattr(self, "marketplace", None)
                if mp is None:
                    raise WorkspaceAPIError("Marketplace engine is unavailable.")
                if len(parts) == 5 and parts[4] == "channels" and method == "GET":
                    return 200, self._ok({"items": mp.list_supported_channels()})
                if len(parts) == 7 and parts[4] == "channels" and parts[6] == "validate" and method == "POST":
                    return 200, self._ok({"validation": mp.validate_channel_credentials(parts[5])})
                if len(parts) == 5 and parts[4] == "sales-sync" and method == "POST":
                    values = self._only(payload, {"provider", "channel", "product_id", "limit"})
                    prov = values.get("provider") or values.get("channel")
                    if not prov:
                        raise WorkspaceAPIError("provider is required.")
                    return 200, self._ok(
                        mp.sync_marketplace_sales(
                            token,
                            provider=str(prov),
                            product_id=values.get("product_id"),
                            limit=int(values.get("limit", 50)),
                        )
                    )
                if len(parts) == 5 and parts[4] == "listings":
                    if method == "GET":
                        product_filter = params["product_id"][0] if "product_id" in params else None
                        return 200, self._ok({"items": mp.list_listings(token, product_id=product_filter)})
                    if method == "POST":
                        values = self._only(payload, {"product_id", "provider", "channel", "title", "description", "tags", "price_paise"})
                        prov = values.get("provider") or values.get("channel")
                        if not values.get("product_id") or not prov:
                            raise WorkspaceAPIError("product_id and provider are required.")
                        listing = mp.create_listing_draft(
                            token,
                            product_id=values["product_id"],
                            provider=prov,
                            title=values.get("title"),
                            description=values.get("description"),
                            tags=values.get("tags"),
                            price_paise=values.get("price_paise"),
                        )
                        return 201, self._ok({"listing": listing, "id": listing["id"]})
                if len(parts) == 6 and parts[4] == "listings" and method == "PATCH":
                    lid = parts[5]
                    values = self._only(payload, {"title", "description", "tags", "price_paise"})
                    return 200, self._ok({
                        "listing": mp.update_listing_draft(
                            token,
                            lid,
                            title=values.get("title"),
                            description=values.get("description"),
                            tags=values.get("tags"),
                            price_paise=values.get("price_paise"),
                        )
                    })
                if len(parts) == 7 and parts[4] == "listings" and method == "POST":
                    lid, act = parts[5], parts[6]
                    if act == "publish":
                        values = self._only(payload, {"confirm_publish", "publish_active"})
                        return 200, self._ok({
                            "listing": mp.approve_and_publish(
                                token,
                                lid,
                                confirm_publish=self._bool_value(values, "confirm_publish", False),
                                publish_active=self._bool_value(values, "publish_active", False),
                                operation_key=key,
                            )
                        })
                    if act == "confirm-manual":
                        values = self._only(payload, {"external_url", "external_id", "verify_url"})
                        return 200, self._ok({
                            "listing": mp.record_manual_publication(
                                token,
                                lid,
                                external_url=values.get("external_url", ""),
                                external_id=values.get("external_id", ""),
                                verify_url=self._bool_value(values, "verify_url", False),
                                operation_key=key,
                            )
                        })
                    if act == "verify":
                        return 200, self._ok({"listing": mp.verify_listing_status(token, lid)})
                    if act == "archive":
                        return 200, self._ok({"listing": mp.archive_listing(token, lid)})
                return 404, self._error("not_found", "Marketplace route not found.")

            if resource == "reconciliation" and len(parts) == 4 and method == "GET":
                rec = getattr(self, "reconciliation", None)
                if rec is None:
                    raise WorkspaceAPIError("Financial reconciliation is unavailable.")
                return 200, self._ok(rec.detailed_reconciliation(token))

            if resource == "finance" and len(parts) == 5 and parts[4] == "eleven-concepts" and method == "GET":
                reports = getattr(self, "financial_reports", None)
                if reports is None:
                    raise WorkspaceAPIError("Financial reports are unavailable.")
                return 200, self._ok(reports.eleven_concepts(token))

            if resource == "payments" and len(parts) == 6 and parts[5] == "refund-summary" and method == "GET":
                return 200, self._ok(self.refunds.summary_for_payment(token, parts[4]))

            if resource == "settlement":
                stl = getattr(self, "settlement", None)
                if stl is None:
                    raise WorkspaceAPIError("Settlement reconciliation is unavailable.")
                if len(parts) == 5 and parts[4] == "reconcile" and method == "POST":
                    values = self._only(
                        payload,
                        {"csv_text", "tolerance_paise", "tolerance_bps", "allow_fx_adjustment"},
                    )
                    if not isinstance(values.get("csv_text"), str):
                        raise WorkspaceAPIError("csv_text is required.")
                    return 200, self._ok(
                        stl.reconcile_statement(
                            token,
                            values["csv_text"],
                            operation_key=key,
                            include_details=True,
                            tolerance_paise=values.get("tolerance_paise", 0),
                            tolerance_bps=values.get("tolerance_bps", 0),
                            allow_fx_adjustment=self._bool_value(values, "allow_fx_adjustment", False),
                        )
                    )
                if len(parts) == 6 and parts[5] == "confirm" and method == "POST":
                    values = self._only(payload, {"confirmed"})
                    pid = stl.confirm_verified(token, parts[4], confirmed=self._bool_value(values, "confirmed", False), operation_key=key)
                    return 200, self._ok({"payment_id": pid, "verified": True})
                if len(parts) == 6 and parts[5] == "evidence" and method == "GET":
                    return 200, self._ok({"evidence": stl.evidence(token, parts[4])})
                return 404, self._error("not_found", "Settlement route not found.")

            if resource == "marketing":
                mp = getattr(self, "marketplace", None)
                if mp is None:
                    raise WorkspaceAPIError("Marketing studio is unavailable.")
                if len(parts) == 5 and parts[4] == "assets" and method == "GET":
                    product_filter = params["product_id"][0] if "product_id" in params else None
                    return 200, self._ok({"items": mp.list_marketing_assets(token, product_id=product_filter)})
                if len(parts) == 5 and parts[4] == "pack" and method == "POST":
                    values = self._only(payload, {"product_id", "audience", "tone"})
                    if not values.get("product_id"):
                        raise WorkspaceAPIError("product_id is required.")
                    return 201, self._ok(mp.generate_marketing_pack(token, **values))
                if len(parts) == 6 and parts[4] == "assets" and method == "PATCH":
                    values = self._only(payload, {"title", "content", "status"})
                    return 200, self._ok({"asset": mp.update_marketing_asset(token, parts[5], **values)})
                return 404, self._error("not_found", "Marketing route not found.")

            if resource == "earnings-intel" and len(parts) == 4 and method == "GET":
                orch = getattr(self, "orchestrator", None)
                if orch is None:
                    raise WorkspaceAPIError("Earnings intelligence is unavailable.")
                return 200, self._ok(orch.get_earnings_intelligence(token))

            if resource == "agents":
                orch = getattr(self, "orchestrator", None)
                if orch is None:
                    raise WorkspaceAPIError("Agent orchestrator is unavailable.")
                if len(parts) == 4 and method == "GET":
                    return 200, self._ok({
                        "agents": orch.list_agents(),
                        "runs": orch.list_runs(token),
                        "emergency_stop": orch.is_emergency_stopped(token),
                        "scheduler": orch.scheduler_status(token),
                    })
                if len(parts) == 5 and parts[4] == "scheduler" and method == "GET":
                    return 200, self._ok({"scheduler": orch.scheduler_status(token)})
                if len(parts) == 6 and parts[4] == "scheduler" and parts[5] == "pause" and method == "POST":
                    values = self._only(payload, {"reason"})
                    return 200, self._ok({"scheduler": orch.pause_scheduler(token, reason=str(values.get("reason") or ""))})
                if len(parts) == 6 and parts[4] == "scheduler" and parts[5] == "resume" and method == "POST":
                    if payload and set(payload) - {"operation_key"}:
                        raise WorkspaceAPIError("This route does not accept extra fields.")
                    return 200, self._ok({"scheduler": orch.resume_scheduler(token)})
                if len(parts) == 6 and parts[4] == "scheduler" and parts[5] == "start" and method == "POST":
                    values = self._only(payload, {"interval_seconds"})
                    interval = float(values.get("interval_seconds", 300.0))
                    return 200, self._ok({"scheduler": orch.start_scheduler(token, interval_seconds=interval)})
                if len(parts) == 6 and parts[4] == "scheduler" and parts[5] == "stop" and method == "POST":
                    if payload and set(payload) - {"operation_key"}:
                        raise WorkspaceAPIError("This route does not accept extra fields.")
                    return 200, self._ok({"scheduler": orch.stop_scheduler(token)})
                if len(parts) == 5 and parts[4] == "run" and method == "POST":
                    values = self._only(payload, {"agent_name", "payload"})
                    if not values.get("agent_name"):
                        raise WorkspaceAPIError("agent_name is required.")
                    return 201, self._ok({"run": orch.dispatch_agent(token, agent_name=values["agent_name"], payload=values.get("payload"))})
                if len(parts) == 5 and parts[4] == "cycle" and method == "POST":
                    values = self._only(payload, {"sync_sources", "force_sync", "max_scout_items", "cycle_timeout_seconds"})
                    return 200, self._ok(
                        orch.run_scheduled_cycle(
                            token,
                            sync_sources=self._bool_value(values, "sync_sources", True),
                            force_sync=self._bool_value(values, "force_sync", False),
                            max_scout_items=int(values.get("max_scout_items", 10)),
                            cycle_timeout_seconds=float(values.get("cycle_timeout_seconds", 30.0)),
                        )
                    )
                if len(parts) == 5 and parts[4] == "recover" and method == "POST":
                    values = self._only(payload, {"stale_seconds"})
                    return 200, self._ok(orch.recover_stale_runs(token, stale_seconds=int(values.get("stale_seconds", 300))))
                if len(parts) == 5 and parts[4] == "emergency-stop" and method == "POST":
                    values = self._only(payload, {"paused"})
                    return 200, self._ok(orch.set_emergency_stop(token, paused=self._bool_value(values, "paused", True)))
                if len(parts) == 7 and parts[4] == "runs" and parts[6] == "approve" and method == "POST":
                    values = self._only(payload, {"approval_token"})
                    return 200, self._ok({"run": orch.approve_run(token, parts[5], approval_token=str(values.get("approval_token") or ""))})
                if len(parts) == 7 and parts[4] == "runs" and parts[6] == "cancel" and method == "POST":
                    return 200, self._ok({"run": orch.cancel_run(token, parts[5])})
                if len(parts) == 7 and parts[4] == "runs" and parts[6] == "retry" and method == "POST":
                    values = self._only(payload, {"max_retries", "allow_permanent"})
                    kwargs: dict[str, Any] = {}
                    if "max_retries" in values:
                        kwargs["max_retries"] = values["max_retries"]
                    if "allow_permanent" in values:
                        kwargs["allow_permanent"] = self._bool_value(values, "allow_permanent", False)
                    return 200, self._ok({"run": orch.retry_run(token, parts[5], **kwargs)})
                if len(parts) == 7 and parts[4] == "runs" and parts[6] == "classification" and method == "GET":
                    return 200, self._ok({"classification": orch.classify_run_failure(token, parts[5])})
                return 404, self._error("not_found", "Agents route not found.")

            handled, response = self._generation_dispatch(method, resource, parts, token, payload, key)
            if handled:
                return response

            if method == "GET":
                if resource == "ledger" and len(parts) == 5 and parts[4] == "summary":
                    return 200, self._ok({"summary": self.ledger.net(token)})
                if len(parts) == 4:
                    page = self._page(params)
                    if resource == "proposals" and "opportunity_id" in params:
                        page["opportunity_id"] = params["opportunity_id"][0]
                    if resource in {"refunds", "fees", "chargebacks", "fx-differences"} and "payment_id" in params:
                        page["payment_id"] = params["payment_id"][0]
                    rows = self._list(resource, token, page)
                    return 200, self._ok({
                        "items": rows,
                        "count": len(rows),
                        "next_cursor": rows[-1]["id"] if len(rows) == page.get("limit", 20) else None,
                    })
                if len(parts) == 5:
                    return 200, self._ok({"item": self._get(resource, token, ident or "")})
                return 404, self._error("not_found", "Workspace route not found.")

            if method == "POST" and len(parts) == 4:
                created = self._create(resource, token, self._only(payload, self._create_fields(resource)), key)
                return 201, self._ok({"id": created})

            if method == "PATCH" and len(parts) == 5 and resource == "services":
                fields = self._only(payload, {"title", "scope", "deliverable", "price_paise", "delivery_days", "revisions"})
                self.service_editor.update(token, ident or "", operation_key=key, **fields)
                return 200, self._ok({"id": ident, "updated": True})

            if method == "PATCH" and len(parts) == 5 and resource == "proposals":
                fields = self._only(payload, {"title", "description", "price_paise", "delivery_days"})
                self.proposals.update(token, ident or "", operation_key=key, **fields)
                return 200, self._ok({"id": ident, "updated": True})

            if method == "POST" and len(parts) == 7 and parts[5] == "actions":
                action = parts[6]
                if resource == "opportunities" and action == "select":
                    intel = getattr(self, "intel", None)
                    if intel is None:
                        raise WorkspaceAPIError("Opportunity intelligence is unavailable.")
                    if payload and set(payload) - {"operation_key"}:
                        raise WorkspaceAPIError("This action does not accept extra fields.")
                    sel = intel.select_for_proposal(token, ident or "", operation_key=key)
                    return 200, self._ok({"id": ident, "action": action, **sel})
                result = self._action(resource, action, token, ident or "", payload, key)
                return 200, self._ok({"id": result, "action": action})

            return 405, self._error("method_not_allowed", "Method is not supported for this workspace route.")
        except WorkspaceAPIError as exc:
            return 400, self._error("invalid_request", str(exc))
        except Exception as exc:
            if resource == "product-lifecycles" and len(parts) >= 5 and type(exc).__name__ not in {
                "AccessDenied", "ProductLifecycleNotFound", "ProductLifecycleValidationError"
            }:
                try:
                    self.product_lifecycle.record_failure(token, parts[4], exc)
                except Exception:
                    # Failure bookkeeping must not mask the original typed error
                    # or reveal a foreign lifecycle's existence.
                    pass
            lifecycle_error = self._lifecycle_error_mapping(exc)
            if lifecycle_error is not None:
                return lifecycle_error
            if type(exc).__name__ == "ProductWorkspaceError" and str(exc) == "Product not found.":
                return 404, self._error("not_found", "Record not found.")
            if type(exc).__name__ in {
                "OpportunityError", "ServiceError", "ServiceWorkspaceError",
                "CustomerError", "CRMError", "ProductError", "ProjectTaskError",
                "FollowupError", "CommunicationError", "OrderError", "InvoiceError",
                "FinanceError", "LedgerError", "DraftError", "AuditQueryError",
                "RevenueAnalyticsError", "ConnectorError", "ProductWorkspaceError",
                "SourceAdapterError", "OpportunityIntelError", "OpportunityAgentError",
                "ProductResearchError", "ProductSpecificationError", "ProductSpecificationValidationError", "ProductFactoryError", "MarketplaceEngineError", "DeploymentError",
                "OrchestratorError", "SettlementError", "ReportingReconciliationError",
            }:
                return 400, self._error("domain_validation", str(exc))
            # Generation types are matched by exact name and mapped first. They are
            # checked before the generic domain branch for the same reason the fit
            # types are: the alternative is reporting a precise, actionable refusal
            # as a vague 400, or -- worse -- as a 503 outage.
            generation = self._generation_error_mapping(exc)
            if generation is not None:
                return generation
            # Fit-specific outcomes are mapped before the generic domain branch so
            # an owner learns which corrective action applies: reload and
            # re-acknowledge (422) versus reload stale state (409) versus fix a
            # malformed request (400). Contracts §5; no existing mapping changes.
            fit_status = self._fit_error_mapping(exc)
            if fit_status is not None:
                return fit_status
            if type(exc).__name__ == "FitGateRefusal":
                # The generation gate's own refusal. Distinct code so the owner is
                # told to acknowledge the disclosed fit, not that the workspace is
                # down (contracts §4).
                return 409, self._error(
                    getattr(exc, "code", "fit_acknowledgement_required"), str(exc)
                )
            if type(exc).__name__ in {"AccessDenied", "GenerationNotFound"}:
                # Not one of the thirteen documented types: "not found / not owner"
                # is a 404 with the shared not_found code, and must be
                # indistinguishable between a missing row and someone else's.
                return 404, self._error("not_found", "Record not found.")
            return 503, self._error("workspace_unavailable", "Workspace operation is temporarily unavailable.")

    def generation_file(
        self, token: str, generation_id: str, path: str
    ) -> tuple[int, bytes | dict, dict]:
        """``GET /generation/{id}/files/{path}`` -- authored source, served as text.

        Never HTML: the body is text/plain with a ``default-src 'none'; sandbox``
        CSP, so a generated file cannot become a page on this origin (contracts §4).
        """
        try:
            return self.generation_routes.file(token, generation_id, path)
        except GenerationNotFound:
            return 404, self._error("not_found", "Record not found."), {}
        except Exception as exc:
            status, body = self._generation_error(exc)
            return status, body, {}

    def generation_preview(
        self, token: str, generation_id: str
    ) -> tuple[int, bytes | dict, dict]:
        """``GET /generation/{id}/preview`` -- isolated, relayed, never a host fallback."""
        try:
            return self.generation_routes.preview(token, generation_id)
        except GenerationNotFound:
            return 404, self._error("not_found", "Record not found."), {}
        except Exception as exc:
            status, body = self._generation_error(exc)
            return status, body, {}

    def _generation_error(self, exc: Exception) -> tuple[int, dict]:
        """Map a generation exception to its documented status and code.

        One table, in ``generation.errors``, so a test can iterate every entry and
        fail when a type is added without a mapping or renamed without notice. The
        subclasses here are the reason this cannot rely on MRO: ``GenerationPathInvalid``
        is a ``GenerationValidationError`` and would otherwise be reported as a
        generic 422 instead of ``invalid_path``.
        """
        status, code = generation_error_status(exc)
        detail = str(exc)
        if code.startswith("fit_"):
            extra = getattr(exc, "mismatches", None)
            body = self._error(code, detail)
            if extra:
                body["error"]["mismatches"] = [
                    {str(k): str(v) for k, v in item.items()}
                    for item in extra
                    if isinstance(item, dict)
                ]
            return status, body
        return status, self._error(code, detail)

    # -- generation surface (contracts §11: exactly eight routes) ----------

    def _generation_dispatch(
        self,
        method: str,
        resource: str,
        parts: list[str],
        token: str,
        payload: dict,
        key: str,
    ) -> tuple[bool, tuple[int, dict]]:
        """Route the generation surface, or report ``(False, ...)`` to fall through.

        Returning ``handled=False`` rather than raising keeps every existing route's
        behaviour untouched by construction: unless the path shape is one of the
        eight generation routes, this method has no effect at all.
        """
        routes = self.generation_routes
        # Route 1 (POST /product-specifications/{id}/generation) is claimed inside
        # the product-specifications block below, because that resource's own
        # fallthrough 404 would otherwise answer first.
        if resource != "generation":
            return False, (0, {})

        # 2. GET /generation/{id}
        if len(parts) == 5 and method == "GET":
            return True, routes.status(token, parts[4])

        # 9. GET /generation/{id}/provider-events
        if len(parts) == 6 and parts[5] == "provider-events" and method == "GET":
            return True, routes.provider_events(token, parts[4])

        # Owner-scoped explicit revocation is separate from cancellation: it
        # blocks future provider calls while retaining current job/artifacts.
        if len(parts) == 7 and parts[5:] == ["consent", "revoke"] and method == "POST":
            return True, routes.revoke_consent(token, parts[4], payload)

        # 8. POST /generation/{id}/cancel
        if len(parts) == 6 and parts[5] == "cancel" and method == "POST":
            return True, routes.cancel(token, parts[4], payload, key)

        # 3. GET /generation/{id}/files
        if len(parts) == 6 and parts[5] == "files" and method == "GET":
            return True, routes.files(token, parts[4])

        # Routes 4 and 5 return bytes with their own content type and headers, so
        # they are handled by dedicated methods (generation_file / generation_preview)
        # exactly as factory_package_zip and invoice_pdf already are. Dispatch itself
        # only ever returns ``(status, dict)``; a binary body placed in the JSON
        # envelope would corrupt it.
        if len(parts) >= 7 and parts[5] == "files" and method == "GET":
            return False, (0, {})
        if len(parts) == 6 and parts[5] == "preview" and method == "GET":
            return False, (0, {})

        return False, (0, {})

    def _lifecycle_error_mapping(self, exc: Exception) -> tuple[int, dict] | None:
        """Keep lifecycle validation, conflicts, and owner-scoped misses distinct."""
        if isinstance(exc, ProductLifecycleNotFound):
            return 404, self._error("not_found", "Record not found.")
        if isinstance(exc, ProductLifecycleValidationError):
            return 400, self._error("invalid_request", str(exc))
        if isinstance(exc, ProductLifecycleError):
            return 409, self._error("product_lifecycle_conflict", str(exc))
        return None

    def _generation_error_mapping(self, exc: Exception) -> tuple[int, dict] | None:
        """Map a generation type to its documented status, or ``None`` if unrelated.

        Reads the single table in ``generation.errors`` rather than restating it, so
        the API and the tests cannot drift from the contract independently.
        """
        name = type(exc).__name__
        if name == "GenerationNotFound":
            # "Not found / not owner" answers identically for both, so it is a 404
            # with the shared code rather than a generation-specific one.
            return 404, self._error("not_found", "Record not found.")
        if name not in GENERATION_ERROR_STATUS:
            return None
        return self._generation_error(exc)

    def _fit_error_mapping(self, exc: Exception) -> tuple[int, dict] | None:
        """Map a fit error to its documented status, or ``None`` if unrelated.

        Matched by class name for the same reason the surrounding classifier is:
        importing every domain type into this module is not done anywhere else.
        """
        name = type(exc).__name__
        if name == "FitAcknowledgmentMismatch":
            body = self._error("fit_acknowledgement_mismatch", str(exc))
            mismatches = [
                {str(k): str(v) for k, v in item.items()}
                for item in getattr(exc, "mismatches", [])
                if isinstance(item, dict)
            ]
            if mismatches:
                body["error"]["mismatches"] = mismatches
            revision_hash = getattr(exc, "revision_hash", "")
            if revision_hash:
                body["error"]["revision_hash"] = revision_hash
            return 422, body
        if name in {"FitEvaluationUnavailable", "FitEvaluationMalformed", "FitRevisionStale"}:
            codes = {
                "FitEvaluationUnavailable": "fit_evaluation_unavailable",
                "FitEvaluationMalformed": "fit_evaluation_malformed",
                "FitRevisionStale": "fit_revision_stale",
            }
            return 409, self._error(codes[name], str(exc))
        return None

    def _project_action(self, action: str, token: str, task_id: str, payload: dict, key: str) -> str:
        actions = {
            "submit_for_review": self.tasks.submit_for_review,
            "approve": self.tasks.approve,
            "reject": self.tasks.reject,
            "start": self.tasks.start,
            "complete": self.tasks.complete,
            "cancel": self.tasks.cancel,
        }
        fn = actions.get(action)
        if fn is None:
            raise WorkspaceAPIError("This project action is not supported.")
        if payload and set(payload) - {"operation_key"}:
            raise WorkspaceAPIError("This project action does not accept extra fields.")
        return fn(token, task_id, operation_key=key)

    @staticmethod
    def _ok(data: dict) -> dict:
        return {"ok": True, "data": data, "error": None}

    @staticmethod
    def _error(code: str, message: str) -> dict:
        return {"ok": False, "data": None, "error": {"code": code, "message": message}}

    @staticmethod
    def _create_fields(resource: str) -> set[str]:
        fields = {
            "opportunities": {"title", "source_url", "budget_paise", "deadline_at", "risk_level", "skill_tags", "source_type", "connector_id"},
            "services": {"title", "scope", "deliverable", "price_paise", "revisions"},
            "proposals": {"service_id", "title", "description", "price_paise", "delivery_days", "customer_id", "ai_generated", "opportunity_id", "analysis_id", "requires_approval"},
            "customers": {"name", "contact", "source"},
            "products": {"title", "description", "version", "price_paise"},
            "product-ideas": {"title", "description"},
            "tasks": {"title", "description", "opportunity_id", "parent_task_id", "priority", "deadline_at", "estimated_duration_seconds"},
            "followups": {"customer_id", "due_at", "note"},
            "communications": {"customer_id", "channel", "body"},
            "orders": {"title", "proposed_amount_paise", "proposal_id"},
            "invoices": {"order_id", "due_at", "billing_name", "billing_contact", "billing_address", "tax_rate_bps", "tax_amount_paise"},
            "payments": {"amount_paise", "provider", "provider_ref", "invoice_id", "order_id"},
            "refunds": {"payment_id", "amount_paise", "reason", "verified"},
            "fees": {"amount_paise", "fee_type", "note", "payment_id", "verified"},
            "expenses": {"amount_paise", "category", "note", "incurred_at", "verified"},
            "chargebacks": {"payment_id", "amount_paise", "fee_paise", "reason", "provider_ref", "verified"},
            "fx-differences": {"payment_id", "source_currency", "source_amount_minor", "expected_inr_paise", "settled_inr_paise", "note", "verified"},
            "ledger": {"kind", "amount_paise", "note"},
        }
        if resource not in fields:
            raise WorkspaceAPIError("This workspace resource is not available through the local API yet.")
        return fields[resource]

    @staticmethod
    def _public_record(resource: str, record: dict) -> dict:
        """Convert domain-only binary fields into stable JSON-safe API values."""
        result = dict(record)
        if resource == "invoices" and isinstance(result.get("pdf_hash"), bytes):
            result["pdf_hash"] = result["pdf_hash"].hex()
        return result

    def _list(self, resource: str, token: str, page: dict) -> list[dict]:
        service = self._resource_services().get(resource)
        if service is None:
            raise WorkspaceAPIError("Listing is not supported for this resource.")
        rows = service.list(token, **page)
        return [self._public_record(resource, row) for row in rows]

    def _get(self, resource: str, token: str, ident: str | None) -> dict:
        service = self._resource_services().get(resource)
        if service is None or not ident:
            raise WorkspaceAPIError("Record lookup is not supported.")
        return self._public_record(resource, service.get(token, ident))

    def _create(self, resource: str, token: str, data: dict, key: str) -> str:
        if resource == "orders" and "proposal_id" in data:
            if set(data) != {"proposal_id"}:
                raise WorkspaceAPIError("proposal_id cannot be combined with manual order fields.")
            return self.orders.create_from_proposal(token, data["proposal_id"], operation_key=key)
        creators = {
            "opportunities": lambda: self.opportunities.create(token, operation_key=key, **data),
            "services": lambda: self.services.create(token, operation_key=key, **data),
            "proposals": lambda: self.proposals.create(token, operation_key=key, **data),
            "customers": lambda: self.customers.create(token, operation_key=key, **data),
            "products": lambda: self.products.create(token, operation_key=key, **data),
            "product-ideas": lambda: self.product_ideas.create(token, operation_key=key, **data),
            "tasks": lambda: self.tasks.create(token, operation_key=key, **data),
            "followups": lambda: self.followups.create(token, operation_key=key, **data),
            "communications": lambda: self.communications.create(token, operation_key=key, **data),
            "orders": lambda: self.orders.create(token, operation_key=key, **data),
            "invoices": lambda: self.invoices.create(token, operation_key=key, **data),
            "payments": lambda: self.payments.create(token, operation_key=key, **data),
            "refunds": lambda: self.refunds.create(token, operation_key=key, **data),
            "fees": lambda: self.fees.create(token, operation_key=key, **data),
            "expenses": lambda: self.expenses.create(token, operation_key=key, **data),
            "chargebacks": lambda: self.chargebacks.create(token, operation_key=key, **data),
            "fx-differences": lambda: self.fx_differences.record(token, operation_key=key, **data),
            "ledger": lambda: self.ledger.add(token, operation_key=key, **data),
        }
        create = creators.get(resource)
        if create is None:
            raise WorkspaceAPIError("Create is not supported for this resource.")
        return create()

    def _action(self, resource: str, action: str, token: str, ident: str, payload: dict, key: str) -> str:
        actions: dict[str, dict[str, Any]] = {
            "opportunities": {
                "vetted": self.opportunities.vetted,
                "pursuing": self.opportunities.pursuing,
                "archived": self.opportunities.archived,
                "dismissed": self.opportunities.dismissed,
            },
            "services": {"publish": self.services.publish, "archive": self.services.archive},
            "proposals": {
                "approve": self.proposals.approve,
                "request_changes": self.proposals.request_changes,
                "send": self.proposals.send,
                "track_submission": self.proposals.track_submission,
                "accept": self.proposals.accept,
                "reject": self.proposals.reject,
                "cancel": self.proposals.cancel,
                "archive": self.proposals.archive,
            },
            "customers": {
                "contacted": self.customers.contacted,
                "converted": self.customers.converted,
                "rejected": self.customers.rejected,
            },
            "products": {"publish": self.products.publish, "archive": self.products.archive},
            "tasks": {
                "approve": self.tasks.approve,
                "reject": self.tasks.reject,
                "start": self.tasks.start,
                "complete": self.tasks.complete,
                "cancel": self.tasks.cancel,
                "submit_for_review": self.tasks.submit_for_review,
            },
            "orders": {"cancel": self.orders.cancel},
            "invoices": {
                "issue": self.invoices.issued,
                "paid": self.invoices.paid,
                "overdue": self.invoices.overdue,
                "void": self.invoices.voided,
            },
            "payments": {
                "received": self.payments.mark_received,
                "settled": self.payments.mark_settled,
                "failed": self.payments.mark_failed,
                "refunded": self.payments.mark_refunded,
                "verify": self.payments.set_verified,
            },
        }
        if getattr(self, "fees", None) is not None:
            actions["fees"] = {"verify": self.fees.set_verified}
        if getattr(self, "refunds", None) is not None:
            actions["refunds"] = {"verify": self.refunds.set_verified}
        if getattr(self, "chargebacks", None) is not None:
            actions["chargebacks"] = {
                "resolve": self.chargebacks.resolve,
                "verify": self.chargebacks.set_verified,
            }
        if getattr(self, "fx_differences", None) is not None:
            actions["fx-differences"] = {"verify": self.fx_differences.set_verified}
        if getattr(self, "followups", None) is not None:
            actions["followups"] = {
                "complete": self.followups.completed,
                "cancel": self.followups.cancelled,
            }
        if getattr(self, "communications", None) is not None:
            actions["communications"] = {
                "send": self.communications.sent,
                "archive": self.communications.archive,
            }
        if getattr(self, "product_ideas", None) is not None:
            actions["product-ideas"] = {
                "validate": self.product_ideas.validate,
                "reject": self.product_ideas.reject,
                "archive": self.product_ideas.archive,
            }
        fn = actions.get(resource, {}).get(action)
        if fn is None:
            raise WorkspaceAPIError("This action is not supported for the resource.")
        if resource == "proposals" and action == "approve":
            return fn(token, ident, operation_key=key, **self._only(payload, {"note"}))
        if resource == "proposals" and action == "request_changes":
            values = self._only(payload, {"note"})
            if not values.get("note"):
                raise WorkspaceAPIError("note is required.")
            return fn(token, ident, operation_key=key, **values)
        if resource == "proposals" and action == "send":
            values = self._only(
                payload,
                {"submitted_externally", "channel", "submission_ref", "submission_url", "follow_up_at", "notes"},
            )
            if values.get("submitted_externally") is not True:
                raise WorkspaceAPIError(
                    "Ai-earn does not send proposals externally. Submit it yourself first, then confirm submitted_externally=true to record the submission."
                )
            values.pop("submitted_externally")
            return fn(token, ident, operation_key=key, **values)
        if resource == "communications" and action == "send":
            values = self._only(payload, {"sent_externally"})
            if values.get("sent_externally") is not True:
                raise WorkspaceAPIError(
                    "Ai-earn does not transmit messages. Send it outside the app first, then confirm sent_externally=true to record the local status."
                )
            return fn(token, ident, operation_key=key)
        if resource == "proposals" and action == "track_submission":
            values = self._only(
                payload,
                {"submission_status", "submission_channel", "submission_ref", "submission_url", "follow_up_at", "submission_notes"},
            )
            return fn(token, ident, operation_key=key, **values)
        if resource == "payments" and action in {"received", "settled"}:
            return fn(token, ident, operation_key=key, **self._only(payload, {"verified"}))
        if resource == "chargebacks" and action == "resolve":
            values = self._only(payload, {"outcome", "verified"})
            if not values.get("outcome"):
                raise WorkspaceAPIError("outcome is required.")
            return fn(token, ident, operation_key=key, **values)
        if resource in {"payments", "fees", "refunds", "chargebacks", "fx-differences"} and action == "verify":
            values = self._only(payload, {"verified"})
            if "verified" not in values:
                raise WorkspaceAPIError("verified is required.")
            return fn(token, ident, operation_key=key, **values)
        if payload and set(payload) - {"operation_key"}:
            raise WorkspaceAPIError("This action does not accept extra fields.")
        return fn(token, ident, operation_key=key)
