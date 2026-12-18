"""Helpers for tests that need an explicitly approved factory binding."""
from __future__ import annotations

from typing import Any

from ai_earn.product_factory import ProductFactory
from ai_earn.product_specifications import ProductSpecificationEngine


def acknowledge_disclosed_fit(
    engine: ProductSpecificationEngine, token: str, specification: dict[str, Any], *, operation_prefix: str
) -> dict[str, Any]:
    """Confirm the disclosed fit for an approved revision before generating.

    Generation refuses a blocking revision until its disclosed fit is
    acknowledged, so every generation helper goes through this. A fully supported
    revision needs no acknowledgment and is returned unchanged.
    """
    from ai_earn.product_fit import to_acknowledgment_fit
    from ai_earn.product_specifications import _normalize_current_fit

    blocking = _normalize_current_fit(
        to_acknowledgment_fit(engine.fit_evaluation(token, specification["id"]))
    )
    if not blocking:
        return specification
    return engine.acknowledge_fit(
        token,
        specification["id"],
        revision_id=specification["revision_id"],
        content_hash=specification["content_hash"],
        blocking_requirements=[
            {"requirement_id": requirement_id, **entry}
            for requirement_id, entry in blocking.items()
        ],
        confirmed=True,
        operation_key=operation_prefix + "_fit_ack",
    )


def approved_specification(
    auth: Any,
    state: Any,
    token: str,
    product_id: str,
    product_type: str,
    *,
    operation_prefix: str,
    idea: str | None = None,
    idea_id: str | None = None,
    research_report_id: str | None = None,
    patch: dict[str, Any] | None = None,
    research_engine: Any | None = None,
    factory: ProductFactory | None = None,
) -> tuple[ProductSpecificationEngine, dict[str, Any]]:
    target = "Consultants and small teams"
    brief = idea or f"Create a practical {product_type.replace('_', ' ')} for {target} with examples, checklists, and clear first steps."
    active_factory = factory or ProductFactory(auth, state)
    engine = ProductSpecificationEngine(
        auth,
        state,
        research_engine=research_engine,
        product_factory=active_factory,
    )
    engine.set_fit_evaluator_from_module()
    result = engine.create(
        token,
        idea=brief,
        product_type=product_type,
        product_id=product_id,
        idea_id=idea_id,
        research_report_id=research_report_id,
        operation_key=operation_prefix + "_create",
    )
    if patch:
        result = engine.patch(
            token,
            result["id"],
            patch=patch,
            operation_key=operation_prefix + "_edit",
            expected_revision_id=result["revision_id"],
            expected_hash=result["content_hash"],
        )
    result = engine.approve(
        token,
        result["id"],
        revision_id=result["revision_id"],
        content_hash=result["content_hash"],
        confirmed=True,
        operation_key=operation_prefix + "_approve",
    )
    result = acknowledge_disclosed_fit(
        engine, token, result, operation_prefix=operation_prefix
    )
    return engine, result


def approved_factory_job(
    auth: Any,
    state: Any,
    token: str,
    product_id: str,
    product_type: str,
    *,
    operation_prefix: str,
    idea_id: str | None = None,
    research_report_id: str | None = None,
    patch: dict[str, Any] | None = None,
    research_engine: Any | None = None,
    factory: ProductFactory | None = None,
) -> tuple[ProductSpecificationEngine, dict[str, Any], dict[str, Any]]:
    active_factory = factory or ProductFactory(auth, state)
    engine, spec = approved_specification(
        auth,
        state,
        token,
        product_id,
        product_type,
        operation_prefix=operation_prefix,
        idea_id=idea_id,
        research_report_id=research_report_id,
        patch=patch,
        research_engine=research_engine,
        factory=active_factory,
    )
    job = engine.queue_factory_job(
        token,
        spec["id"],
        revision_id=spec["revision_id"],
        content_hash=spec["content_hash"],
        operation_key=operation_prefix + "_queue",
    )
    return engine, spec, job
