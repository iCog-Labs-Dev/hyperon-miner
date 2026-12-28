"""Deterministic MeTTa corpus profiler and evidence-linked preprocessing proposals (T4)."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
import difflib
import hashlib
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple

from .sexpr import Atom, ParsedExpression, format_sexpr, parse_metta_document


@dataclass(frozen=True)
class SourceFactRecord:
    """One parsed top-level expression from a frozen .metta snapshot."""

    fact_id: str
    line: int
    end_line: int
    col: int
    raw_text: str
    canonical_text: str
    predicate: Optional[str]
    arity: int
    has_nested_expr: bool
    is_definition_rule: bool

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PreprocessingProposal:
    """Evidence-linked preprocessing suggestion that never mutates the source corpus."""

    proposal_id: str
    kind: str
    title: str
    observed_evidence: str
    evidence_fact_ids: List[str]
    proposed_change: str
    affected_fact_count: int
    potential_support_effect: str
    reversible: bool
    preview_diff: str
    replacement_map: Dict[str, str] = field(default_factory=dict)
    drop_fact_ids: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class CorpusProfile:
    """Full deterministic profile of a .metta corpus snapshot."""

    corpus_id: str
    snapshot_path: str
    corpus_sha256: str
    estimated_bytes: int
    line_count: int
    source_fact_count: int
    active_fact_count: int
    active_count_source: str
    predicate_distribution: Dict[str, int]
    arity_distribution: Dict[str, int]
    predicate_arity_distribution: Dict[str, int]
    argument_symbol_counts: Dict[str, Dict[str, int]]
    nested_expressions: List[Dict[str, Any]]
    malformed_terms: List[Dict[str, Any]]
    duplicate_facts: List[Dict[str, Any]]
    inconsistent_symbol_spellings: List[Dict[str, Any]]
    sample_facts: List[Dict[str, Any]]
    facts: List[SourceFactRecord]
    proposals: List[PreprocessingProposal]

    def summary_for_llm(self, max_sample: int = 10) -> Dict[str, Any]:
        """Return a bounded, read-only summary safe to send to an LLM."""
        return {
            "corpus_id": self.corpus_id,
            "corpus_sha256": self.corpus_sha256,
            "source_fact_count": self.source_fact_count,
            "active_fact_count": self.active_fact_count,
            "predicate_distribution": self.predicate_distribution,
            "arity_distribution": self.arity_distribution,
            "argument_symbol_counts": self.argument_symbol_counts,
            "nested_expression_count": len(self.nested_expressions),
            "malformed_term_count": len(self.malformed_terms),
            "duplicate_group_count": len(self.duplicate_facts),
            "inconsistent_spelling_count": len(self.inconsistent_symbol_spellings),
            "sample_facts": self.sample_facts[:max_sample],
        }

    def to_dict(self, include_all_facts: bool = False) -> Dict[str, Any]:
        d = asdict(self)
        if not include_all_facts:
            d.pop("facts", None)
        return d


def _has_nested_list(expr: Atom) -> bool:
    if not isinstance(expr, list):
        return False
    return any(isinstance(child, list) for child in expr)


def _normalize_spelling_key(sym: str) -> str:
    return re.sub(r"[-_]", "", sym).lower()


def _one_char_typo(a: str, b: str) -> bool:
    if len(a) < 4 or len(b) < 4 or abs(len(a) - len(b)) > 1:
        return False
    if a == b:
        return False
    matches = difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio()
    # Edit distance 1 for length >= 4 gives ratio >= 2*3/7 = 0.857
    if len(a) == len(b):
        diffs = sum(1 for x, y in zip(a.lower(), b.lower()) if x != y)
        return diffs == 1
    shorter, longer = (a.lower(), b.lower()) if len(a) < len(b) else (b.lower(), a.lower())
    for i in range(len(longer)):
        if longer[:i] + longer[i + 1 :] == shorter:
            return True
    return matches >= 0.9


def profile_corpus(
    corpus_path: Path,
    corpus_id: str = "custom",
    sample_limit: int = 12,
    petta_active_count: Optional[int] = None,
) -> CorpusProfile:
    """Deterministically profile a .metta file without modifying it."""
    raw_bytes = corpus_path.read_bytes()
    corpus_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    text = raw_bytes.decode("utf-8", errors="replace")
    parsed = parse_metta_document(text)

    facts: List[SourceFactRecord] = []
    pred_counts: Counter[str] = Counter()
    arity_counts: Counter[str] = Counter()
    pred_arity_counts: Counter[str] = Counter()
    arg_symbol_counts: Dict[str, Counter[str]] = defaultdict(Counter)
    arg_symbol_fact_ids: Dict[Tuple[str, int, str], List[str]] = defaultdict(list)
    canonical_groups: Dict[str, List[SourceFactRecord]] = defaultdict(list)
    nested_expressions: List[Dict[str, Any]] = []
    definition_rules = 0

    for idx, pexpr in enumerate(parsed.expressions, start=1):
        fact_id = f"f_{idx:04d}"
        expr = pexpr.expr
        canonical_text = format_sexpr(expr)
        is_def = isinstance(expr, list) and len(expr) > 0 and expr[0] == "="
        if is_def:
            definition_rules += 1

        if isinstance(expr, list) and expr:
            head = expr[0]
            predicate = head if isinstance(head, str) else "<expr-head>"
            arity = len(expr) - 1
            pred_counts[predicate] += 1
            arity_counts[str(arity)] += 1
            pred_arity_counts[f"{predicate}/{arity}"] += 1
            for pos, arg in enumerate(expr[1:], start=1):
                if isinstance(arg, str) and not arg.startswith("$"):
                    key = f"{predicate}[arg{pos}]"
                    arg_symbol_counts[key][arg] += 1
                    arg_symbol_fact_ids[(predicate, pos, arg)].append(fact_id)
        else:
            predicate = str(expr) if isinstance(expr, str) else None
            arity = 0
            arity_counts["0"] += 1

        nested = _has_nested_list(expr)
        rec = SourceFactRecord(
            fact_id=fact_id,
            line=pexpr.start_line,
            end_line=pexpr.end_line,
            col=pexpr.start_col,
            raw_text=pexpr.raw_text,
            canonical_text=canonical_text,
            predicate=predicate,
            arity=arity,
            has_nested_expr=nested,
            is_definition_rule=is_def,
        )
        facts.append(rec)
        canonical_groups[canonical_text].append(rec)
        if nested:
            nested_expressions.append(
                {
                    "fact_id": fact_id,
                    "line": pexpr.start_line,
                    "raw_text": canonical_text,
                }
            )

    duplicate_facts: List[Dict[str, Any]] = []
    for ctext, group in canonical_groups.items():
        if len(group) > 1:
            duplicate_facts.append(
                {
                    "canonical_text": ctext,
                    "count": len(group),
                    "fact_ids": [g.fact_id for g in group],
                    "lines": [g.line for g in group],
                }
            )

    # Detect inconsistent spellings within each (predicate, position)
    inconsistent_spellings: List[Dict[str, Any]] = []
    seen_pairs: set[Tuple[str, int, str, str]] = set()
    by_slot: Dict[Tuple[str, int], List[str]] = defaultdict(list)
    for (pred, pos, sym) in sorted(arg_symbol_fact_ids.keys()):
        by_slot[(pred, pos)].append(sym)

    for (pred, pos), syms in sorted(by_slot.items()):
        for i, s1 in enumerate(syms):
            for s2 in syms[i + 1 :]:
                norm1, norm2 = _normalize_spelling_key(s1), _normalize_spelling_key(s2)
                reason = None
                if s1 != s2 and norm1 == norm2:
                    reason = "case_or_separator_variant"
                elif _one_char_typo(s1, s2):
                    reason = "single_character_edit"
                if reason:
                    pair_key = (pred, pos, min(s1, s2), max(s1, s2))
                    if pair_key not in seen_pairs:
                        seen_pairs.add(pair_key)
                        fids1 = arg_symbol_fact_ids[(pred, pos, s1)]
                        fids2 = arg_symbol_fact_ids[(pred, pos, s2)]
                        inconsistent_spellings.append(
                            {
                                "predicate": pred,
                                "position": pos,
                                "symbols": [s1, s2],
                                "counts": {s1: len(fids1), s2: len(fids2)},
                                "fact_ids": sorted(fids1 + fids2),
                                "reason": reason,
                            }
                        )

    malformed = [
        {
            "message": err.message,
            "line": err.line,
            "col": err.col,
            "snippet": err.snippet,
        }
        for err in parsed.errors
    ]

    # Estimated active fact count (excluding `=` rule definitions; PeTTa import! loads remaining forms as atoms)
    estimated_active = len(facts) - definition_rules
    active_count = petta_active_count if petta_active_count is not None else estimated_active
    active_source = "petta_import" if petta_active_count is not None else "deterministic_estimate"

    proposals = _build_proposals(
        text=text,
        corpus_path=corpus_path,
        facts=facts,
        duplicate_facts=duplicate_facts,
        inconsistent_spellings=inconsistent_spellings,
        nested_expressions=nested_expressions,
        malformed_terms=malformed,
    )

    sample = [
        {"fact_id": f.fact_id, "line": f.line, "text": f.canonical_text}
        for f in facts[:sample_limit]
    ]

    return CorpusProfile(
        corpus_id=corpus_id,
        snapshot_path=str(corpus_path),
        corpus_sha256=corpus_sha256,
        estimated_bytes=len(raw_bytes),
        line_count=text.count("\n") + (1 if text else 0),
        source_fact_count=len(facts),
        active_fact_count=active_count,
        active_count_source=active_source,
        predicate_distribution=dict(sorted(pred_counts.items())),
        arity_distribution=dict(sorted(arity_counts.items())),
        predicate_arity_distribution=dict(sorted(pred_arity_counts.items())),
        argument_symbol_counts={k: dict(sorted(v.items())) for k, v in sorted(arg_symbol_counts.items())},
        nested_expressions=nested_expressions,
        malformed_terms=malformed,
        duplicate_facts=duplicate_facts,
        inconsistent_symbol_spellings=inconsistent_spellings,
        sample_facts=sample,
        facts=facts,
        proposals=proposals,
    )


def _build_proposals(
    text: str,
    corpus_path: Path,
    facts: List[SourceFactRecord],
    duplicate_facts: List[Dict[str, Any]],
    inconsistent_spellings: List[Dict[str, Any]],
    nested_expressions: List[Dict[str, Any]],
    malformed_terms: List[Dict[str, Any]],
) -> List[PreprocessingProposal]:
    proposals: List[PreprocessingProposal] = []
    lines = text.splitlines(keepends=True)
    fact_by_id = {f.fact_id: f for f in facts}

    # 1. Spelling normalization proposals (one per inconsistent pair, without auto-merging)
    for idx, item in enumerate(inconsistent_spellings, start=1):
        s1, s2 = item["symbols"]
        c1, c2 = item["counts"][s1], item["counts"][s2]
        target, source = (s1, s2) if c1 >= c2 else (s2, s1)
        fids = item["fact_ids"]
        affected_lines = [fact_by_id[fid].line for fid in fids if source in fact_by_id[fid].raw_text]
        new_lines = list(lines)
        token_re = re.compile(rf"(?<![^\s()]){re.escape(source)}(?![^\s()])")
        for ln in affected_lines:
            new_lines[ln - 1] = token_re.sub(target, new_lines[ln - 1])
        diff = "".join(
            difflib.unified_diff(
                lines,
                new_lines,
                fromfile=f"{corpus_path.name} (frozen)",
                tofile=f"{corpus_path.stem}.normalized.metta (preview)",
            )
        )
        proposals.append(
            PreprocessingProposal(
                proposal_id=f"prop_spell_{idx:02d}",
                kind="normalize_symbol_spelling",
                title=f"Normalize '{source}' to '{target}' in {item['predicate']} arg {item['position']}",
                observed_evidence=(
                    f"Symbols '{s1}' ({c1}x) and '{s2}' ({c2}x) appear in {item['predicate']} "
                    f"position {item['position']} ({item['reason']})."
                ),
                evidence_fact_ids=fids,
                proposed_change=f"Replace token '{source}' with '{target}' on line(s) {affected_lines} in a new snapshot.",
                affected_fact_count=len(affected_lines),
                potential_support_effect=(
                    f"Merges '{source}' matches into '{target}', increasing support for patterns referencing '{target}'."
                ),
                reversible=True,
                preview_diff=diff,
                replacement_map={source: target},
            )
        )

    # 2. Duplicate facts proposal
    if duplicate_facts:
        all_dup_fids = [fid for grp in duplicate_facts for fid in grp["fact_ids"]]
        drop_fids = [fid for grp in duplicate_facts for fid in grp["fact_ids"][1:]]
        drop_lines = {fact_by_id[fid].line for fid in drop_fids}
        new_lines = [line for i, line in enumerate(lines, start=1) if i not in drop_lines]
        diff = "".join(
            difflib.unified_diff(
                lines,
                new_lines,
                fromfile=f"{corpus_path.name} (frozen)",
                tofile=f"{corpus_path.stem}.dedup.metta (preview)",
            )
        )
        proposals.append(
            PreprocessingProposal(
                proposal_id="prop_dedup_01",
                kind="deduplicate_exact",
                title=f"Review {len(drop_fids)} exact duplicate fact(s)",
                observed_evidence=f"Found {len(duplicate_facts)} duplicate expression group(s) across {len(all_dup_fids)} facts.",
                evidence_fact_ids=all_dup_fids,
                proposed_change=f"Drop repeated occurrences {drop_fids} in a new snapshot (keep first occurrence).",
                affected_fact_count=len(drop_fids),
                potential_support_effect="Reduces PeTTa match multiplicity and total database size; may lower support counts.",
                reversible=True,
                preview_diff=diff,
                drop_fact_ids=drop_fids,
            )
        )

    # 3. Nested expressions diagnostic
    if nested_expressions:
        fids = [item["fact_id"] for item in nested_expressions]
        proposals.append(
            PreprocessingProposal(
                proposal_id="prop_nested_01",
                kind="flatten_or_wrap_nested",
                title=f"Inspect {len(nested_expressions)} nested expression(s) before mining",
                observed_evidence=f"Detected {len(nested_expressions)} fact(s) containing nested sub-expressions.",
                evidence_fact_ids=fids,
                proposed_change="Introduce an explicit reified predicate adapter or filter nested facts in a derived snapshot.",
                affected_fact_count=len(nested_expressions),
                potential_support_effect="Changes structural specialization depth and candidate pattern arity.",
                reversible=True,
                preview_diff="(Requires domain-specific predicate flattening schema; no automatic rewrite emitted.)",
            )
        )

    # 4. Malformed terms diagnostic
    if malformed_terms:
        lines_list = [str(m["line"]) for m in malformed_terms]
        proposals.append(
            PreprocessingProposal(
                proposal_id="prop_syntax_01",
                kind="quarantine_malformed",
                title=f"Fix {len(malformed_terms)} malformed MeTTa expression(s)",
                observed_evidence=f"Parser reported syntax error(s) at line(s): {', '.join(lines_list)}.",
                evidence_fact_ids=[],
                proposed_change="Repair or remove malformed lines in a new snapshot before PeTTa import.",
                affected_fact_count=len(malformed_terms),
                potential_support_effect="Prevents PeTTa load failure or partial atom ingestion.",
                reversible=True,
                preview_diff="(Manual syntax review required on reported lines.)",
            )
        )

    return proposals


def apply_proposal_to_new_snapshot(
    source_path: Path,
    proposal: PreprocessingProposal,
    output_dir: Path,
    new_corpus_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Apply a reviewed proposal to create a NEW immutable snapshot, leaving source_path untouched."""
    if not proposal.replacement_map and not proposal.drop_fact_ids:
        raise ValueError(f"Proposal '{proposal.proposal_id}' requires manual domain editing and has no automatic transform.")

    source_bytes = source_path.read_bytes()
    source_sha256 = hashlib.sha256(source_bytes).hexdigest()
    text = source_bytes.decode("utf-8", errors="replace")
    parsed = parse_metta_document(text)
    fact_lines = {f"f_{i:04d}": expr.start_line for i, expr in enumerate(parsed.expressions, start=1)}

    lines = text.splitlines(keepends=True)
    if proposal.replacement_map:
        for src_tok, dst_tok in proposal.replacement_map.items():
            token_re = re.compile(rf"(?<![^\s()]){re.escape(src_tok)}(?![^\s()])")
            lines = [token_re.sub(dst_tok, line) for line in lines]

    if proposal.drop_fact_ids:
        drop_lines = {fact_lines[fid] for fid in proposal.drop_fact_ids if fid in fact_lines}
        lines = [line for idx, line in enumerate(lines, start=1) if idx not in drop_lines]

    output_dir.mkdir(parents=True, exist_ok=True)
    snapshot_name = f"{source_path.stem}__{proposal.proposal_id}.metta"
    dest_path = (output_dir / snapshot_name).resolve()
    new_text = "".join(lines)
    dest_path.write_text(new_text, encoding="utf-8")
    new_sha256 = hashlib.sha256(dest_path.read_bytes()).hexdigest()

    return {
        "new_corpus_id": new_corpus_id or f"{source_path.stem}_{proposal.proposal_id}",
        "source_path": str(source_path),
        "source_sha256": source_sha256,
        "snapshot_path": str(dest_path),
        "snapshot_sha256": new_sha256,
        "proposal_id": proposal.proposal_id,
    }
