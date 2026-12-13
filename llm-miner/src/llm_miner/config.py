"""Typed configuration schema, deterministic validator, ambiguity checks, and run preview."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re
from typing import Any, Dict, List, Literal, Optional, Union

from .capability import (
    ALLOWED_DEPTHS,
    ALLOWED_STACK_LIMITS,
    APPROVED_CORPORA,
    CONFIG_SCHEMA_VERSION,
    DB_RATIO_BOUNDS,
    DEFAULT_MAX_WITNESSES,
    DEFAULT_STACK_LIMIT,
    DEFAULT_TIMEOUT_SECONDS,
    INITIAL_PATTERN_PRESETS,
    MAX_WITNESSES_BOUNDS,
    MIN_SUPPORT_BOUNDS,
    MODE_CAPABILITIES,
    SCRIPT_TEMPLATE_VERSION,
    TIMEOUT_BOUNDS,
)

StatusType = Literal["ready", "needs_clarification", "rejected"]


@dataclass(frozen=True)
class ResourceLimits:
    """Explicit execution resource budgets for PeTTa subprocess runs."""

    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS
    stack_limit: str = DEFAULT_STACK_LIMIT
    max_witnesses_per_pattern: int = DEFAULT_MAX_WITNESSES


@dataclass(frozen=True)
class MinerConfigDraft:
    """Validated or candidate configuration record matching the Section 4.1 contract."""

    status: StatusType
    corpus_id: Optional[str] = None
    initial_pattern_id: str = "generic-seed"
    min_support: Optional[int] = None
    depth: Optional[int] = None
    surprisingness_mode: str = "none"
    normalization: Union[bool, Literal["none"]] = "none"
    db_ratio: Union[float, Literal["none"]] = "none"
    conjunction_expansion: bool = True
    assumptions: List[str] = field(default_factory=list)
    clarification_question: Optional[str] = None
    rejection_reasons: List[str] = field(default_factory=list)
    limits: ResourceLimits = field(default_factory=ResourceLimits)
    schema_version: str = CONFIG_SCHEMA_VERSION

    def to_dict(self) -> Dict[str, Any]:
        """Serialize to a clean JSON-compatible dictionary."""
        return asdict(self)


class ConfigValidationError(ValueError):
    """Raised when a configuration violates schema, capability, or safety rules."""

    def __init__(self, errors: List[str]):
        self.errors = errors
        super().__init__("; ".join(errors))


_FORBIDDEN_RAW_KEYS = frozenset(
    {"raw_pattern", "metta_code", "shell_command", "import_path", "script", "eval"}
)


def detect_ambiguous_request(
    user_query: str,
    explicit_corpus_id: Optional[str] = None,
) -> Optional[str]:
    """Return a concise clarification question if the NL request is underspecified or ambiguous."""
    q = user_query.lower().strip()
    if not q:
        return "What patterns should I mine, and what minimum support threshold would you like?"

    if explicit_corpus_id is None and not any(
        cid in q or alias in q
        for cid in APPROVED_CORPORA
        for alias in (cid.replace("-", " "), "inheritance", "ugly", "soda", "small", "nested", "couple")
    ):
        # Allow corpus_id to be supplied via CLI flag; if missing there too, clarify.
        return "Which approved corpus should be mined (for example: inheritance-fixture, small-ugly, or very-small-ugly)?"

    has_number = bool(re.search(r"\b\d+\b", q)) or any(
        w in q for w in ("one", "two", "three", "four", "five", "ten", "twenty")
    )

    if any(term in q for term in ("interesting", "surprising", "unusual", "unexpected")) and not any(
        mode in q for mode in ("isurp-old", "isurp", "frequent only", "no scoring", "without scoring", "none")
    ):
        if "normalized" not in q and "raw" not in q:
            return (
                "Do you want normalized 'isurp' scoring (0 to 1, default db_ratio=0.2), raw 'isurp' "
                "(normalization=False), or frequent-only mining ('none')?"
            )

    if any(term in q for term in ("deep", "very deep", "arbitrary depth", "as deep as possible")) and not re.search(
        r"\bdepth\s*[=:]?\s*[01]\b|\b(two|2|three|3)[-\s]*(clause|conjunct)\b", q
    ):
        return "First release supports depth 0 (2-clause conjunctions) or depth 1 (3-clause conjunctions). Which depth should I use?"

    if any(term in q for term in ("small support", "low support", "few matches", "common", "frequent")) and not re.search(
        r"\b(support|at least|min(?:imum)?\s*support|matches|times|>=)\s*(?:of\s*)?\d+\b|\b\d+\s*(?:matches|support|times)\b|\b(?:at least|min)\s+(?:two|three|four|five|ten)\b",
        q,
    ):
        if not has_number:
            return "What exact positive integer minimum support (number of matching assignments) should I use?"

    return None


def validate_config_payload(
    payload: Dict[str, Any],
    extra_corpora: Optional[Dict[str, object]] = None,
) -> MinerConfigDraft:
    """Validate an untrusted config dict (from LLM or CLI JSON) against T2 rules."""
    if not isinstance(payload, dict):
        raise ConfigValidationError(["Configuration payload must be a JSON object."])

    forbidden = sorted(k for k in payload.keys() if k in _FORBIDDEN_RAW_KEYS)
    if forbidden:
        raise ConfigValidationError(
            [f"Forbidden raw execution/expression fields rejected: {', '.join(forbidden)}"]
        )

    status = payload.get("status", "ready")
    if status not in ("ready", "needs_clarification", "rejected"):
        raise ConfigValidationError([f"Invalid status '{status}'."])

    if status == "needs_clarification":
        question = str(payload.get("clarification_question") or "").strip()
        if not question:
            raise ConfigValidationError(
                ["status='needs_clarification' requires a non-empty clarification_question."]
            )
        return MinerConfigDraft(
            status="needs_clarification",
            corpus_id=payload.get("corpus_id"),
            clarification_question=question,
            assumptions=_coerce_str_list(payload.get("assumptions")),
        )

    if status == "rejected":
        reasons = _coerce_str_list(payload.get("rejection_reasons"))
        if not reasons:
            reasons = ["Request rejected by configuration policy."]
        return MinerConfigDraft(
            status="rejected",
            corpus_id=payload.get("corpus_id"),
            rejection_reasons=reasons,
        )

    errors: List[str] = []
    assumptions = _coerce_str_list(payload.get("assumptions"))

    # 1. Corpus ID
    corpus_id = payload.get("corpus_id")
    allowed_corpora = set(APPROVED_CORPORA.keys()) | (set(extra_corpora.keys()) if extra_corpora else set())
    if not isinstance(corpus_id, str) or corpus_id not in allowed_corpora:
        errors.append(
            f"Unsupported or unapproved corpus_id '{corpus_id}'. Allowed: {sorted(allowed_corpora)}."
        )

    # 2. Initial pattern preset
    initial_pattern_id = payload.get("initial_pattern_id", "generic-seed")
    if not isinstance(initial_pattern_id, str) or initial_pattern_id not in INITIAL_PATTERN_PRESETS:
        errors.append(
            f"Unsupported initial_pattern_id '{initial_pattern_id}'. "
            f"Allowed presets: {sorted(INITIAL_PATTERN_PRESETS.keys())}."
        )

    # 3. Minimum support
    min_support = payload.get("min_support")
    if isinstance(min_support, bool) or not isinstance(min_support, int):
        errors.append(f"min_support must be a positive integer, got {min_support!r}.")
    elif not (MIN_SUPPORT_BOUNDS[0] <= min_support <= MIN_SUPPORT_BOUNDS[1]):
        errors.append(
            f"min_support {min_support} out of bounds [{MIN_SUPPORT_BOUNDS[0]}, {MIN_SUPPORT_BOUNDS[1]}]."
        )

    # 4. Conjunction expansion & depth
    conjunction_expansion = payload.get("conjunction_expansion", True)
    if not isinstance(conjunction_expansion, bool):
        errors.append(f"conjunction_expansion must be boolean, got {conjunction_expansion!r}.")

    depth = payload.get("depth", 0)
    if isinstance(depth, bool) or not isinstance(depth, int):
        errors.append(f"depth must be an integer in {sorted(ALLOWED_DEPTHS)}, got {depth!r}.")
    elif depth not in ALLOWED_DEPTHS:
        errors.append(
            f"depth={depth} is not verified in first release. Supported depths: {sorted(ALLOWED_DEPTHS)}."
        )
    elif conjunction_expansion is False and depth != 0:
        errors.append("depth > 0 conflicts with conjunction_expansion=False (single-clause mode ignores depth).")

    # 5. Surprisingness mode + mode-specific normalization and db_ratio
    mode = payload.get("surprisingness_mode", "none")
    if not isinstance(mode, str) or mode not in MODE_CAPABILITIES:
        errors.append(
            f"Unknown surprisingness_mode '{mode}'. Allowed: {sorted(MODE_CAPABILITIES.keys())}."
        )
        mode_cap = None
    else:
        mode_cap = MODE_CAPABILITIES[mode]
        if not mode_cap.supported_in_first_release:
            errors.append(f"surprisingness_mode '{mode}' is disabled in first release: {mode_cap.notes}")
        elif mode_cap.requires_conjunctions and conjunction_expansion is False:
            errors.append(f"surprisingness_mode '{mode}' requires conjunction_expansion=True.")

    normalization = payload.get("normalization", mode_cap.default_normalization if mode_cap else "none")
    db_ratio = payload.get("db_ratio", mode_cap.default_db_ratio if mode_cap else "none")

    if mode_cap is not None and mode_cap.supported_in_first_release:
        if mode == "none":
            if normalization not in ("none", False):
                errors.append(
                    f"surprisingness_mode='none' does not use normalization (expected 'none' or False, got {normalization!r})."
                )
            normalization = "none"
            if db_ratio not in ("none", None):
                errors.append(
                    f"surprisingness_mode='none' does not use db_ratio (expected 'none', got {db_ratio!r})."
                )
            db_ratio = "none"
        elif mode == "isurp":
            if not isinstance(normalization, bool):
                errors.append(f"surprisingness_mode='isurp' requires boolean normalization, got {normalization!r}.")
            if db_ratio == "none" or db_ratio is None:
                db_ratio = 0.2
                assumptions.append("Defaulted db_ratio=0.2 for isurp.")
            elif isinstance(db_ratio, bool) or not isinstance(db_ratio, (int, float)):
                errors.append(f"surprisingness_mode='isurp' requires numeric db_ratio, got {db_ratio!r}.")
            else:
                db_ratio = float(db_ratio)
                if not (DB_RATIO_BOUNDS[0] <= db_ratio <= DB_RATIO_BOUNDS[1]):
                    errors.append(
                        f"db_ratio={db_ratio} out of bounds [{DB_RATIO_BOUNDS[0]}, {DB_RATIO_BOUNDS[1]}]."
                    )
        elif mode == "isurp-old":
            if not isinstance(normalization, bool):
                errors.append(
                    f"surprisingness_mode='isurp-old' requires boolean normalization, got {normalization!r}."
                )
            if db_ratio not in ("none", None):
                errors.append(
                    f"surprisingness_mode='isurp-old' ignores db_ratio (expected 'none', got {db_ratio!r})."
                )
            db_ratio = "none"

    # 6. Resource limits
    limits_raw = payload.get("limits") or {}
    if not isinstance(limits_raw, dict):
        errors.append("limits must be an object when provided.")
        limits = ResourceLimits()
    else:
        timeout = limits_raw.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS)
        stack_limit = limits_raw.get("stack_limit", DEFAULT_STACK_LIMIT)
        max_wit = limits_raw.get("max_witnesses_per_pattern", DEFAULT_MAX_WITNESSES)
        if isinstance(timeout, bool) or not isinstance(timeout, int) or not (TIMEOUT_BOUNDS[0] <= timeout <= TIMEOUT_BOUNDS[1]):
            errors.append(f"limits.timeout_seconds must be int in {TIMEOUT_BOUNDS}, got {timeout!r}.")
        if not isinstance(stack_limit, str) or stack_limit not in ALLOWED_STACK_LIMITS:
            errors.append(f"limits.stack_limit must be one of {sorted(ALLOWED_STACK_LIMITS)}, got {stack_limit!r}.")
        if isinstance(max_wit, bool) or not isinstance(max_wit, int) or not (MAX_WITNESSES_BOUNDS[0] <= max_wit <= MAX_WITNESSES_BOUNDS[1]):
            errors.append(f"limits.max_witnesses_per_pattern must be int in {MAX_WITNESSES_BOUNDS}, got {max_wit!r}.")
        limits = ResourceLimits(
            timeout_seconds=timeout if isinstance(timeout, int) else DEFAULT_TIMEOUT_SECONDS,
            stack_limit=stack_limit if isinstance(stack_limit, str) else DEFAULT_STACK_LIMIT,
            max_witnesses_per_pattern=max_wit if isinstance(max_wit, int) else DEFAULT_MAX_WITNESSES,
        )

    if errors:
        raise ConfigValidationError(errors)

    return MinerConfigDraft(
        status="ready",
        corpus_id=corpus_id,
        initial_pattern_id=initial_pattern_id,
        min_support=min_support,
        depth=depth,
        surprisingness_mode=mode,
        normalization=normalization,
        db_ratio=db_ratio,
        conjunction_expansion=conjunction_expansion,
        assumptions=assumptions,
        limits=limits,
    )


def to_petta_invocation(config: MinerConfigDraft) -> str:
    """Render the exact PatternMiner.MineWith call expression from a validated config."""
    if config.status != "ready":
        raise ValueError(f"Cannot render PeTTa invocation for config with status={config.status!r}")
    preset = INITIAL_PATTERN_PRESETS[config.initial_pattern_id]
    norm_arg = "False" if config.normalization in ("none", False) else "True"
    ratio_arg = "0.2" if config.db_ratio == "none" else str(config.db_ratio)
    conj_arg = "True" if config.conjunction_expansion else "False"
    return (
        f"(PatternMiner.MineWith &res &db {preset.petta_term} "
        f"{config.min_support} {config.depth} {config.surprisingness_mode} "
        f"{norm_arg} {ratio_arg} {conj_arg})"
    )


def render_run_preview(config: MinerConfigDraft, corpus_sha256: Optional[str] = None) -> str:
    """Format a deterministic human-readable preview of a validated run configuration."""
    if config.status == "needs_clarification":
        return f"[NEEDS CLARIFICATION] {config.clarification_question}"
    if config.status == "rejected":
        return "[REJECTED] " + "; ".join(config.rejection_reasons)

    preset = INITIAL_PATTERN_PRESETS[config.initial_pattern_id]
    clause_desc = (
        "1-clause specialization (depth ignored)"
        if not config.conjunction_expansion
        else f"{config.depth + 2}-clause conjunction (depth={config.depth})"
    )
    lines = [
        "=== PeTTa Miner Run Preview ===",
        f"Schema / Template: {config.schema_version} / {SCRIPT_TEMPLATE_VERSION}",
        f"Corpus ID:         {config.corpus_id}" + (f" (sha256: {corpus_sha256[:12]}...)" if corpus_sha256 else ""),
        f"Initial Pattern:   {config.initial_pattern_id} -> {preset.petta_term}",
        f"Min Support:       {config.min_support}",
        f"Search Shape:      {clause_desc}",
        f"Surprisingness:    mode={config.surprisingness_mode}, normalization={config.normalization}, db_ratio={config.db_ratio}",
        f"Resource Limits:   timeout={config.limits.timeout_seconds}s, stack={config.limits.stack_limit}, max_witnesses={config.limits.max_witnesses_per_pattern}",
        f"PeTTa Invocation:  {to_petta_invocation(config)}",
    ]
    if config.assumptions:
        lines.append("Assumptions:       " + "; ".join(config.assumptions))
    return "\n".join(lines)


def _coerce_str_list(val: Any) -> List[str]:
    if val is None:
        return []
    if isinstance(val, list):
        return [str(x) for x in val if str(x).strip()]
    return [str(val)] if str(val).strip() else []
