import unittest
from ai_earn.workspace_api import WorkspaceAPI

class StubDomain:
    def __init__(self): self.calls = []
    def __getattr__(self, name):
        def call(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            if name == "list":
                return [{"id": "record-1", "title": "Example"}]
            if name == "get":
                return {"id": args[1], "title": "Example"}
            return "record-1"
        return call

class WorkspaceAPITests(unittest.TestCase):
    def setUp(self):
        self.api = WorkspaceAPI.__new__(WorkspaceAPI)
        self.domain = StubDomain()
        for name in ("opportunities","services","service_editor","proposals","customers","products","tasks","orders","invoices","payments","expenses","ledger","customer_projects","customer_notes","customer_requirements"):
            setattr(self.api, name, self.domain)

    def test_create_delegates_to_domain_and_passes_idempotency_key(self):
        status, body = self.api.dispatch("POST", "/api/v1/workspace/services", "session",
            {"title":"Excel cleanup","scope":"CSV cleanup","deliverable":"Clean workbook","price_paise":150000,"revisions":2},
            operation_key="client-key-123")
        self.assertEqual(status, 201)
        self.assertEqual(body["data"]["id"], "record-1")
        name, args, kwargs = self.domain.calls[-1]
        self.assertEqual((name, args), ("create", ("session",)))
        self.assertEqual(kwargs["operation_key"], "client-key-123")

    def test_list_returns_domain_rows_and_count(self):
        status, body = self.api.dispatch("GET", "/api/v1/workspace/services", "session", query="limit=20")
        self.assertEqual(status, 200)
        self.assertEqual(body["data"]["items"][0]["id"], "record-1")
        self.assertEqual(body["data"]["count"], 1)

    def test_order_list_returns_owner_scoped_domain_rows(self):
        status, body = self.api.dispatch("GET", "/api/v1/workspace/orders", "session", query="limit=20")
        self.assertEqual(status, 200)
        self.assertEqual(body["data"]["items"][0]["id"], "record-1")
        self.assertEqual(body["data"]["count"], 1)
        self.assertEqual(self.domain.calls[-1][0], "list")

    def test_rejects_unknown_fields_before_calling_domain(self):
        before = len(self.domain.calls)
        status, body = self.api.dispatch("POST", "/api/v1/workspace/customers", "session",
            {"name":"Alice","contact":"alice@example.com","source":"manual","owner_id":"victim"})
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "invalid_request")
        self.assertEqual(len(self.domain.calls), before)

    def test_action_delegates_to_existing_state_machine(self):
        status, body = self.api.dispatch("POST", "/api/v1/workspace/products/product-1/actions/publish",
            "session", {}, operation_key="publish-key-123")
        self.assertEqual(status, 200)
        self.assertEqual(body["data"]["action"], "publish")
        name, args, kwargs = self.domain.calls[-1]
        self.assertEqual((name, args), ("publish", ("session","product-1")))
        self.assertEqual(kwargs["operation_key"], "publish-key-123")

    def test_service_patch_uses_service_editor(self):
        status, body = self.api.dispatch("PATCH", "/api/v1/workspace/services/service-1",
            "session", {"title":"Updated"}, operation_key="update-key-123")
        self.assertEqual(status, 200)
        self.assertTrue(body["data"]["updated"])
        name, args, kwargs = self.domain.calls[-1]
        self.assertEqual((name, args), ("update", ("session","service-1")))
        self.assertEqual(kwargs["title"], "Updated")


    def test_project_creation_links_task_to_customer(self):
        self.api.customers = self.domain
        self.api.customer_projects = self.domain
        self.api.tasks = self.domain
        status, body = self.api.dispatch("POST", "/api/v1/workspace/projects", "session",
            {"customer_id":"customer-1","title":"Client website","priority":7},
            operation_key="project-key-123")
        self.assertEqual(status, 201)
        self.assertEqual([x[0] for x in self.domain.calls[-3:]], ["get","create","link"])
        self.assertEqual(self.domain.calls[-2][2]["priority"], 7)
        self.assertEqual(self.domain.calls[-1][1][1:3], ("customer-1","record-1"))

    def test_project_list_uses_customer_project_domain(self):
        self.api.customer_projects = self.domain
        status, body = self.api.dispatch("GET", "/api/v1/workspace/projects", "session", query="limit=10")
        self.assertEqual(status, 200)
        self.assertEqual(self.domain.calls[-1][0], "list_all")

    def test_customer_notes_and_requirements_delegate_to_crm(self):
        self.api.customer_notes = self.domain
        self.api.customer_requirements = self.domain
        status, _ = self.api.dispatch("POST", "/api/v1/workspace/customers/c1/notes", "session",
            {"note":"Prefers email"}, operation_key="note-key-123")
        self.assertEqual(status, 201)
        self.assertEqual(self.domain.calls[-1][0], "add")
        status, _ = self.api.dispatch("POST", "/api/v1/workspace/customers/c1/requirements", "session",
            {"requirement":"Responsive website"}, operation_key="req-key-123")
        self.assertEqual(status, 201)
        self.assertEqual(self.domain.calls[-1][0], "add")

    def test_project_action_uses_project_task_state_machine(self):
        status, body = self.api.dispatch("POST",
            "/api/v1/workspace/projects/task-1/actions/submit_for_review", "session", {},
            operation_key="project-action-123")
        self.assertEqual(status, 200)
        self.assertEqual(body["data"]["action"], "submit_for_review")
        name, args, kwargs = self.domain.calls[-1]
        self.assertEqual((name, args), ("submit_for_review", ("session", "task-1")))
        self.assertEqual(kwargs["operation_key"], "project-action-123")

    def test_project_action_rejects_unknown_transition(self):
        before = len(self.domain.calls)
        status, body = self.api.dispatch("POST",
            "/api/v1/workspace/projects/task-1/actions/delete", "session", {},
            operation_key="project-action-456")
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "invalid_request")
        self.assertEqual(len(self.domain.calls), before)

    def test_unimplemented_resources_are_not_exposed(self):
        status, body = self.api.dispatch("POST", "/api/v1/workspace/security", "session", {})
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "invalid_request")

    def test_followups_and_communications_crud_and_actions(self):
        self.api.followups = self.domain
        self.api.communications = self.domain
        status, body = self.api.dispatch(
            "POST", "/api/v1/workspace/followups", "session",
            {"customer_id": "cust-1", "due_at": 1700000000, "note": "Check in"},
            operation_key="followup-key-1",
        )
        self.assertEqual(status, 201)
        self.assertEqual(body["data"]["id"], "record-1")
        status, body = self.api.dispatch(
            "POST", "/api/v1/workspace/followups/f1/actions/complete", "session", {},
            operation_key="followup-complete-1",
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["data"]["action"], "complete")
        status, body = self.api.dispatch(
            "POST", "/api/v1/workspace/communications", "session",
            {"customer_id": "cust-1", "channel": "email", "body": "Proposal link"},
            operation_key="comm-key-1",
        )
        self.assertEqual(status, 201)
        before = len(self.domain.calls)
        status, body = self.api.dispatch(
            "POST", "/api/v1/workspace/communications/c1/actions/send", "session", {},
            operation_key="comm-send-missing-confirmation",
        )
        self.assertEqual(status, 400)
        self.assertIn("does not transmit", body["error"]["message"])
        self.assertEqual(len(self.domain.calls), before)
        status, body = self.api.dispatch(
            "POST", "/api/v1/workspace/communications/c1/actions/send", "session", {"sent_externally": True},
            operation_key="comm-send-1",
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["data"]["action"], "send")
        self.assertEqual(self.domain.calls[-1][0], "sent")

    def test_proposal_submission_must_be_manually_confirmed(self):
        self.api.proposals = self.domain
        before = len(self.domain.calls)
        status, body = self.api.dispatch(
            "POST", "/api/v1/workspace/proposals/p1/actions/send", "session", {},
            operation_key="proposal-send-missing-confirmation",
        )
        self.assertEqual(status, 400)
        self.assertIn("does not send proposals", body["error"]["message"])
        self.assertEqual(len(self.domain.calls), before)
        status, body = self.api.dispatch(
            "POST",
            "/api/v1/workspace/proposals/p1/actions/send",
            "session",
            {"submitted_externally": True, "submission_ref": "ticket-7"},
            operation_key="proposal-send-1",
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["data"]["action"], "send")
        self.assertEqual(self.domain.calls[-1][0], "send")
        self.assertEqual(self.domain.calls[-1][2]["submission_ref"], "ticket-7")

    def test_opportunity_archive_and_invoice_lifecycle_actions(self):
        status, body = self.api.dispatch(
            "POST", "/api/v1/workspace/opportunities/opp-1/actions/archived", "session", {},
            operation_key="opp-arch-1",
        )
        self.assertEqual(status, 200)
        self.assertEqual(self.domain.calls[-1][0], "archived")
        self.assertEqual(self.domain.calls[-1][1], ("session", "opp-1"))
        for verb in ("paid", "overdue", "void"):
            status, body = self.api.dispatch(
                "POST", f"/api/v1/workspace/invoices/inv-1/actions/{verb}", "session", {},
                operation_key=f"inv-{verb}-1",
            )
            self.assertEqual(status, 200)
            self.assertEqual(body["data"]["action"], verb)

    def test_readonly_endpoints_reject_mutations(self):
        for route in ("onboarding", "audit", "analytics", "diagnostics", "portfolio"):
            status, body = self.api.dispatch("POST", f"/api/v1/workspace/{route}", "session", {})
            self.assertEqual(status, 405)
            self.assertEqual(body["error"]["code"], "method_not_allowed")

    def test_product_ideas_and_docs_routes(self):
        self.api.product_ideas = self.domain
        self.api.product_docs = self.domain
        status, body = self.api.dispatch(
            "POST", "/api/v1/workspace/product-ideas", "session",
            {"title": "Ledger Pack", "description": "Track offline receipts"},
            operation_key="idea-key-1234",
        )
        self.assertEqual(status, 201)
        status, body = self.api.dispatch(
            "POST", "/api/v1/workspace/product-ideas/idea-1/actions/validate", "session", {},
            operation_key="idea-val-1234",
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["data"]["action"], "validate")
        status, body = self.api.dispatch(
            "POST", "/api/v1/workspace/products/prod-1/ai-docs", "session",
            {"prompt": "Draft readme"},
            operation_key="docs-key-1234",
        )
        self.assertEqual(status, 201)
        self.assertEqual(self.domain.calls[-2][0], "generate_ai_draft")
        self.assertEqual(self.domain.calls[-1][0], "get")

if __name__ == "__main__":
    unittest.main()
