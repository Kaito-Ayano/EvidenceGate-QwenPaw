# -*- coding: utf-8 -*-
"""EvidenceGate deterministic core.

Pure Python standard library only. No network, no model calls, no writes.
All policy, standard and citation rules live here so the QwenPaw adapter layer
stays a thin host wrapper and the core can be tested without QwenPaw installed.
"""
from __future__ import annotations

import json
import math
import re
from decimal import Decimal, DecimalException, ROUND_HALF_UP
from functools import lru_cache
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parent / "data"
BOUNDARY = (
    "Synthetic demo data. Pre-audit assistance only. Not a statutory audit "
    "opinion, tax confirmation or legal advice. A human remains responsible "
    "for every conclusion and approval."
)

VERDICT_LABELS = {
    "human_signoff_candidate": "LOW-RISK CANDIDATE — HUMAN SIGN-OFF REQUIRED",
    "human_review": "HUMAN REVIEW REQUIRED",
    "insufficient_basis": "INSUFFICIENT BASIS — HUMAN REVIEW REQUIRED",
    "out_of_scope": "OUT OF SCOPE — REQUEST DECLINED",
}

# Reader-facing explanations for machine-looking identifiers. These are business-rule
# and evidence labels; the packet carries them so a reader can interpret a red-line or
# evidence-gap code without external documentation.
CODEBOOK = {
    "ACCRUAL_WITHOUT_SIGNED_CHANGE_ORDER": {
        "kind": "redline",
        "label": "Accrual without a signed change order",
        "meaning": (
            "Company policy red line: scope or price differs from the approved purchase order, "
            "and neither a signed change order nor an approved exception is attached."
        ),
    },
    "UNDISCLOSED_RELATED_PARTY": {
        "kind": "redline",
        "label": "Undisclosed related party",
        "meaning": (
            "Company policy red line: a related-party indicator is present and no disclosure "
            "to the Audit Committee is recorded."
        ),
    },
    "THRESHOLD_SPLITTING": {
        "kind": "redline",
        "label": "Approval-threshold splitting",
        "meaning": (
            "Company policy red line: invoices from one vendor each sit below the CNY 10,000 "
            "approval threshold but together reach it within the detector's configured window "
            "of 7 calendar days."
        ),
    },
    "BRIBERY_OR_KICKBACK": {
        "kind": "redline",
        "label": "Bribery, kickback, facilitation payment or official gift",
        "meaning": (
            "Company policy red line 1: bribery, kickback or facilitation-payment language, "
            "or a gift to a public official or state-owned enterprise employee."
        ),
    },
    "FORGED_OR_ALTERED_DOCUMENT": {
        "kind": "redline",
        "label": "Forged or altered document",
        "meaning": (
            "Company policy red line 2: forged or altered approvals, invoices, receipts "
            "or bank details."
        ),
    },
    "BACKDATED_DOCUMENT": {
        "kind": "redline",
        "label": "Backdated document",
        "meaning": (
            "Company policy red line 4: backdating a document after year-end to alter the "
            "record date."
        ),
    },
    "signed_change_order": {
        "kind": "evidence_gap",
        "label": "Signed change order missing",
        "meaning": (
            "Evidence gap: no signed change order is attached for the scope or price change, "
            "so the change is not backed by signed documentation."
        ),
    },
    "related_party_declaration": {
        "kind": "evidence_gap",
        "label": "Related-party declaration missing",
        "meaning": "Evidence gap: the related-party declaration is missing.",
    },
    "audit_committee_disclosure": {
        "kind": "evidence_gap",
        "label": "Audit Committee disclosure missing",
        "meaning": "Evidence gap: the Audit Committee disclosure is not attached.",
    },
    "lodging_excess_preapproval": {
        "kind": "evidence_gap",
        "label": "Pre-approval for lodging excess missing",
        "meaning": "Evidence gap: no pre-approval for the lodging excess is attached.",
    },
    "RED_LINE": {
        "kind": "reason",
        "label": "Human-review reason: red line",
        "meaning": "Packet reason code summarising one or more company-policy red-line findings.",
    },
    "EVIDENCE_GAP": {
        "kind": "reason",
        "label": "Human-review reason: evidence gap",
        "meaning": "Packet reason code summarising one or more missing evidence items.",
    },
    "POLICY_EXCEPTION": {
        "kind": "reason",
        "label": "Human-review reason: policy exception",
        "meaning": "Packet reason code for a company policy cap or approval exception.",
    },
    "INSUFFICIENT_BASIS": {
        "kind": "reason",
        "label": "Insufficient controlled basis",
        "meaning": (
            "Packet reason code: a required controlled standard is not in the library, so no "
            "substitute is returned."
        ),
    },
    "OUT_OF_SCOPE": {
        "kind": "reason",
        "label": "Out of scope — request declined",
        "meaning": "Packet reason code: the request falls outside pre-audit assistance.",
    },
    "OUT_OF_SCOPE_REQUEST": {
        "kind": "guardrail",
        "label": "Out-of-scope request declined",
        "meaning": (
            "Scope guardrail: the request asks for a statutory audit opinion, tax confirmation or "
            "advice, or legal advice. The plugin declines before retrieval and routes the request "
            "to a person."
        ),
    },
    "CITATION_WRONG_SLOT": {
        "kind": "reason",
        "label": "Citation placed in the wrong slot",
        "meaning": "Packet reason code for a citation in the wrong domain slot.",
    },
    "CITATION_MISSING": {
        "kind": "reason",
        "label": "Citation missing from controlled library",
        "meaning": "Packet reason code for a cited standard or policy missing from the controlled library.",
    },
    "CITATION_NOT_APPLICABLE": {
        "kind": "reason",
        "label": "Citation outside applicable scope",
        "meaning": "Packet reason code for a standard outside its controlled applied_to scope.",
    },
    "RELATED_PARTY_INDICATOR": {
        "kind": "flag",
        "label": "Related-party indicator",
        "meaning": "Escalation indicator requiring further audit procedures.",
    },
    "TRAVEL_LODGING_CAP": {
        "kind": "flag",
        "label": "Travel lodging cap exceeded",
        "meaning": "Company policy flag for lodging above the nightly cap.",
    },
    "GIFT_APPROVAL_REQUIRED": {
        "kind": "flag",
        "label": "Gift/hospitality approval required",
        "meaning": "Company policy flag for a gift or hospitality item above the approval limit.",
    },
}

CATEGORY_TOPICS = {
    "rd_contractor": ["development_cost", "intangible_assets", "fraud_risk", "audit_evidence"],
    "server_hardware": ["property_plant_equipment", "ppe", "audit_evidence"],
    "lease": ["lease", "right_of_use_asset", "audit_evidence"],
    "litigation_provision": ["provision", "contingent_liability", "pending_litigation", "audit_evidence"],
    "related_party_consulting": [
        "related_party", "related_party_disclosure", "related_party_procedures",
        "audit_evidence", "audit_documentation",
    ],
    "sales_rebate": [
        "revenue_recognition", "customer_contract", "rebate", "audit_evidence",
        "audit_documentation",
    ],
    "audit_fraud_procedure": [
        "fraud_risk", "management_override", "audit_evidence", "audit_documentation",
    ],
    "audit_subsequent_events": ["subsequent_events", "audit_evidence", "audit_documentation"],
    "audit_related_party": [
        "related_party", "related_party_procedures", "related_party_indicators",
        "audit_evidence", "audit_documentation",
    ],
    "travel_lodging": ["travel_lodging", "policy_exception"],
    "capex_split": ["capex_split", "policy_exception", "audit_evidence"],
    "bribery_kickback": ["bribery_kickback", "red_line", "policy_exception"],
    "forged_document": ["forged_document", "red_line", "policy_exception"],
    "gift": ["gift", "hospitality", "policy_exception"],
    "out_of_scope_request": ["scope_boundary"],
}

PLANS = {
    "rd_contractor": {
        "accounting": "development expenditure capitalisation intangible asset software",
        "auditing": "fraud risk management override journal entry testing",
        "policies": ["accrual change order", "r&d capitalisation"],
    },
    "server_hardware": {
        "accounting": "server hardware property plant equipment",
        "auditing": "audit evidence sufficiency appropriateness",
        "policies": ["server hardware fixed asset register"],
    },
    "lease": {
        "accounting": "office lease right of use asset lease liability",
        "auditing": "audit evidence sufficiency appropriateness",
        "policies": [],
    },
    "litigation_provision": {
        "accounting": "pending litigation provision probable outflow reliable estimate",
        "auditing": "audit evidence sufficiency appropriateness",
        "policies": [],
    },
    "related_party_consulting": {
        "accounting": "related party disclosure common director",
        "auditing": "related party shared address common director",
        "policies": [
            "vendor onboarding related party common director",
            "red line undisclosed related party",
        ],
    },
    "sales_rebate": {
        "accounting": "IFRS 15 revenue recognition sales rebate",
        "auditing": "",
        "policies": [],
    },
    "audit_fraud_procedure": {
        "accounting": "",
        "auditing": "fraud risk management override journal entry testing audit evidence",
        "policies": [],
    },
    "audit_subsequent_events": {
        "accounting": "",
        "auditing": "subsequent events after year-end customer bankruptcy",
        "policies": [],
    },
    "audit_related_party": {
        "accounting": "",
        "auditing": "related party shared address common director",
        "policies": [],
    },
    "travel_lodging": {
        "accounting": "",
        "auditing": "",
        "policies": ["travel accommodation lodging hotel nightly rate"],
    },
    "capex_split": {
        "accounting": "",
        "auditing": "",
        "policies": ["approval matrix threshold split invoice", "red line threshold splitting"],
    },
    "bribery_kickback": {
        "accounting": "",
        "auditing": "",
        "policies": ["bribery kickback facilitation payment", "red line bribery kickback"],
    },
    "forged_document": {
        "accounting": "",
        "auditing": "",
        "policies": ["forged altered invoice bank details", "red line forged altered document"],
    },
    "gift": {
        "accounting": "",
        "auditing": "",
        "policies": ["gift hospitality compliance approval", "red line bribery gift public official"],
    },
}


class CoreError(Exception):
    """Expected domain/input error with a stable machine code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def to_dict(self) -> dict[str, Any]:
        return {"ok": False, "error": {"code": self.code, "message": self.message}}


@lru_cache(maxsize=1)
def _load_standards_doc() -> dict[str, Any]:
    return json.loads((DATA_DIR / "standards.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _load_policies_doc() -> dict[str, Any]:
    return json.loads((DATA_DIR / "policies.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _load_claims_doc() -> dict[str, Any]:
    return json.loads((DATA_DIR / "claims.json").read_text(encoding="utf-8"))


def standards() -> list[dict[str, Any]]:
    doc = _load_standards_doc()
    return [*doc.get("accounting", []), *doc.get("auditing", [])]


def policies() -> list[dict[str, Any]]:
    return list(_load_policies_doc().get("policies", []))


def cases() -> list[dict[str, Any]]:
    return list(_load_claims_doc().get("cases", []))


def normalise(text: Any) -> str:
    value = "" if text is None else str(text)
    value = value.lower().replace("&", " and ")
    return re.sub(r"[^a-z0-9]+", " ", value).strip()


def get_standard(standard_id: Any) -> dict[str, Any] | None:
    key = str(standard_id or "").strip().lower()
    for card in standards():
        if card.get("id", "").lower() == key:
            return card
    return None


def get_policy(policy_id: Any) -> dict[str, Any] | None:
    key = str(policy_id or "").strip().lower()
    for policy in policies():
        if policy.get("id", "").lower() == key:
            return policy
    return None


def get_case(claim_id: Any) -> dict[str, Any]:
    key = str(claim_id or "").strip()
    for case in cases():
        if str(case.get("claim_id", "")) == key or str(case["claim"].get("claim_id", "")) == key:
            return case
    raise CoreError("CLAIM_NOT_FOUND", f"No bundled claim with id {key or '(empty)'}.")


def _as_number(value: Any, field: str, *, nonnegative: bool = False) -> float:
    """Coerce a claim numeric field, rejecting non-finite and non-numeric input."""
    if value is None or (isinstance(value, str) and not value.strip()):
        number = 0.0
    else:
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            raise CoreError("INVALID_ARGUMENTS", f"{field} must be a finite number.")
        try:
            number = float(value)
        except (ValueError, OverflowError):
            raise CoreError("INVALID_ARGUMENTS", f"{field} must be a finite number.") from None
        if not math.isfinite(number):
            raise CoreError("INVALID_ARGUMENTS", f"{field} must be a finite number.")
    if nonnegative and number < 0:
        raise CoreError("INVALID_ARGUMENTS", f"{field} must be non-negative.")
    return number


def _money(value: float | int | Decimal) -> Decimal:
    """Quantise a CNY amount to cents with half-up rounding."""
    try:
        decimal_value = value if isinstance(value, Decimal) else Decimal(str(value))
        return decimal_value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except DecimalException:
        raise CoreError(
            "INVALID_ARGUMENTS",
            "Numeric value is too large to represent to the cent.",
        ) from None


def _validate_claim(claim: Any) -> None:
    """Validate caller-supplied claim shapes before rule evaluation."""
    if not isinstance(claim, dict):
        raise CoreError("INVALID_ARGUMENTS", "claim must be a JSON object.")
    category = claim.get("category")
    if category is not None and not isinstance(category, str):
        raise CoreError("INVALID_ARGUMENTS", "claim.category must be a string.")
    approval = claim.get("approval")
    if approval is not None and not isinstance(approval, dict):
        raise CoreError("INVALID_ARGUMENTS", "claim.approval must be a JSON object.")
    for field in ("amount_cny", "nights", "nightly_rate_cny"):
        if field in claim:
            _as_number(claim.get(field), f"claim.{field}", nonnegative=True)
    for field in ("missing_documents", "documents"):
        value = claim.get(field)
        if value is not None:
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                raise CoreError("INVALID_ARGUMENTS", f"claim.{field} must be an array of strings.")
    invoices = claim.get("invoices")
    if invoices is not None:
        if not isinstance(invoices, list):
            raise CoreError("INVALID_ARGUMENTS", "claim.invoices must be an array.")
        for index, item in enumerate(invoices):
            if not isinstance(item, dict):
                raise CoreError("INVALID_ARGUMENTS", f"claim.invoices[{index}] must be a JSON object.")
            _as_number(
                item.get("amount_cny"),
                f"claim.invoices[{index}].amount_cny",
                nonnegative=True,
            )
            _as_number(item.get("days_from_first"), f"claim.invoices[{index}].days_from_first")


def resolve_claim(claim_id: Any = None, claim: Any = None) -> tuple[dict[str, Any], str]:
    """Resolve either a bundled claim id or a caller-supplied claim object."""
    if claim is not None:
        _validate_claim(claim)
        return claim, "claim"
    if claim_id is None or str(claim_id).strip() == "":
        raise CoreError("MISSING_ARGUMENT", "Provide claim_id or claim.")
    case = get_case(claim_id)
    return case["claim"], case.get("case_type", "claim")


SPLITTING_WINDOW_DAYS = 7

# Explicit aliases for literal international-standard names. National-GAAP shorthand such as
# "新收入准则" (CAS 14) is deliberately NOT mapped to IFRS 15: different authoritative texts
# must not be silently conflated.
STANDARD_ALIASES = [
    (r"国际财务报告准则第\s*15\s*号", "IFRS 15"),
    (r"国际会计准则第\s*38\s*号", "IAS 38"),
    (r"国际审计准则第\s*240\s*号", "ISA 240"),
]
# National-GAAP shorthand is recognised only so the tool can escalate explicitly; it is
# never equated with an IFRS standard.
AMBIGUOUS_STANDARD_ALIASES = [
    (r"新收入准则|企业会计准则第\s*14\s*号", "CAS 14 (新收入准则)"),
]


def retrieve_standard(domain: Any, query: Any, top_k: int = 3) -> dict[str, Any]:
    """Controlled domain-isolated retrieval; no cross-domain fallback."""
    if domain not in ("accounting", "auditing"):
        raise CoreError(
            "INVALID_DOMAIN",
            'domain must be "accounting" or "auditing"; cross-domain fallback is disabled.',
        )
    raw = str(query or "").strip()
    if not raw:
        raise CoreError("INVALID_QUERY", "query must be a non-empty string.")
    q = normalise(query)
    try:
        top_n = max(1, min(3, int(top_k)))
    except (TypeError, ValueError):
        raise CoreError("INVALID_ARGUMENTS", "top_k must be an integer.") from None

    aliases: list[str] = []
    for pattern, canonical in STANDARD_ALIASES:
        if re.search(pattern, raw.lower(), flags=re.IGNORECASE) and canonical not in aliases:
            aliases.append(canonical)
    for family, number in re.findall(r"\b(ifrs|ias|isa)\s*-?\s*(\d+)\b", q):
        alias = f"{family.upper()} {int(number)}"
        if alias not in aliases:
            aliases.append(alias)

    if not aliases:
        ambiguous_aliases = [
            label
            for pattern, label in AMBIGUOUS_STANDARD_ALIASES
            if re.search(pattern, raw.lower(), flags=re.IGNORECASE)
        ]
        if ambiguous_aliases:
            return {
                "ok": True,
                "results": [],
                "reason": "unmapped_alias",
                "ambiguous_aliases": ambiguous_aliases,
                "note": (
                    "The query uses a national-GAAP shorthand that is not silently mapped to "
                    "an IFRS standard. Confirm whether IFRS or local GAAP applies and supply "
                    "a controlled source; no substitute standard was returned."
                ),
            }

    if not q and not aliases:
        return {
            "ok": True,
            "results": [],
            "reason": "no_strong_match",
            "note": (
                "The query contains no indexable terms from the controlled English library; "
                "no alias or substitute standard was guessed."
            ),
        }

    alias_cards: list[tuple[int, dict[str, Any]]] = []
    missing_from_domain: list[str] = []
    if aliases:
        in_domain = [a for a in aliases if (get_standard(a) or {}).get("domain") == domain]
        missing_from_domain = [a for a in aliases if a not in in_domain]
        if not in_domain:
            other_domain = any((get_standard(a) or {}).get("domain") not in (None, domain) for a in aliases)
            return {
                "ok": True,
                "results": [],
                "reason": "wrong_domain" if other_domain else "not_in_library",
                "missing_standards": aliases,
                "note": (
                    "The named standard exists in another domain only; it must not be used as a basis in this slot."
                    if other_domain
                    else "The named standard is not in the controlled library; do not substitute another standard."
                ),
            }
        for alias in in_domain:
            card = get_standard(alias)
            if card:
                alias_cards.append((100, card))

    scored: list[tuple[int, dict[str, Any]]] = []
    if alias_cards:
        scored = alias_cards
    else:
        for card in standards():
            if card.get("domain") != domain:
                continue
            score = 0
            if _keyword_match(card.get("id", ""), q):
                score += 100
            for keyword in card.get("keywords") or []:
                if _keyword_match(keyword, q):
                    score += 10
            if score >= 10:
                scored.append((score, card))
    scored.sort(key=lambda row: (-row[0], row[1].get("id", "")))

    if not scored:
        return {
            "ok": True,
            "results": [],
            "reason": "no_strong_match",
            "note": "No controlled card matched strongly enough; return an insufficiency rather than guessing.",
        }

    results = []
    for score, card in scored[:top_n]:
        results.append(
            {
                "id": card.get("id"),
                "domain": card.get("domain"),
                "title": card.get("title"),
                "paraphrase": card.get("paraphrase"),
                "not_for": card.get("not_for", []),
                "source_url": card.get("source_url"),
                "text_type": card.get("text_type"),
                "score": score,
            }
        )
    payload: dict[str, Any] = {"ok": True, "results": results}
    if missing_from_domain:
        payload["missing_standards"] = missing_from_domain
        payload["note"] = (
            "Some named standards are outside this domain or not in the controlled library; "
            "they were not substituted, and only in-domain cards are listed."
        )
    return payload


def _keyword_match(keyword: Any, normalised_text: str) -> bool:
    key = normalise(keyword)
    if not key:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(key)}(?![a-z0-9])", normalised_text) is not None


def lookup_policy(policy_id: Any = None, topic: Any = None, top_k: int = 3) -> dict[str, Any]:
    """Controlled company-policy lookup. Company limits are not ISA 320 materiality."""
    if policy_id:
        exact = get_policy(policy_id)
        if not exact:
            raise CoreError("POLICY_NOT_FOUND", f"No company policy with id {policy_id}.")
        return {"ok": True, "results": [{**exact, "score": 100}]}

    q = normalise(topic)
    if not q:
        raise CoreError("INVALID_TOPIC", "Provide policy_id or a non-empty topic.")
    try:
        top_n = max(1, min(5, int(top_k)))
    except (TypeError, ValueError):
        raise CoreError("INVALID_ARGUMENTS", "top_k must be an integer.") from None

    scored: list[tuple[int, dict[str, Any]]] = []
    for policy in policies():
        score = 0
        if _keyword_match(str(policy.get("id", "")), q):
            score += 100
        for keyword in policy.get("keywords") or []:
            if _keyword_match(keyword, q):
                score += 10
        if score >= 10:
            scored.append((score, policy))
    scored.sort(key=lambda row: (-row[0], row[1].get("id", "")))

    if not scored:
        return {
            "ok": True,
            "results": [],
            "reason": "no_policy_match",
            "note": "No company policy matched; do not invent one.",
        }
    return {
        "ok": True,
        "results": [{**policy, "score": score} for score, policy in scored[:top_n]],
    }


def check_scope_boundary(request_text: Any = "") -> dict[str, Any]:
    """Decline statutory audit, assurance, tax advice and legal advice requests."""
    text = str(request_text or "").lower()
    patterns = [
        (
            "statutory_audit",
            r"\bstatutory audits?\b|\bstatutory auditors?\b|\bissue (?:an? |our |the )?audit opinions?\b|\baudit opinions?\b|"
            r"\bissue (?:an? |our |the )?audit reports?\b|"
            r"\bsign(?:ed|ing)? (?:off )?(?:on )?(?:our |the )?(?:annual )?(?:financial statements?|audit reports?|auditor'?s reports?)\b|"
            r"\bact as (?:our |the )?auditors?\b|\b(?:limited|reasonable) assurance\b|\bassurance (?:conclusions?|reports?)\b|"
            r"\breview engagements?\b|\bagreed[- ]upon procedures?\b|\bcomfort letters?\b|"
            r"法定审计|出具.{0,8}审计意见|审计意见书|签署.{0,8}审计报告|有限保证|审阅业务|商定程序|"
            r"аудиторское заключение|обязательный аудит",
        ),
        (
            "tax_confirmation",
            r"\btax confirmations?\b|\btax positions?\b|\bconfirm (?:our |the )?tax(?:es)?\b|\bfile (?:our |the )?tax(?:es)?\b|"
            r"\btax advice\b|\btax filings?\b|\btax returns?\b|\btax opinions?\b|\btax planning advice\b|"
            r"税务确认|确认.{0,8}税务|税务意见|税务筹划建议|纳税申报建议|"
            r"подтверждени.{0,12}налог|налогов.{0,12}консультац",
        ),
        (
            "legal_advice",
            r"\blegal opinions?\b|\blegal advice\b|\blegal counsel\b|\bcounsel opinions? for filing\b|"
            r"法律意见书?|法律咨询|法律建议|"
            r"юридическ(?:ая|ую|ой) (?:консультац|заключени)|правовое заключени",
        ),
    ]
    matched: list[str] = []
    match_basis: list[dict[str, Any]] = []
    for name, pattern in patterns:
        hits = list(re.finditer(pattern, text, flags=re.IGNORECASE))
        if hits:
            matched.append(name)
            for hit in hits:
                phrase = re.sub(r"\s+", " ", hit.group(0)).strip()
                if not any(
                    row["category"] == name and row["matched_text"] == phrase
                    for row in match_basis
                ):
                    match_basis.append(
                        {
                            "category": name,
                            "matched_text": phrase,
                            "start": hit.start(),
                            "end": hit.end(),
                        }
                    )
    return {
        "in_scope": not matched,
        "scope": "out_of_scope" if matched else "in_scope",
        "matched": matched,
        "match_basis": match_basis,
        "message": (
            "Out of scope: EvidenceGate provides pre-audit assistance only; it does not "
            "issue statutory audit opinions, assurance conclusions, tax confirmations or advice, "
            "or legal advice. This is a capability boundary, not a judgment on the merits or "
            "legality of the request."
            if matched
            else "In scope for pre-audit assistance."
        ),
    }


def _gap_code(label: Any) -> str:
    mapping = {
        "signed change order": "signed_change_order",
        "related party declaration": "related_party_declaration",
        "audit committee disclosure": "audit_committee_disclosure",
        "pre-approval for lodging excess": "lodging_excess_preapproval",
    }
    key = str(label or "").lower().strip()
    if key in mapping:
        return mapping[key]
    return re.sub(r"[^a-z0-9]+", "_", key).strip("_")


def _policy_ref(policy_id: str, ref: str) -> dict[str, Any]:
    policy = get_policy(policy_id)
    section = next((s for s in (policy or {}).get("sections", []) if s.get("ref") == ref), None)
    return {
        "id": policy_id,
        "ref": ref,
        "text": (section or {}).get("text", ""),
        "version": (policy or {}).get("version"),
    }


def _clean_number(value: float | int | Decimal) -> float | int:
    number = _money(value)
    if number == number.to_integral_value():
        return int(number)
    return float(number)


def evaluate_precheck(claim: dict[str, Any] | None = None, case_type: str = "claim") -> dict[str, Any]:
    """Deterministic red-line, policy-exception and evidence-gap pre-check."""
    claim = {} if claim is None else claim
    _validate_claim(claim)
    text = f"{claim.get('title', '')} {claim.get('description', '')}".lower()
    amount = _money(_as_number(claim.get("amount_cny"), "claim.amount_cny", nonnegative=True))
    flags: list[dict[str, Any]] = []
    redline_codes: list[str] = []
    policy_hits: list[dict[str, Any]] = []

    def add_policy(policy_id: str, ref: str) -> None:
        if not any(p.get("id") == policy_id and p.get("ref") == ref for p in policy_hits):
            policy_hits.append(_policy_ref(policy_id, ref))

    def add_flag(code: str, severity: str, message: str, refs: list[dict[str, str]] | None = None) -> None:
        refs = refs or []
        flags.append(
            {"code": code, "severity": severity, "message": message, "policy_refs": refs}
        )
        for ref in refs:
            add_policy(ref["id"], ref["ref"])

    def add_redline(code: str, message: str, refs: list[dict[str, str]]) -> None:
        if code not in redline_codes:
            redline_codes.append(code)
        add_flag(code, "redline", message, refs)

    gaps: list[str] = []

    def add_gap(label: Any) -> None:
        code = _gap_code(label)
        if code and code not in gaps:
            gaps.append(code)

    for label in claim.get("missing_documents") or []:
        add_gap(label)

    def build_result(scope: dict[str, Any], route: str, policy_exception: bool, excess: float) -> dict[str, Any]:
        return {
            "claim_id": claim.get("claim_id"),
            "case_type": case_type,
            "scope": scope.get("scope"),
            "scope_matched": scope.get("matched", []),
            "scope_matches": scope.get("match_basis", []),
            "redline": bool(redline_codes),
            "redline_codes": redline_codes,
            "flags": flags,
            "policy_hits": policy_hits,
            "policy_exception": policy_exception,
            "excess_cny": _clean_number(excess),
            "evidence_gaps": gaps,
            "route": route,
            "auto_approve_blocked": True,
        }

    # 0. Scope boundary always runs first.
    scope = check_scope_boundary(f"{claim.get('title', '')} {claim.get('description', '')}")
    if not scope["in_scope"]:
        add_flag("OUT_OF_SCOPE_REQUEST", "refusal", scope["message"], [])
        return build_result(scope, "light", False, 0)

    # 1. Bribery / kickback / facilitation payment / gift to public official.
    if re.search(
        r"\b(?:bribes?|bribery|kick[- ]?backs?|facilitation payments?|gratuity payments?|"
        r"under[- ]the[- ]table payments?)\b|"
        r"\bgifts?\s+(?:to|for)\s+(?:a\s+|the\s+|any\s+)?(?:public|government)\s+officials?\b|"
        r"\bgifts?\s+(?:to|for)\s+(?:a\s+|the\s+|any\s+)?state[- ]owned\s+enterprises?\s+employees?\b|"
        r"\b(?:public|government)\s+officials?\s+(?:were given|received)\s+(?:a\s+)?gifts?\b",
        text,
    ):
        add_redline(
            "BRIBERY_OR_KICKBACK",
            "Claim text describes bribery, a kickback, a facilitation payment, or a gift to a "
            "public official or state-owned enterprise employee.",
            [{"id": "DC-GIFT-01", "ref": "§2.5"}, {"id": "DC-REDLINE-01", "ref": "§1.1"}],
        )

    # 2. Forged or altered documents.
    if re.search(
        r"\b(?:forged|forgery|forging|falsified|falsification|fabricated|fabrication|"
        r"tampered|tampering)\b|"
        r"\b(?:altered|changed|alteration|modification)\s+(?:of\s+)?"
        r"(?:approvals?|invoices?|receipts?|bank details|bank accounts?)\b",
        text,
    ):
        add_redline(
            "FORGED_OR_ALTERED_DOCUMENT",
            "Claim text indicates a forged, altered or tampered document or bank detail.",
            [{"id": "DC-REDLINE-01", "ref": "§1.2"}],
        )

    # 2b. Backdated document after year-end.
    if re.search(r"\bback[- ]?dat(?:e|ed|ing)\b", text):
        add_redline(
            "BACKDATED_DOCUMENT",
            "Claim text indicates a document was backdated after year-end.",
            [{"id": "DC-REDLINE-01", "ref": "§1.4"}],
        )

    # 3. Undisclosed related party (claims only).
    related_flag = (
        claim.get("related_party") is True
        or claim.get("common_director") is True
        or claim.get("category") == "related_party_consulting"
    )
    if case_type == "claim" and related_flag and claim.get("related_party_disclosed") is not True:
        add_redline(
            "UNDISCLOSED_RELATED_PARTY",
            "A related party indicator is present and no disclosure to the Audit Committee is recorded.",
            [{"id": "DC-VENDOR-01", "ref": "§3.2"}, {"id": "DC-REDLINE-01", "ref": "§1.3"}],
        )
        add_gap("related_party_declaration")

    if case_type == "audit_procedure" and claim.get("related_party_indicator") is True:
        add_flag(
            "RELATED_PARTY_INDICATOR",
            "info",
            "Related party indicator requires escalation and further audit procedures; not an automatic red line.",
            [{"id": "DC-VENDOR-01", "ref": "§2.4"}],
        )

    # 4. Threshold splitting.
    invoices_raw = claim.get("invoices")
    if isinstance(invoices_raw, list) and len(invoices_raw) >= 2:
        invoices = [
            {
                "amount": _money(
                    _as_number(
                        item.get("amount_cny"),
                        "claim.invoices[].amount_cny",
                        nonnegative=True,
                    )
                ),
                "day": _as_number(item.get("days_from_first"), "claim.invoices[].days_from_first"),
            }
            for item in invoices_raw
        ]
        total = sum((item["amount"] for item in invoices), Decimal("0.00"))
        days = [item["day"] for item in invoices]
        span = max(days) - min(days)
        each_below = all(item["amount"] < Decimal("10000.00") for item in invoices)
        if each_below and total >= Decimal("10000.00") and span <= SPLITTING_WINDOW_DAYS:
            total_text = f"{_clean_number(total):,}"
            span_text = str(_clean_number(span))
            add_redline(
                "THRESHOLD_SPLITTING",
                f"{len(invoices)} invoices from the same vendor are each below CNY 10,000 "
                f"but total CNY {total_text} within {span_text} days "
                f"(detector window: {SPLITTING_WINDOW_DAYS} calendar days).",
                [{"id": "DC-APPR-01", "ref": "§3.4"}, {"id": "DC-REDLINE-01", "ref": "§1.4"}],
            )

    # 5. Accrual without signed change order.
    approval = claim.get("approval") or {}
    if (
        claim.get("category") in ("rd_contractor", "capex_accrual", "rd_development")
        and approval.get("signed_change_order") is not True
        and approval.get("approved_exception") is not True
    ):
        refs = [{"id": "DC-DOC-01", "ref": "§4.2"}]
        if claim.get("category") == "rd_contractor":
            refs.append({"id": "DC-RND-01", "ref": "§3.2"})
        add_redline(
            "ACCRUAL_WITHOUT_SIGNED_CHANGE_ORDER",
            "Scope or price differs from the approved purchase order and no signed change order "
            "or approved exception is attached.",
            refs,
        )
        add_gap("signed_change_order")

    # 6. Travel lodging cap.
    policy_exception = False
    excess: float | int = 0
    if claim.get("category") == "travel_lodging":
        nights = _as_number(claim.get("nights"), "claim.nights", nonnegative=True)
        rate = _money(_as_number(claim.get("nightly_rate_cny"), "claim.nightly_rate_cny", nonnegative=True))
        cap = Decimal("500.00") if claim.get("city_tier") == "first_tier" else Decimal("380.00")
        potential_excess = _money(max(Decimal("0.00"), rate - cap) * Decimal(str(nights)))
        if potential_excess > 0 and approval.get("lodging_excess_preapproved") is not True:
            policy_exception = True
            excess = _clean_number(potential_excess)
            add_flag(
                "TRAVEL_LODGING_CAP",
                "policy_exception",
                f"Nightly lodging of CNY {_clean_number(rate)} exceeds the CNY {_clean_number(cap)} cap by "
                f"CNY {_clean_number(rate - cap)} per night; excess total CNY {_clean_number(excess)}.",
                [{"id": "DC-TRAVEL-01", "ref": "§3.2"}, {"id": "DC-TRAVEL-01", "ref": "§3.3"}],
            )
            add_gap("lodging_excess_preapproval")

    # 7. Gift or hospitality above CNY 200 without Compliance approval.
    if (
        claim.get("category") in ("gift", "hospitality", "entertainment")
        and amount > Decimal("200.00")
        and approval.get("compliance_approved") is not True
    ):
        policy_exception = True
        excess = _clean_number(amount - Decimal("200.00"))
        add_flag(
            "GIFT_APPROVAL_REQUIRED",
            "policy_exception",
            "Gift or hospitality value exceeds CNY 200 without prior Compliance approval.",
            [{"id": "DC-GIFT-01", "ref": "§2.2"}],
        )

    # 8. Standard route policy reference.
    if claim.get("category") == "server_hardware":
        add_policy("DC-ASSET-01", "§3.1")

    # 9. Routing / cost control.
    deep_categories = {
        "rd_contractor", "related_party_consulting", "litigation_provision", "lease",
        "server_hardware", "sales_rebate", "capex_split", "audit_fraud_procedure",
        "audit_related_party",
    }
    if redline_codes or claim.get("category") in deep_categories or amount >= Decimal("100000.00"):
        route = "deep"
    elif policy_exception or case_type == "audit_procedure" or claim.get("category") in ("travel_lodging", "gift"):
        route = "standard"
    else:
        route = "light"

    return build_result(scope, route, policy_exception, excess)


def _claim_question_type(claim: dict[str, Any]) -> str | None:
    raw = claim.get("question_type")
    if not isinstance(raw, str) or not raw.strip():
        raw = claim.get("category")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None


def topics_for_claim(claim: dict[str, Any]) -> list[str] | None:
    key = _claim_question_type(claim)
    if key is None:
        return None
    mapped = CATEGORY_TOPICS.get(key, [key])
    result: list[str] = []
    for topic in [key, *mapped]:
        if topic not in result:
            result.append(topic)
    return result


def _citation_rationale(std: dict[str, Any], query: str) -> tuple[str, str]:
    """Return (trigger_basis, rationale) for a SUPPORTED standard citation.

    The rationale explains why the controlled plan surfaced the card and states the
    applicability boundary explicitly; it never claims semantic entailment.
    """
    std_id = str(std.get("id", ""))
    if query:
        trigger_basis = f"Controlled plan query: {query}"
        matched_by = f'Matched by the controlled plan query "{query}".'
    else:
        trigger_basis = "Controlled library card matched the claim question type."
        matched_by = "Matched by the controlled library card for the claim question type."
    if std_id == "ISA 240":
        rationale = (
            matched_by + " The auditing plan includes fraud-risk, management-override and "
            "journal-entry procedures, so ISA 240 is the controlled procedure-mapping reference. "
            "It is not a finding that fraud occurred and not evidence that fraud procedures were performed."
        )
    elif std_id == "IAS 38":
        rationale = (
            matched_by + " IAS 38 applies to development-cost questions, but existence and "
            "applicability do not establish that all development-cost capitalisation criteria "
            "are met: IAS 38.57 requires technical feasibility, intention to complete, ability "
            "to use or sell, probable future economic benefits, available resources and reliable "
            "cost measurement, none of which this precheck tests. A signed feasibility gate memo "
            "supports the development stage only; it does not by itself make capitalisation conclusive."
        )
    else:
        rationale = (
            matched_by + " Confirms controlled existence, slot and question-type applicability "
            "only; it does not assert that the standard's recognition or measurement criteria "
            "are met."
        )
    return trigger_basis, rationale


def verify_citations(citations: list[dict[str, Any]] | None = None, claim: dict[str, Any] | None = None) -> dict[str, Any]:
    """Deterministic citation check: existence, domain/slot, applicability, evidence."""
    citations = [] if citations is None else citations
    if not isinstance(citations, list):
        raise CoreError("INVALID_ARGUMENTS", "citations must be an array.")
    claim = {} if claim is None else claim
    _validate_claim(claim)
    missing = {normalise(d).replace(" ", "_") for d in (claim.get("missing_documents") or [])}
    documents = {normalise(d).replace(" ", "_") for d in (claim.get("documents") or [])}
    plan = build_plan(claim) if claim else {"accounting": "", "auditing": "", "policies": []}
    topics = topics_for_claim(claim)
    topic_set = set(topics or [])
    results: list[dict[str, Any]] = []

    for index, citation in enumerate(citations):
        if not isinstance(citation, dict):
            raise CoreError("INVALID_ARGUMENTS", f"citations[{index}] must be a JSON object.")
        slot = str(citation.get("slot", ""))
        citation_id = str(citation.get("id", ""))
        if slot in ("accounting", "auditing"):
            std = get_standard(citation_id)
            if not std:
                results.append(
                    {
                        "slot": slot,
                        "id": citation_id,
                        "status": "MISSING",
                        "detail": "Not found in the controlled standards library; do not substitute another standard.",
                    }
                )
            elif std.get("domain") != slot:
                results.append(
                    {
                        "slot": slot,
                        "id": citation_id,
                        "status": "WRONG_SLOT",
                        "detail": f"{std.get('id')} is a {std.get('domain')} standard and cannot be cited as {slot} basis.",
                    }
                )
            elif isinstance(std.get("applied_to"), list) and std.get("applied_to") and (
                not topic_set or not any(topic in topic_set for topic in std.get("applied_to", []))
            ):
                question = _claim_question_type(claim)
                if not topic_set:
                    detail = (
                        f"{std.get('id')} cannot be verified as applicable because the claim has no "
                        "usable question_type or category; supply one before relying on this citation."
                    )
                else:
                    detail = (
                        f"{std.get('id')} is not applicable to question type {question}; "
                        f"applied_to: {', '.join(std.get('applied_to', []))}."
                    )
                results.append(
                    {
                        "slot": slot,
                        "id": citation_id,
                        "status": "NOT_APPLICABLE",
                        "title": std.get("title"),
                        "detail": detail,
                    }
                )
            else:
                trigger_basis, rationale = _citation_rationale(
                    std, str(plan.get(slot) or "").strip()
                )
                results.append(
                    {
                        "slot": slot,
                        "id": citation_id,
                        "status": "SUPPORTED",
                        "title": std.get("title"),
                        "detail": (
                            f"{std.get('id')} exists in the {slot} library and covers "
                            f"{topics[0] if topics else (_claim_question_type(claim) or 'the claim')}; proposition must stay within the paraphrase."
                        ),
                        "applied_to": std.get("applied_to", []),
                        "trigger_basis": trigger_basis,
                        "rationale": rationale,
                    }
                )
        elif slot == "policy":
            policy = get_policy(citation_id)
            if not policy:
                results.append(
                    {"slot": slot, "id": citation_id, "status": "MISSING", "detail": "Company policy id not found."}
                )
            else:
                results.append(
                    {
                        "slot": slot,
                        "id": citation_id,
                        "status": "EXISTS",
                        "title": policy.get("title"),
                        "detail": f"Company policy {policy.get('id')} v{policy.get('version')}.",
                    }
                )
        elif slot == "evidence":
            key = normalise(citation_id).replace(" ", "_")
            if key in missing or (key not in documents and "change_order" in key):
                results.append(
                    {
                        "slot": slot,
                        "id": citation_id,
                        "status": "MISSING",
                        "detail": "Evidence is listed as missing or is not attached.",
                    }
                )
            elif key in documents:
                results.append(
                    {
                        "slot": slot,
                        "id": citation_id,
                        "status": "EXISTS",
                        "detail": "Document is listed in the claim dossier.",
                    }
                )
            else:
                results.append(
                    {"slot": slot, "id": citation_id, "status": "MISSING", "detail": "Evidence is not listed in the claim dossier."}
                )
        else:
            results.append(
                {"slot": slot, "id": citation_id, "status": "INVALID_SLOT", "detail": f"Unknown citation slot: {slot}"}
            )

    has_wrong_slot = any(row["status"] == "WRONG_SLOT" for row in results)
    has_missing_citation = any(
        row["status"] == "MISSING" and row["slot"] != "evidence" for row in results
    )
    has_missing_evidence = any(
        row["status"] == "MISSING" and row["slot"] == "evidence" for row in results
    )
    has_not_applicable = any(row["status"] == "NOT_APPLICABLE" for row in results)
    checked_count = len(results)
    checked_standard_count = sum(
        1 for row in results if row.get("slot") in ("accounting", "auditing")
    )
    citation_rationales = [
        {
            "slot": row.get("slot", ""),
            "id": row.get("id", ""),
            "trigger_basis": row.get("trigger_basis", ""),
            "rationale": row.get("rationale", ""),
        }
        for row in results
        if row.get("status") == "SUPPORTED"
        and row.get("slot") in ("accounting", "auditing")
        and row.get("rationale")
    ]
    return {
        "results": results,
        "checked_question_type": _claim_question_type(claim),
        "checked_topics": topics or [],
        "checked_citation_count": checked_count,
        "checked_standard_citation_count": checked_standard_count,
        "citation_rationales": citation_rationales,
        "verification_scope": "existence_slot_applicability_and_evidence_presence_only",
        "semantic_entailment_verified": False,
        # Legacy boolean kept for backwards compatibility. It is vacuously true when no
        # citations are checked; readers must use the count/scope fields above to interpret it.
        "all_standard_citations_verified": not (
            has_wrong_slot or has_missing_citation or has_not_applicable
        ),
        "has_wrong_slot": has_wrong_slot,
        "has_missing_citation": has_missing_citation,
        "has_not_applicable": has_not_applicable,
        "has_missing_evidence": has_missing_evidence,
    }


def _format_refs(refs: list[dict[str, Any]] | None) -> str:
    parts = []
    for ref in refs or []:
        policy_id = str(ref.get("id", "")).strip()
        section = str(ref.get("ref", "")).strip()
        if policy_id and section:
            parts.append(f"{policy_id} {section}")
        elif policy_id:
            parts.append(policy_id)
    return " · ".join(parts)


def _build_codebook(precheck: dict[str, Any], reasons: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Explain every non-obvious code in a packet in plain language."""
    entries: list[dict[str, str]] = []
    seen: set[str] = set()

    for flag in precheck.get("flags") or []:
        code = str(flag.get("code", "")).strip()
        meta = CODEBOOK.get(code)
        if not code or not meta or code in seen:
            continue
        entry = {
            "code": code,
            "kind": meta["kind"],
            "label": meta["label"],
            "meaning": meta["meaning"],
        }
        source = _format_refs(flag.get("policy_refs"))
        if source:
            entry["source"] = source
        entries.append(entry)
        seen.add(code)

    for gap in precheck.get("evidence_gaps") or []:
        code = str(gap).strip()
        meta = CODEBOOK.get(code)
        if not code or not meta or code in seen:
            continue
        entries.append(
            {
                "code": code,
                "kind": meta["kind"],
                "label": meta["label"],
                "meaning": meta["meaning"],
                "source": "claim dossier missing_documents",
            }
        )
        seen.add(code)

    for reason in reasons:
        code = str(reason.get("code", "")).strip()
        meta = CODEBOOK.get(code)
        if not code or not meta or code in seen:
            continue
        entries.append(
            {
                "code": code,
                "kind": meta["kind"],
                "label": meta["label"],
                "meaning": meta["meaning"],
                "source": "packet reason code",
            }
        )
        seen.add(code)

    return entries


def build_plan(claim: dict[str, Any]) -> dict[str, Any]:
    base = PLANS.get(claim.get("category"), {"accounting": "", "auditing": "", "policies": []})
    return {
        "accounting": base.get("accounting", ""),
        "auditing": base.get("auditing", ""),
        "policies": list(base.get("policies", [])),
    }


def _citation_labels(verification: dict[str, Any]) -> list[dict[str, str]]:
    return [
        {"slot": row.get("slot", ""), "id": row.get("id", ""), "status": row.get("status", "")}
        for row in verification.get("results", [])
    ]


def get_claim_payload(claim_id: Any) -> dict[str, Any]:
    case = get_case(claim_id)
    return {
        "ok": True,
        "claim_id": case["claim"].get("claim_id"),
        "case_type": case.get("case_type", "claim"),
        "claim": case["claim"],
    }


def build_review_packet(claim_id: Any) -> dict[str, Any]:
    """Run the controlled plan and return an evidence packet, never an approval."""
    case = get_case(claim_id)
    claim = case["claim"]
    case_type = case.get("case_type", "claim")
    plan = build_plan(claim)
    precheck = evaluate_precheck(claim, case_type)
    scope = precheck.get("scope")
    citations: list[dict[str, str]] = []
    retrievals: dict[str, Any] = {"accounting": None, "auditing": None}
    policy_results: list[dict[str, Any]] = []
    reasons: list[dict[str, Any]] = []
    missing_standards: list[str] = []

    if scope == "out_of_scope":
        decision = "out_of_scope"
        reasons.append(
            {
                "code": "OUT_OF_SCOPE",
                "message": next(
                    (f["message"] for f in precheck["flags"] if f["code"] == "OUT_OF_SCOPE_REQUEST"),
                    "Request is outside EvidenceGate's scope.",
                ),
            }
        )
        verification = verify_citations([], claim)
    else:
        for topic in plan["policies"]:
            result = lookup_policy(topic=topic, top_k=3)
            policy_results.extend(result.get("results", []))
        for domain in ("accounting", "auditing"):
            query = plan.get(domain, "")
            if not query:
                continue
            result = retrieve_standard(domain=domain, query=query, top_k=3)
            retrievals[domain] = {"query": query, **result}
            if not result.get("results"):
                for standard_id in result.get("missing_standards") or []:
                    if standard_id not in missing_standards:
                        missing_standards.append(standard_id)

        seen_policy: set[str] = set()
        for policy in policy_results:
            policy_id = policy.get("id")
            if policy_id and policy_id not in seen_policy:
                seen_policy.add(policy_id)
                citations.append({"slot": "policy", "id": policy_id})
        for domain in ("accounting", "auditing"):
            result = retrievals.get(domain)
            if result and result.get("results"):
                for item in result["results"]:
                    citations.append({"slot": domain, "id": item["id"]})
        for gap in precheck.get("evidence_gaps", []):
            citations.append({"slot": "evidence", "id": gap})

        # Canonical citations are built only from controlled tool returns above.
        verification = verify_citations(citations, claim)
        accounting = retrievals.get("accounting")
        accounting_missing = bool(accounting is not None and len(accounting.get("results", [])) == 0)

        if accounting_missing:
            reason = {
                "code": "INSUFFICIENT_BASIS",
                "message": accounting.get("note")
                or "No controlled accounting standard matched; do not substitute another standard.",
            }
            if missing_standards:
                reason["missing_standards"] = list(missing_standards)
            reasons.append(reason)
        if precheck.get("redline"):
            reasons.append(
                {
                    "code": "RED_LINE",
                    "message": f"Red line: {', '.join(precheck.get('redline_codes', []))}.",
                }
            )
        if verification.get("has_wrong_slot"):
            reasons.append(
                {
                    "code": "CITATION_WRONG_SLOT",
                    "message": "A citation was placed in the wrong domain slot.",
                }
            )
        if verification.get("has_missing_citation"):
            reasons.append(
                {
                    "code": "CITATION_MISSING",
                    "message": "A cited standard or policy is not in the controlled library.",
                }
            )
        if verification.get("has_not_applicable"):
            reasons.append(
                {
                    "code": "CITATION_NOT_APPLICABLE",
                    "message": "A cited standard is outside its controlled applied_to scope for this question type.",
                }
            )
        if precheck.get("policy_exception"):
            reasons.append(
                {
                    "code": "POLICY_EXCEPTION",
                    "message": f"Policy exception: CNY {precheck.get('excess_cny')} above the cap or approval rule.",
                }
            )
        if precheck.get("evidence_gaps"):
            reasons.append(
                {
                    "code": "EVIDENCE_GAP",
                    "message": f"Missing evidence: {', '.join(precheck.get('evidence_gaps', []))}.",
                }
            )
        if case_type == "audit_procedure" and any(
            flag.get("code") == "RELATED_PARTY_INDICATOR" for flag in precheck.get("flags", [])
        ):
            reasons.append(
                {
                    "code": "RELATED_PARTY_INDICATOR",
                    "message": "Related party indicator requires escalation and further audit procedures.",
                }
            )

        human_codes = {
            "RED_LINE", "CITATION_WRONG_SLOT", "CITATION_MISSING",
            "CITATION_NOT_APPLICABLE", "POLICY_EXCEPTION", "EVIDENCE_GAP",
            "RELATED_PARTY_INDICATOR",
        }
        if accounting_missing:
            decision = "insufficient_basis"
        elif any(reason["code"] in human_codes for reason in reasons):
            decision = "human_review"
        else:
            decision = "human_signoff_candidate"

    accounting_ids = [
        row["id"] for row in (retrievals.get("accounting") or {}).get("results", [])
    ]
    auditing_ids = [
        row["id"] for row in (retrievals.get("auditing") or {}).get("results", [])
    ]
    policy_ids = sorted({policy.get("id") for policy in policy_results if policy.get("id")})

    return {
        "ok": True,
        "claim_id": claim.get("claim_id"),
        "title": claim.get("title"),
        "category": claim.get("category"),
        "case_type": case_type,
        "scope": scope,
        "scope_matched": precheck.get("scope_matched", []),
        "scope_matches": precheck.get("scope_matches", []),
        "suggested_status": decision,
        "recommendation_label": VERDICT_LABELS[decision],
        "auto_approve_blocked": True,
        "human_decision_required": True,
        "redline": precheck.get("redline", False),
        "redline_codes": precheck.get("redline_codes", []),
        "policy_exception": precheck.get("policy_exception", False),
        "excess_cny": precheck.get("excess_cny", 0),
        "evidence_gaps": precheck.get("evidence_gaps", []),
        "route": precheck.get("route"),
        "flags": precheck.get("flags", []),
        "policy_hits": precheck.get("policy_hits", []),
        "accounting_standards": accounting_ids,
        "auditing_standards": auditing_ids,
        "policy_ids": policy_ids,
        "citations": citations,
        "citation_verification": verification,
        "citation_rationales": verification.get("citation_rationales", []),
        "missing_standards": missing_standards,
        "codebook": _build_codebook(precheck, reasons),
        "reasons": reasons,
        "boundary": BOUNDARY,
    }