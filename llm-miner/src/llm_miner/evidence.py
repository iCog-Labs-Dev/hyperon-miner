"""Support verification, PeTTa-semantics witness retrieval, and claim checking (T6)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import re
from typing import Any, Dict, List, Optional, Tuple

from .profiler import CorpusProfile
from .runner import MinedPatternRecord, RunManifest
from .sexpr import Atom, format_sexpr, parse_single_sexpr, petta_match_assignments


@dataclass(frozen=True)
class WitnessRecord:
    """One verified binding witness linking a pattern match to corpus source facts."""

    evidence_id: str
    pattern_id: str
    bindings: Dict[str, str]
    matched_clauses: List[str]
    source_fact_ids: List[str]
    source_lines: List[int]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class VerifiedResultPackage:
    """Enriched run manifest + verified witnesses + deterministic template summary."""

    manifest: RunManifest
    witnesses_by_pattern: Dict[str, List[WitnessRecord]]
    witnesses_by_id: Dict[str, WitnessRecord]
    deterministic_summary: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "manifest": self.manifest.to_dict(),
            "witnesses_by_pattern": {
                k: [w.to_dict() for w in v] for k, v in self.witnesses_by_pattern.items()
            },
            "deterministic_summary": self.deterministic_summary,
        }


@dataclass(frozen=True)
class ClaimVerificationResult:
    """Outcome of checking an explanation's claims against verified evidence."""

    passed: bool
    violations: List[str]
    checked_evidence_ids: List[str]
    checked_numbers: List[str]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def attach_verified_evidence(
    manifest: RunManifest,
    profile: CorpusProfile,
    max_witnesses_per_pattern: int = 10,
    allow_python_support_fallback: bool = False,
) -> VerifiedResultPackage:
    """Verify support (cross-checking PeTTa counts) and retrieve bounded witnesses."""
    if manifest.corpus_sha256 != profile.corpus_sha256:
        raise ValueError(
            f"Corpus SHA mismatch between run ({manifest.corpus_sha256}) and profile ({profile.corpus_sha256})."
        )

    # Parse ground facts (excluding `=` rule definitions, matching PeTTa active facts)
    parsed_facts: List[Tuple[str, int, Atom]] = []
    fact_lookup_by_canon: Dict[str, List[Tuple[str, int]]] = {}
    for rec in profile.facts:
        if rec.is_definition_rule:
            continue
        atom = parse_single_sexpr(rec.canonical_text)
        parsed_facts.append((rec.fact_id, rec.line, atom))
        fact_lookup_by_canon.setdefault(rec.canonical_text, []).append((rec.fact_id, rec.line))

    atoms_only = [item[2] for item in parsed_facts]
    witnesses_by_pattern: Dict[str, List[WitnessRecord]] = {}
    witnesses_by_id: Dict[str, WitnessRecord] = {}
    updated_patterns: List[MinedPatternRecord] = []

    run_short = manifest.run_id.split("_")[-1]
    for pat_idx, pat_rec in enumerate(manifest.patterns):
        pat_atom = parse_single_sexpr(pat_rec.alpha_normalized_pattern)
        clauses = pat_atom[1:] if (isinstance(pat_atom, list) and pat_atom and pat_atom[0] == ",") else [pat_atom]
        assignments = petta_match_assignments(pat_atom, atoms_only)
        total_matches = len(assignments)

        support = pat_rec.support
        support_source = pat_rec.support_source
        if support is None and allow_python_support_fallback and manifest.status == "complete":
            support = total_matches
            support_source = "python_reference_join"

        # Deduplicate witness display rows while tracking total join count faithfully
        pat_witnesses: List[WitnessRecord] = []
        seen_binding_keys: set[str] = set()
        for env in assignments:
            if len(pat_witnesses) >= max_witnesses_per_pattern:
                break
            b_key = "|".join(f"{k}={format_sexpr(v)}" for k, v in sorted(env.items()))
            if b_key in seen_binding_keys:
                continue
            seen_binding_keys.add(b_key)

            instantiated_clauses = [_substitute_env(c, env) for c in clauses]
            clause_strs = [format_sexpr(c) for c in instantiated_clauses]
            fids: List[str] = []
            flines: List[int] = []
            for cstr in clause_strs:
                matches = fact_lookup_by_canon.get(cstr)
                if matches:
                    fid, fln = matches[0]
                    if fid not in fids:
                        fids.append(fid)
                        flines.append(fln)

            ev_id = f"ev_{run_short}_{pat_idx:02d}_{len(pat_witnesses) + 1:02d}"
            wrec = WitnessRecord(
                evidence_id=ev_id,
                pattern_id=pat_rec.pattern_id,
                bindings={k: format_sexpr(v) for k, v in sorted(env.items())},
                matched_clauses=clause_strs,
                source_fact_ids=fids,
                source_lines=flines,
            )
            pat_witnesses.append(wrec)
            witnesses_by_pattern.setdefault(pat_rec.pattern_id, []).append(wrec)
            witnesses_by_id[ev_id] = wrec

        witnesses_by_pattern.setdefault(pat_rec.pattern_id, pat_witnesses)
        ev_ids = [w.evidence_id for w in pat_witnesses]
        truncated = total_matches > len(pat_witnesses)

        updated_patterns.append(
            replace(
                pat_rec,
                support=support,
                support_source=support_source,
                evidence_ids=ev_ids,
                witness_count_total=total_matches,
                witnesses_truncated=truncated,
            )
        )

    enriched_manifest = replace(manifest, patterns=updated_patterns)
    summary = render_deterministic_explanation(
        manifest=enriched_manifest,
        witnesses_by_pattern=witnesses_by_pattern,
    )
    return VerifiedResultPackage(
        manifest=enriched_manifest,
        witnesses_by_pattern=witnesses_by_pattern,
        witnesses_by_id=witnesses_by_id,
        deterministic_summary=summary,
    )


def _substitute_env(expr: Atom, env: Dict[str, Atom]) -> Atom:
    if isinstance(expr, str):
        return env.get(expr, expr)
    return [_substitute_env(item, env) for item in expr]


def render_deterministic_explanation(
    manifest: RunManifest,
    witnesses_by_pattern: Dict[str, List[WitnessRecord]],
    top_k: int = 10,
) -> str:
    """Deterministic template summary requiring no LLM."""
    lines = [
        f"Run `{manifest.run_id}` on corpus `{manifest.corpus_id}` (sha256 `{manifest.corpus_sha256[:12]}...`): "
        f"status=`{manifest.status}`.",
    ]
    if manifest.status != "complete":
        lines.append(
            f"Warning: execution did not complete cleanly (status={manifest.status}, exit_code={manifest.exit_code}). "
            f"Results below may be incomplete or empty."
        )
    if not manifest.patterns:
        lines.append("No patterns met the configured criteria.")
        return "\n".join(lines)

    # Sort deterministically: by score desc if scored, else by support desc, then pattern_id
    def sort_key(p: MinedPatternRecord) -> tuple:
        if p.score_value is not None:
            return (-p.score_value, -(p.support or 0), p.pattern_id)
        return (-(p.support or 0), p.pattern_id)

    ordered = sorted(manifest.patterns, key=sort_key)[:top_k]
    lines.append(
        f"Showing {len(ordered)} of {len(manifest.patterns)} verified pattern(s) "
        "(support counts PeTTa matching assignments, not necessarily distinct entities):"
    )
    for rec in ordered:
        parts = [f"- [{rec.pattern_id}] raw=`{rec.raw_pattern}` | canonical=`{rec.canonical_pattern}`"]
        if rec.support is not None:
            parts.append(f"support={rec.support} (source={rec.support_source})")
        else:
            parts.append("support=unknown (not-yet-verified)")
        if rec.score_value is not None:
            parts.append(
                f"score={rec.score_value!r} (mode={rec.score_mode}, normalization={rec.normalization})"
            )
        wits = witnesses_by_pattern.get(rec.pattern_id, [])
        if wits:
            sample = wits[0]
            parts.append(
                f"witness={sample.evidence_id} facts={sample.source_fact_ids} "
                f"(showing {len(wits)} of {rec.witness_count_total} match assignments)"
            )
        lines.append("  " + " | ".join(parts))
    return "\n".join(lines)


_CAUSAL_RE = re.compile(
    r"\b(causes?|caused by|proves?|proof of|statistically significant|significance)\b",
    re.IGNORECASE,
)
_EXHAUSTIVE_RE = re.compile(
    r"\b(all|every)\s+(?:the\s+)?(?:matches|witnesses|bindings|facts)\s+(?:are shown|listed above|are below)\b",
    re.IGNORECASE,
)
_EVIDENCE_ID_RE = re.compile(r"\bev_[A-Za-z0-9_]+\b")
_FACT_ID_RE = re.compile(r"\bf_\d{4}\b")
_PATTERN_ID_RE = re.compile(r"\bpat_[0-9a-f]{12}\b")


def verify_explanation_claims(
    claims: List[Dict[str, Any]],
    package: VerifiedResultPackage,
    profile: Optional[CorpusProfile] = None,
    explanation_text: Optional[str] = None,
) -> ClaimVerificationResult:
    """Deterministically verify cited IDs, numeric equality, completeness, and non-causal rules."""
    violations: List[str] = []
    checked_evidence_ids: List[str] = []
    checked_numbers: List[str] = []

    manifest = package.manifest
    patterns_by_id = {p.pattern_id: p for p in manifest.patterns}
    valid_fact_ids = {f.fact_id for f in profile.facts} if profile is not None else set()

    if not claims:
        violations.append("Explanation produced zero grounded claims.")

    # Check incomplete run disclosure
    if manifest.status != "complete":
        combined_text = (explanation_text or "") + " " + " ".join(str(c.get("text", "")) for c in claims)
        if not any(w in combined_text.lower() for w in ("incomplete", "partial", "failed", "timed out", "did not complete")):
            violations.append(
                f"Run status is '{manifest.status}', but explanation failed to disclose incomplete execution."
            )

    for idx, claim in enumerate(claims):
        text = str(claim.get("text") or "").strip()
        pattern_id = claim.get("pattern_id")
        ev_ids = claim.get("evidence_ids") or []
        fact_ids = claim.get("fact_ids") or []
        quoted_support = claim.get("quoted_support")
        quoted_score = claim.get("quoted_score")
        quoted_mode = claim.get("quoted_mode")

        if not text:
            violations.append(f"Claim {idx}: empty claim text.")
            continue

        if _CAUSAL_RE.search(text):
            violations.append(f"Claim {idx}: unsupported causal/significance language in {text!r}.")

        if _EXHAUSTIVE_RE.search(text) and pattern_id in patterns_by_id:
            if patterns_by_id[pattern_id].witnesses_truncated:
                violations.append(f"Claim {idx}: asserts sample witnesses enumerate all matches despite truncation.")

        # Every factual claim must reference a valid pattern_id or evidence_id or manifest status
        if pattern_id is not None and pattern_id not in patterns_by_id:
            violations.append(f"Claim {idx}: unknown pattern_id {pattern_id!r}.")

        if not ev_ids and pattern_id is None and claim.get("manifest_field") is None:
            violations.append(f"Claim {idx}: missing evidence_ids or manifest_field citation.")

        for eid in ev_ids:
            if eid not in package.witnesses_by_id:
                violations.append(f"Claim {idx}: unknown evidence_id {eid!r}.")
            else:
                checked_evidence_ids.append(eid)
                if pattern_id is not None and package.witnesses_by_id[eid].pattern_id != pattern_id:
                    violations.append(
                        f"Claim {idx}: evidence_id {eid!r} belongs to pattern {package.witnesses_by_id[eid].pattern_id}, not {pattern_id}."
                    )

        for fid in fact_ids:
            if profile is not None and fid not in valid_fact_ids:
                violations.append(f"Claim {idx}: unknown corpus fact_id {fid!r}.")

        # Numeric checks against the referenced pattern record
        if pattern_id in patterns_by_id:
            pat = patterns_by_id[pattern_id]
            if quoted_support is not None:
                if pat.support is None:
                    violations.append(
                        f"Claim {idx}: quotes support={quoted_support} when support is unverified/missing."
                    )
                elif quoted_support != pat.support:
                    violations.append(
                        f"Claim {idx}: quoted_support={quoted_support} != verified support={pat.support}."
                    )
                else:
                    checked_numbers.append(f"support={quoted_support}")

            if quoted_score is not None:
                if pat.score_value is None:
                    violations.append(
                        f"Claim {idx}: quotes score={quoted_score} on an unscored pattern."
                    )
                elif not _float_equal(float(quoted_score), pat.score_value):
                    violations.append(
                        f"Claim {idx}: quoted_score={quoted_score} != reported score={pat.score_value}."
                    )
                else:
                    checked_numbers.append(f"score={quoted_score}")

            if quoted_mode is not None and quoted_mode != pat.score_mode:
                violations.append(
                    f"Claim {idx}: quoted_mode={quoted_mode!r} != reported score_mode={pat.score_mode!r}."
                )

        # Also inspect inline IDs mentioned in prose text
        for inline_eid in _EVIDENCE_ID_RE.findall(text):
            if inline_eid not in package.witnesses_by_id:
                violations.append(f"Claim {idx}: inline unknown evidence_id {inline_eid!r}.")
        for inline_pid in _PATTERN_ID_RE.findall(text):
            if inline_pid not in patterns_by_id:
                violations.append(f"Claim {idx}: inline unknown pattern_id {inline_pid!r}.")
        if profile is not None:
            for inline_fid in _FACT_ID_RE.findall(text):
                if inline_fid not in valid_fact_ids:
                    violations.append(f"Claim {idx}: inline unknown fact_id {inline_fid!r}.")

        # Check numeric tokens appearing in claim text when referencing a pattern
        if pattern_id in patterns_by_id:
            pat = patterns_by_id[pattern_id]
            for num_match in re.finditer(r"(?<![A-Za-z_$\d])(\d+\.\d+(?:[eE][+-]?\d+)?)(?![A-Za-z_\d])", text):
                val = float(num_match.group(1))
                if pat.score_value is None or not _float_equal(val, pat.score_value):
                    violations.append(
                        f"Claim {idx}: unverified float {num_match.group(1)} in claim text for {pattern_id}."
                    )

    if explanation_text:
        if _CAUSAL_RE.search(explanation_text):
            violations.append("Explanation prose contains unsupported causal/significance language.")
        for inline_eid in _EVIDENCE_ID_RE.findall(explanation_text):
            if inline_eid not in package.witnesses_by_id:
                violations.append(f"Explanation prose cites unknown evidence_id {inline_eid!r}.")
        for inline_pid in _PATTERN_ID_RE.findall(explanation_text):
            if inline_pid not in patterns_by_id:
                violations.append(f"Explanation prose cites unknown pattern_id {inline_pid!r}.")

    return ClaimVerificationResult(
        passed=len(violations) == 0,
        violations=violations,
        checked_evidence_ids=sorted(set(checked_evidence_ids)),
        checked_numbers=checked_numbers,
    )


def _float_equal(a: float, b: float, tol: float = 1e-12) -> bool:
    if a == b:
        return True
    scale = max(1.0, abs(a), abs(b))
    return abs(a - b) <= tol * scale
