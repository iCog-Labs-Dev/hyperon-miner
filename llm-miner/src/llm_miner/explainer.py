"""Grounded evidence-backed explanation generator with deterministic fallback (T7)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import time
from typing import Any, Dict, List, Optional

from .capability import CONFIG_SCHEMA_VERSION
from .evidence import (
    ClaimVerificationResult,
    VerifiedResultPackage,
    verify_explanation_claims,
)
from .llm_adapter import EXPLAIN_PROMPT_VERSION, LLMCallMetadata, LLMClient, extract_json_object
from .profiler import CorpusProfile


@dataclass(frozen=True)
class GroundedExplanation:
    """Explanation bundle separating computed values, verified claims, and verification status."""

    run_id: str
    computed_records_table: List[Dict[str, Any]]
    narrative: str
    claims: List[Dict[str, Any]]
    verification: ClaimVerificationResult
    llm_metadata: LLMCallMetadata
    used_deterministic_fallback: bool
    rendered_output: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "run_id": self.run_id,
            "computed_records_table": self.computed_records_table,
            "narrative": self.narrative,
            "claims": self.claims,
            "verification": self.verification.to_dict(),
            "llm_metadata": self.llm_metadata.to_dict(),
            "used_deterministic_fallback": self.used_deterministic_fallback,
            "rendered_output": self.rendered_output,
        }


def _ordered_patterns(package: VerifiedResultPackage, top_k: int) -> List[Any]:
    return sorted(
        package.manifest.patterns,
        key=lambda p: (-p.score_value, -(p.support or 0), p.pattern_id)
        if p.score_value is not None
        else (-(p.support or 0), p.pattern_id),
    )[:top_k]


def build_explanation_prompts(
    package: VerifiedResultPackage,
    user_query: Optional[str] = None,
    top_k: int = 5,
) -> tuple[str, str]:
    """Build prompts containing ONLY verified manifest records and bounded witnesses."""
    manifest = package.manifest
    selected = _ordered_patterns(package, top_k=top_k)
    records_payload = []
    for p in selected:
        wits = package.witnesses_by_pattern.get(p.pattern_id, [])
        records_payload.append(
            {
                "pattern_id": p.pattern_id,
                "raw_pattern": p.raw_pattern,
                "canonical_pattern": p.canonical_pattern,
                "support": p.support,
                "support_source": p.support_source,
                "score_mode": p.score_mode,
                "score_value": p.score_value,
                "normalization": p.normalization,
                "witness_count_total": p.witness_count_total,
                "witnesses_truncated": p.witnesses_truncated,
                "witnesses": [w.to_dict() for w in wits[:2]],
            }
        )

    system_prompt = (
        "You explain verified PeTTa pattern mining results. Return ONLY a compact JSON object:\n"
        '{"narrative": str, "claims": [{"text": str, "pattern_id": str|null, '
        '"evidence_ids": [str], "fact_ids": [str], "quoted_support": int|null, '
        '"quoted_score": float|null, "quoted_mode": str|null, "manifest_field": str|null}]}\n\n'
        "Strict faithfulness rules:\n"
        "- Keep narrative concise (2-4 sentences) and include at most 5 concise claims.\n"
        "- Quote exact integer support and exact float score_value verbatim from the input JSON; never estimate, round, or include extra unverified floats (like db_ratio) inside claim text.\n"
        "- If support is null/not-yet-verified, abstain and state support is unknown (and set quoted_support=null).\n"
        "- Every claim referencing a pattern must set pattern_id, quoted_support, quoted_score, quoted_mode, and valid evidence_ids & fact_ids copied from that pattern's witnesses.\n"
        "- Describe support as PeTTa matching assignments, not automatically as distinct entities.\n"
        "- Never claim causality, proof, or statistical significance from a surprisingness score.\n"
        "- Never claim the sample witnesses show all matches if witnesses_truncated is true.\n"
        "- If status is not 'complete', explicitly disclose that the run was incomplete/partial/failed."
    )
    user_payload = {
        "user_query": user_query,
        "run_id": manifest.run_id,
        "corpus_id": manifest.corpus_id,
        "corpus_sha256": manifest.corpus_sha256,
        "status": manifest.status,
        "total_patterns": len(manifest.patterns),
        "records": records_payload,
    }
    return system_prompt, json.dumps(user_payload, indent=2)


def build_deterministic_claims(package: VerifiedResultPackage, top_k: int = 10) -> List[Dict[str, Any]]:
    """Build structured, verifier-passing claims directly from the verified package."""
    manifest = package.manifest
    claims: List[Dict[str, Any]] = [
        {
            "text": (
                f"Run {manifest.run_id} on {manifest.corpus_id} finished with status={manifest.status}"
                + (" (incomplete run; results may be partial)." if manifest.status != "complete" else ".")
            ),
            "pattern_id": None,
            "evidence_ids": [],
            "fact_ids": [],
            "quoted_support": None,
            "quoted_score": None,
            "quoted_mode": None,
            "manifest_field": "status",
        }
    ]
    for p in manifest.patterns[:top_k]:
        wits = package.witnesses_by_pattern.get(p.pattern_id, [])
        ev_ids = [w.evidence_id for w in wits[:2]]
        fact_ids = [fid for w in wits[:2] for fid in w.source_fact_ids]
        if p.score_value is not None:
            sup_phrase = (
                f"verified support {p.support} (via {p.support_source})"
                if p.support is not None
                else "unverified support (unknown)"
            )
            text = (
                f"Pattern {p.canonical_pattern} ({p.pattern_id}) received {p.score_mode} "
                f"score {p.score_value!r} (normalization={p.normalization}) with {sup_phrase}."
            )
        else:
            text = (
                f"Pattern {p.canonical_pattern} ({p.pattern_id}) has support {p.support} "
                f"matching assignments (via {p.support_source})."
            )
        claims.append(
            {
                "text": text,
                "pattern_id": p.pattern_id,
                "evidence_ids": ev_ids,
                "fact_ids": fact_ids,
                "quoted_support": p.support,
                "quoted_score": p.score_value,
                "quoted_mode": p.score_mode,
                "manifest_field": "patterns",
            }
        )
    return claims


def generate_grounded_explanation(
    package: VerifiedResultPackage,
    profile: Optional[CorpusProfile] = None,
    llm_client: Optional[LLMClient] = None,
    user_query: Optional[str] = None,
    top_k: int = 10,
) -> GroundedExplanation:
    """Generate an explanation via LLM (if available) and enforce claim verification + fallback."""
    ordered = _ordered_patterns(package, top_k=top_k)
    computed_table = [
        {
            "pattern_id": p.pattern_id,
            "raw_pattern": p.raw_pattern,
            "canonical_pattern": p.canonical_pattern,
            "support": p.support,
            "support_source": p.support_source,
            "score_mode": p.score_mode,
            "score_value": p.score_value,
            "normalization": p.normalization,
            "evidence_ids": p.evidence_ids,
        }
        for p in ordered
    ]

    t0 = time.perf_counter()
    if llm_client is None:
        det_claims = build_deterministic_claims(package, top_k=top_k)
        ver = verify_explanation_claims(
            det_claims, package=package, profile=profile, explanation_text=package.deterministic_summary
        )
        meta = LLMCallMetadata(
            provider="deterministic",
            model="template-v1",
            prompt_version=EXPLAIN_PROMPT_VERSION,
            schema_version=CONFIG_SCHEMA_VERSION,
            latency_ms=round((time.perf_counter() - t0) * 1000, 2),
            used_fallback=False,
            raw_response_valid=True,
        )
        rendered = _render_side_by_side(computed_table, package.deterministic_summary, det_claims, ver, False, None)
        return GroundedExplanation(
            run_id=package.manifest.run_id,
            computed_records_table=computed_table,
            narrative=package.deterministic_summary,
            claims=det_claims,
            verification=ver,
            llm_metadata=meta,
            used_deterministic_fallback=False,
            rendered_output=rendered,
        )

    sys_p, usr_p = build_explanation_prompts(package, user_query=user_query, top_k=min(top_k, 5))
    fallback_reason: Optional[str] = None
    try:
        raw = llm_client.complete_json(sys_p, usr_p)
        parsed = extract_json_object(raw)
        narrative = str(parsed.get("narrative") or "").strip()
        claims = parsed.get("claims")
        if not narrative or not isinstance(claims, list):
            raise ValueError("LLM explanation must contain non-empty 'narrative' and list 'claims'.")
        ver = verify_explanation_claims(
            claims, package=package, profile=profile, explanation_text=narrative
        )
        if ver.passed:
            meta = LLMCallMetadata(
                provider=llm_client.provider_name,
                model=llm_client.model_name,
                prompt_version=EXPLAIN_PROMPT_VERSION,
                schema_version=CONFIG_SCHEMA_VERSION,
                latency_ms=round((time.perf_counter() - t0) * 1000, 2),
                used_fallback=False,
                raw_response_valid=True,
            )
            rendered = _render_side_by_side(computed_table, narrative, claims, ver, False, None)
            return GroundedExplanation(
                run_id=package.manifest.run_id,
                computed_records_table=computed_table,
                narrative=narrative,
                claims=claims,
                verification=ver,
                llm_metadata=meta,
                used_deterministic_fallback=False,
                rendered_output=rendered,
            )
        fallback_reason = "Claim verification failed: " + "; ".join(ver.violations)
    except (ValueError, json.JSONDecodeError, RuntimeError) as exc:
        fallback_reason = str(exc)

    # Fallback to verified deterministic template summary
    det_claims = build_deterministic_claims(package, top_k=top_k)
    det_ver = verify_explanation_claims(
        det_claims, package=package, profile=profile, explanation_text=package.deterministic_summary
    )
    meta = LLMCallMetadata(
        provider=llm_client.provider_name,
        model=llm_client.model_name,
        prompt_version=EXPLAIN_PROMPT_VERSION,
        schema_version=CONFIG_SCHEMA_VERSION,
        latency_ms=round((time.perf_counter() - t0) * 1000, 2),
        used_fallback=True,
        raw_response_valid=False,
        error=fallback_reason,
    )
    rendered = _render_side_by_side(
        computed_table, package.deterministic_summary, det_claims, det_ver, True, fallback_reason
    )
    return GroundedExplanation(
        run_id=package.manifest.run_id,
        computed_records_table=computed_table,
        narrative=package.deterministic_summary,
        claims=det_claims,
        verification=det_ver,
        llm_metadata=meta,
        used_deterministic_fallback=True,
        rendered_output=rendered,
    )


def _render_side_by_side(
    computed_table: List[Dict[str, Any]],
    narrative: str,
    claims: List[Dict[str, Any]],
    verification: ClaimVerificationResult,
    used_fallback: bool,
    fallback_reason: Optional[str],
) -> str:
    lines = ["=== Computed PeTTa Results (Verified) ==="]
    for row in computed_table:
        score_str = (
            f", {row['score_mode']}={row['score_value']!r} (norm={row['normalization']})"
            if row["score_value"] is not None
            else ""
        )
        sup_str = f"support={row['support']} [{row['support_source']}]" if row["support"] is not None else "support=unknown"
        lines.append(f"- {row['pattern_id']}: {row['raw_pattern']} | {sup_str}{score_str} | witnesses={row['evidence_ids'][:3]}")
    lines.append("")
    lines.append("=== Explanation" + (" (Deterministic Fallback)" if used_fallback else " (Evidence-Verified)") + " ===")
    if used_fallback and fallback_reason:
        lines.append(f"[LLM fallback reason: {fallback_reason}]")
    lines.append(narrative)
    lines.append("")
    lines.append(
        f"Verification: passed={verification.passed}, checked_evidence_ids={len(verification.checked_evidence_ids)}, "
        f"checked_numbers={len(verification.checked_numbers)}, claims={len(claims)}"
    )
    return "\n".join(lines)
