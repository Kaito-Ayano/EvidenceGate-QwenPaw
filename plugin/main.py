# -*- coding: utf-8 -*-
"""QwenPaw public-SDK adapter for EvidenceGate.

The host adapter only registers tools, validates top-level arguments and maps
core results to ToolResult. All audit logic lives in core.py.
"""
from __future__ import annotations

import json
from typing import Any

from qwenpaw.plugins import PluginContext
from qwenpaw.plugins.tools import ToolContext, ToolResult, ToolSpec

import core


def _json_result(payload: dict[str, Any], *, is_error: bool = False) -> ToolResult:
    return ToolResult.text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        is_error=is_error,
    )


def _error(code: str, message: str) -> ToolResult:
    return _json_result({"ok": False, "error": {"code": code, "message": message}}, is_error=True)


def _claim_resolution_error(arguments: dict[str, Any]) -> None:
    if arguments.get("claim") is None and not str(arguments.get("claim_id") or "").strip():
        raise core.CoreError("MISSING_ARGUMENT", "Provide claim_id or claim.")


async def get_claim(call: ToolContext, arguments: dict[str, Any]) -> ToolResult:
    """Load the bundled synthetic claim dossier for a claim id."""
    try:
        claim_id = str(arguments.get("claim_id") or "").strip()
        if not claim_id:
            raise core.CoreError("MISSING_ARGUMENT", "claim_id is required.")
        return _json_result(core.get_claim_payload(claim_id))
    except core.CoreError as exc:
        return _json_result(exc.to_dict(), is_error=True)


async def evaluate_expense_rules(call: ToolContext, arguments: dict[str, Any]) -> ToolResult:
    """Run deterministic red-line, policy-exception and evidence-gap rules."""
    try:
        _claim_resolution_error(arguments)
        claim = arguments.get("claim")
        claim_id = arguments.get("claim_id")
        raw_case_type = arguments.get("case_type")
        if claim is not None:
            if raw_case_type is not None and raw_case_type not in ("claim", "audit_procedure", "request"):
                raise core.CoreError(
                    "INVALID_ARGUMENTS",
                    "case_type must be one of: claim, audit_procedure, request.",
                )
            resolved_claim, default_case_type = core.resolve_claim(claim=claim)
            case_type = str(raw_case_type or default_case_type or "claim")
        else:
            resolved_claim, case_type = core.resolve_claim(claim_id=claim_id)
        precheck = core.evaluate_precheck(resolved_claim, case_type)
        return _json_result({"ok": True, **precheck})
    except core.CoreError as exc:
        return _json_result(exc.to_dict(), is_error=True)


async def lookup_company_policy(call: ToolContext, arguments: dict[str, Any]) -> ToolResult:
    """Find controlled DemoCo policies by exact policy id or topic."""
    try:
        result = core.lookup_policy(
            policy_id=arguments.get("policy_id"),
            topic=arguments.get("topic"),
            top_k=arguments.get("top_k", 3),
        )
        return _json_result(result)
    except core.CoreError as exc:
        return _json_result(exc.to_dict(), is_error=True)


async def retrieve_standard(call: ToolContext, arguments: dict[str, Any]) -> ToolResult:
    """Retrieve accounting or auditing standards from one controlled domain."""
    try:
        result = core.retrieve_standard(
            domain=arguments.get("domain"),
            query=arguments.get("query"),
            top_k=arguments.get("top_k", 3),
        )
        return _json_result(result)
    except core.CoreError as exc:
        return _json_result(exc.to_dict(), is_error=True)


async def verify_citations(call: ToolContext, arguments: dict[str, Any]) -> ToolResult:
    """Verify citation existence, domain/slot fit, applicability and evidence."""
    try:
        _claim_resolution_error(arguments)
        claim = arguments.get("claim") if arguments.get("claim") is not None else None
        if claim is not None:
            resolved_claim, _ = core.resolve_claim(claim=claim)
        else:
            resolved_claim, _ = core.resolve_claim(claim_id=arguments.get("claim_id"))
        citations = arguments.get("citations")
        if not isinstance(citations, list):
            raise core.CoreError("INVALID_ARGUMENTS", "citations must be an array.")
        verification = core.verify_citations(citations, resolved_claim)
        return _json_result(
            {
                "ok": True,
                "claim_id": resolved_claim.get("claim_id"),
                **verification,
            }
        )
    except core.CoreError as exc:
        return _json_result(exc.to_dict(), is_error=True)


async def check_scope_boundary(call: ToolContext, arguments: dict[str, Any]) -> ToolResult:
    """Refuse requests for statutory audit opinions, tax confirmations or legal advice."""
    try:
        request_text = arguments.get("request_text")
        if not isinstance(request_text, str) or not request_text.strip():
            raise core.CoreError("MISSING_ARGUMENT", "request_text is required.")
        return _json_result({"ok": True, **core.check_scope_boundary(request_text)})
    except core.CoreError as exc:
        return _json_result(exc.to_dict(), is_error=True)


async def build_review_packet(call: ToolContext, arguments: dict[str, Any]) -> ToolResult:
    """Run the controlled pre-audit plan and return an evidence review packet."""
    try:
        claim_id = str(arguments.get("claim_id") or "").strip()
        if not claim_id:
            raise core.CoreError("MISSING_ARGUMENT", "claim_id is required.")
        return _json_result(core.build_review_packet(claim_id))
    except core.CoreError as exc:
        return _json_result(exc.to_dict(), is_error=True)


class Plugin:
    def register(self, context: PluginContext) -> None:
        context.register_tool(
            ToolSpec(
                name="get_claim",
                description=(
                    "Load the bundled synthetic DemoCo claim dossier for a claim id. "
                    "Read-only; no expected answers are returned."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "claim_id": {"type": "string", "minLength": 1},
                    },
                    "required": ["claim_id"],
                    "additionalProperties": False,
                },
                handler=get_claim,
                enabled=True,
                icon="📄",
                timeout=10.0,
            )
        )
        context.register_tool(
            ToolSpec(
                name="evaluate_expense_rules",
                description=(
                    "Run deterministic red-line, policy-exception and evidence-gap rules. "
                    "Pass a bundled claim_id or a claim object; model output cannot override these rules."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "claim_id": {"type": "string", "minLength": 1},
                        "claim": {
                            "type": "object",
                            "description": "Optional caller-supplied claim JSON; used instead of claim_id.",
                        },
                        "case_type": {
                            "type": "string",
                            "enum": ["claim", "audit_procedure", "request"],
                            "default": "claim",
                            "description": "Optional case type for a caller-supplied claim object. Ignored when claim_id resolves a bundled claim, which uses its stored case type.",
                        },
                    },
                    "additionalProperties": False,
                },
                handler=evaluate_expense_rules,
                enabled=True,
                icon="🚦",
                timeout=10.0,
            )
        )
        context.register_tool(
            ToolSpec(
                name="lookup_company_policy",
                description=(
                    "Find controlled DemoCo company policies by exact policy_id or topic. "
                    "Internal approval limits are not ISA 320 materiality."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "topic": {"type": "string"},
                        "policy_id": {"type": "string"},
                        "top_k": {"type": "integer", "minimum": 1, "maximum": 5, "default": 3},
                    },
                    "additionalProperties": False,
                },
                handler=lookup_company_policy,
                enabled=True,
                icon="📘",
                timeout=10.0,
            )
        )
        context.register_tool(
            ToolSpec(
                name="retrieve_standard",
                description=(
                    "Retrieve controlled accounting (IFRS/IAS) or auditing (ISA) cards. "
                    "domain is mandatory; there is no cross-domain fallback."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "domain": {"type": "string", "enum": ["accounting", "auditing"]},
                        "query": {"type": "string", "minLength": 1},
                        "top_k": {"type": "integer", "minimum": 1, "maximum": 3, "default": 3},
                    },
                    "required": ["domain", "query"],
                    "additionalProperties": False,
                },
                handler=retrieve_standard,
                enabled=True,
                icon="📚",
                timeout=10.0,
            )
        )
        context.register_tool(
            ToolSpec(
                name="verify_citations",
                description=(
                    "Deterministically verify each citation: library presence, domain/slot match, "
                    "policy existence, applicability and evidence presence. Does not judge semantic entailment."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "claim_id": {"type": "string", "minLength": 1},
                        "claim": {
                            "type": "object",
                            "description": "Optional caller-supplied claim JSON; used instead of claim_id.",
                        },
                        "citations": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "slot": {
                                        "type": "string",
                                        "enum": ["accounting", "auditing", "policy", "evidence"],
                                    },
                                    "id": {"type": "string", "minLength": 1},
                                },
                                "required": ["slot", "id"],
                                "additionalProperties": False,
                            },
                        },
                    },
                    "required": ["citations"],
                    "additionalProperties": False,
                },
                handler=verify_citations,
                enabled=True,
                icon="🔗",
                timeout=10.0,
            )
        )
        context.register_tool(
            ToolSpec(
                name="check_scope_boundary",
                description=(
                    "Test whether a request asks for a statutory audit opinion, tax confirmation/advice "
                    "or legal advice. Such requests are out of scope."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "request_text": {"type": "string", "minLength": 1},
                    },
                    "required": ["request_text"],
                    "additionalProperties": False,
                },
                handler=check_scope_boundary,
                enabled=True,
                icon="🛡️",
                timeout=10.0,
            )
        )
        context.register_tool(
            ToolSpec(
                name="build_review_packet",
                description=(
                    "Run the controlled pre-audit plan for a bundled claim and return one evidence packet: "
                    "suggested status, red lines, citations, verification, gaps and human-decision flag. "
                    "Never approves a claim automatically."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "claim_id": {"type": "string", "minLength": 1},
                    },
                    "required": ["claim_id"],
                    "additionalProperties": False,
                },
                handler=build_review_packet,
                enabled=True,
                icon="🧾",
                timeout=15.0,
            )
        )


plugin = Plugin()