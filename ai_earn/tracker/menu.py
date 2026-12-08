"""Tracker menu — orchestrates dispatch to domain handlers.

Extracted from tracker_cli._menu (P1-1). This module coordinates menu state
and delegates every choice to a focused tracker handler module.
"""

from ai_earn.auth import AccessDenied
from ai_earn.communications import CommunicationError
from ai_earn.customers import CustomerError
from ai_earn.financial_assertions import FinancialAssertionError
from ai_earn.followups import FollowupError
from ai_earn.invoices import InvoiceError
from ai_earn.payment_providers import ProviderError
from ai_earn.ai_assistant import ApprovalError, AssistantError, ToolError
from ai_earn.analytics import AnalyticsError
from ai_earn.service_workspace import ServiceWorkspaceError
from ai_earn.product_workspace import ProductWorkspaceError
from ai_earn.crm import CRMError
from ai_earn.opportunities import OpportunityError
from ai_earn.ledger import LedgerError
from ai_earn.products import ProductError
from ai_earn.services import ServiceError
from ai_earn.state_storage import StateStorageError
from ai_earn.connectors import ConnectorError as ConnError

from .helpers import _read

_WORKSPACE_CHOICES = frozenset({str(i) for i in range(49, 59)})
_PRODUCT_WS_CHOICES = frozenset({str(i) for i in range(62, 73)})
_CRM_CHOICES = frozenset({str(i) for i in range(73, 83)})
_CONNECTOR_CHOICES = frozenset({"46", "47", "48"})


def _menu(
    service,
    token,
    stdin,
    out,
    opportunities=None,
    services=None,
    portfolio=None,
    products=None,
    customers=None,
    communications=None,
    ledger=None,
    followups=None,
    invoices=None,
    provider_orders=None,
    ai_assistant=None,
    analytics=None,
    workspace_pkgs=None,
    workspace_reqs=None,
    workspace_atts=None,
    proposals=None,
    customer_requests=None,
    service_editor=None,
    service_templates=None,
    portfolio_pres=None,
    product_ideas=None,
    product_validations=None,
    market_research=None,
    pricing_suggestions=None,
    product_versions=None,
    product_files=None,
    product_deliverables=None,
    product_sales=None,
    product_docs=None,
    product_editor=None,
    crm_notes=None,
    crm_requirements=None,
    crm_orders=None,
    crm_projects=None,
    crm_comm_approvals=None,
    crm_outbound=None,
    crm_comms=None,
    crm_timeline=None,
    crm_profile=None,
    crm_csv=None,
):
    out.write("Local tracker: all entries are UNVERIFIED. No payment processing or settlement.\n")
    has_opp = opportunities is not None
    has_svc = services is not None and portfolio is not None
    has_prod = products is not None
    has_cust = customers is not None
    has_comm = communications is not None
    has_ledger = ledger is not None
    has_follow = followups is not None
    has_inv = invoices is not None
    has_prov = provider_orders is not None
    has_ai = ai_assistant is not None
    has_an = analytics is not None
    has_conn = analytics is not None
    has_workspace = workspace_pkgs is not None
    has_prod_ws = product_ideas is not None
    has_crm = crm_notes is not None

    extras = []
    if has_opp:
        extras.append("Opportunities v15 (5-8)")
    if has_svc:
        extras.append("Services v16 (9-12)")
    if has_prod and has_cust:
        extras.append("Products/Customers v17 (13-18)")
    elif has_prod:
        extras.append("Products v17 (13-15)")
    elif has_cust:
        extras.append("Customers v17 (16-18)")
    if has_comm and has_ledger:
        extras.append("Comms/Ledger v18 (19-22)")
    elif has_comm:
        extras.append("Comms v18 (19-21)")
    elif has_ledger:
        extras.append("Ledger v18 (22)")
    if has_follow:
        extras.append("Followups v19 (23-25) + CSV 26-27" if has_cust else "Followups v19 (23-25)")
    if has_inv:
        extras.append("Invoices v20 (28-30)")
    if has_prov:
        extras.append("Provider v21 (31-33 sandbox)")
    if has_ai:
        extras.append("AI v22 (34-41)")
    if has_an:
        extras.append("Analytics v22 (42-45)")
    if has_conn:
        extras.append("Connectors v22 (46-48)")
    if has_workspace:
        extras.append("Service Workspace v25 (49-58)")
    if has_prod_ws:
        extras.append("Product Workspace v26 (62-72)")
    if has_crm:
        extras.append("CRM v27 (73-82)")
    if extras:
        out.write("Financial (1-4), " + ", ".join(extras) + " available.\n")

    segments = ["1 Add financial  2 List financial  3 Advance financial  4 Withdraw financial"]
    if has_opp:
        segments.append("5 Add opportunity  6 List opps  7 Manage opp  8 Ranked")
    if has_svc:
        segments.append("9 Add service  10 List services  11 Manage service  12 Portfolio")
    if has_prod:
        segments.append("13 Add product  14 List products  15 Manage product")
    if has_cust:
        segments.append("16 Add customer  17 List customers  18 Manage customer")
    if has_comm:
        segments.append("19 Add comm  20 List comms  21 Manage comm")
    if has_ledger:
        segments.append("22 Ledger")
    if has_follow:
        segments.append("23 Add followup  24 List followups  25 Manage followup")
        if has_cust:
            segments.append("26 Import CSV  27 Export CSV")
    if has_inv:
        segments.append("28 Add invoice  29 List invoices  30 Manage invoice")
    if has_prov:
        segments.append("31 Add provider order  32 List provider orders  33 Webhook")
    if has_ai:
        segments.append("34 List tools  35 Request approval  36 List approvals  37 Decide approval")
        segments.append("38 Revoke approval  39 AI chat (draft)  40 Emergency stop/clear  41 Execution disabled (preview only)")
    if has_an:
        segments.append("42 Analytics summary  43 Funnel  44 MRR monthly  45 Export CSV")
    if has_conn:
        segments.append("46 List connectors  47 Fetch Gmail/Drive/GitHub  48 Import via connector")
    if has_workspace:
        segments.append("49 Edit service  50 Packages  51 Requirements  52 Attachments")
        segments.append("53 Create proposal  54 AI draft proposal  55 List/Manage proposals")
        segments.append("56 Customer requests  57 Templates  58 Portfolio presentation")
    if has_prod_ws:
        segments.append("62 Ideas  63 Validations  64 Market research (AI)  65 Pricing (AI)")
        segments.append("66 Versions  67 Files  68 Sales (verified)  69 Deliverables")
        segments.append("70 Documentation (AI)  71 Edit product  72 Product status")
    if has_crm:
        segments.append("73 Profile  74 Notes  75 Requirements  76 Communications+Approval  77 Follow-ups")
        segments.append("78 Orders  79 Projects history  80 Timeline  81 Outbound workflow  82 CSV")

    prompt = "\n" + " | ".join(segments) + "  0 Sign out\nChoice: "
    legacy_prompt = "\n1 Add opportunity  2 List entries  3 Advance stage  4 Withdraw  0 Sign out\nChoice: "
    has_any_extra = any((has_opp, has_svc, has_prod, has_cust, has_comm, has_ledger, has_follow, has_inv, has_prov))

    while True:
        choice = _read(stdin, out, prompt if has_any_extra else legacy_prompt).strip()
        try:
            if choice == "0":
                return
            if choice == "1":
                from .financial import handle_add
                handle_add(service, token, stdin, out)
            elif choice == "2":
                from .financial import handle_list
                handle_list(service, token, stdin, out)
            elif choice in {"3", "4"}:
                from .financial import handle_advance_or_withdraw
                handle_advance_or_withdraw(service, token, choice, stdin, out)
            elif has_opp and choice in {"5", "6", "7", "8"}:
                from .opportunities import handle_create, handle_list, handle_manage, handle_ranked
                {"5": handle_create, "6": handle_list, "7": handle_manage, "8": handle_ranked}[choice](opportunities, token, stdin, out)
            elif has_svc and choice in {"9", "10", "11"}:
                from .services import handle_add_service, handle_list_services, handle_manage_service
                {"9": handle_add_service, "10": handle_list_services, "11": handle_manage_service}[choice](services, token, stdin, out)
            elif has_svc and choice == "12":
                from .services import handle_portfolio
                handle_portfolio(services, portfolio, token, stdin, out)
            elif has_prod and choice in {"13", "14", "15"}:
                from .products import handle_add_product, handle_list_products, handle_manage_product
                {"13": handle_add_product, "14": handle_list_products, "15": handle_manage_product}[choice](products, token, stdin, out)
            elif has_cust and choice in {"16", "17", "18"}:
                from .customers import handle_add_customer, handle_list_customers, handle_manage_customer
                {"16": handle_add_customer, "17": handle_list_customers, "18": handle_manage_customer}[choice](customers, token, stdin, out)
            elif has_comm and choice in {"19", "20", "21"}:
                from .communications import handle_add_comm, handle_list_comms, handle_manage_comm
                {"19": handle_add_comm, "20": handle_list_comms, "21": handle_manage_comm}[choice](communications, token, stdin, out)
            elif has_ledger and choice == "22":
                from .ledger import handle_ledger
                handle_ledger(ledger, token, stdin, out)
            elif has_follow and choice in {"23", "24", "25"}:
                from .followups import handle_add_followup, handle_list_followups, handle_manage_followup
                {"23": handle_add_followup, "24": handle_list_followups, "25": handle_manage_followup}[choice](followups, token, stdin, out)
            elif has_follow and has_cust and choice in {"26", "27"}:
                from .followups import handle_import_csv, handle_export_csv
                {"26": handle_import_csv, "27": handle_export_csv}[choice](customers, token, stdin, out)
            elif has_inv and choice in {"28", "29", "30"}:
                from .invoices import handle_add_invoice, handle_list_invoices, handle_manage_invoice
                {"28": handle_add_invoice, "29": handle_list_invoices, "30": handle_manage_invoice}[choice](invoices, token, stdin, out)
            elif has_prov and choice in {"31", "32", "33"}:
                from .providers import handle_add_provider, handle_list_providers, handle_webhook
                {"31": handle_add_provider, "32": handle_list_providers, "33": handle_webhook}[choice](provider_orders, token, stdin, out)
            elif has_ai and choice in {"34", "35", "36", "37", "38", "39", "40", "41"}:
                from .ai import (
                    handle_ai_chat,
                    handle_decide_approval,
                    handle_emergency,
                    handle_execute_tool,
                    handle_list_approvals,
                    handle_list_tools,
                    handle_request_approval,
                    handle_revoke_approval,
                )
                {
                    "34": handle_list_tools,
                    "35": handle_request_approval,
                    "36": handle_list_approvals,
                    "37": handle_decide_approval,
                    "38": handle_revoke_approval,
                    "39": handle_ai_chat,
                    "40": handle_emergency,
                    "41": handle_execute_tool,
                }[choice](ai_assistant, token, stdin, out)
            elif has_an and choice in {"42", "43", "44", "45"}:
                from .analytics import handle_export_analytics, handle_funnel, handle_mrr, handle_summary
                {"42": handle_summary, "43": handle_funnel, "44": handle_mrr, "45": handle_export_analytics}[choice](analytics, token, stdin, out)
            elif has_conn and choice in _CONNECTOR_CHOICES:
                from .connectors import handle_connectors
                handle_connectors(choice, token, stdin, out, opportunities=opportunities)
            elif has_workspace and choice in _WORKSPACE_CHOICES:
                from .workspace import handle_workspace
                handle_workspace(
                    choice, token, stdin, out,
                    services=services, workspace_pkgs=workspace_pkgs, workspace_reqs=workspace_reqs,
                    workspace_atts=workspace_atts, proposals=proposals, customer_requests=customer_requests,
                    service_editor=service_editor, service_templates=service_templates, portfolio_pres=portfolio_pres,
                )
            elif has_prod_ws and choice in _PRODUCT_WS_CHOICES:
                from .product_workspace import handle_product_workspace
                handle_product_workspace(
                    choice, token, stdin, out,
                    products=products, product_ideas=product_ideas, product_validations=product_validations,
                    market_research=market_research, pricing_suggestions=pricing_suggestions,
                    product_versions=product_versions, product_files=product_files,
                    product_deliverables=product_deliverables, product_sales=product_sales,
                    product_docs=product_docs, product_editor=product_editor,
                )
            elif has_crm and choice in _CRM_CHOICES:
                from .crm import handle_crm
                handle_crm(
                    choice, token, stdin, out,
                    crm_notes=crm_notes, crm_requirements=crm_requirements, crm_orders=crm_orders,
                    crm_projects=crm_projects, crm_comm_approvals=crm_comm_approvals,
                    crm_outbound=crm_outbound, crm_comms=crm_comms, crm_timeline=crm_timeline,
                    crm_profile=crm_profile, crm_csv=crm_csv,
                )
            else:
                parts = ["0 Sign out", "1-4 financial"]
                if has_opp:
                    parts.append("5-8 opps")
                if has_svc:
                    parts.append("9-12 services/portfolio")
                if has_prod:
                    parts.append("13-15 products")
                if has_cust:
                    parts.append("16-18 customers")
                if has_comm:
                    parts.append("19-21 comms")
                if has_ledger:
                    parts.append("22 ledger")
                if has_follow:
                    parts.append("23-25 followups")
                    if has_cust:
                        parts.append("26-27 CSV")
                if has_inv:
                    parts.append("28-30 invoices")
                if has_prov:
                    parts.append("31-33 provider(sandbox)")
                if has_ai:
                    parts.append("34-41 AI (sandbox)")
                if has_an:
                    parts.append("42-45 Analytics")
                if has_conn:
                    parts.append("46-48 Connectors (stub)")
                if has_workspace:
                    parts.append("49-58 Service Workspace")
                if has_prod_ws:
                    parts.append("62-72 Product Workspace (v26)")
                if has_crm:
                    parts.append("73-82 CRM v27 (profile/notes/req/comm approval/orders/projects/timeline/workflow/CSV)")
                out.write("Choose " + ", ".join(parts) + ".\n")
        except (
            FinancialAssertionError, OpportunityError, ServiceError, ProductError,
            CustomerError, CommunicationError, LedgerError, FollowupError,
            InvoiceError, ProviderError, ApprovalError, AssistantError, ToolError,
            AnalyticsError, ConnError, ValueError, StateStorageError,
            ServiceWorkspaceError, ProductWorkspaceError, CRMError,
        ) as exc:
            out.write(str(exc) + "\n")
        except AccessDenied as exc:
            out.write(str(exc) + "\n")
