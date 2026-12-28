"""Command-line interface for llm-miner wrapping PeTTa hyperon-miner."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Dict, Optional

from .capability import DEFAULT_HYPERON_MINER_ROOT, resolve_corpus_path
from .config import render_run_preview, validate_config_payload
from .evidence import attach_verified_evidence
from .explainer import generate_grounded_explanation
from .llm_adapter import DEFAULT_OPENROUTER_MODEL, LLMClient, OpenRouterClient, translate_nl_to_config
from .profiler import apply_proposal_to_new_snapshot, profile_corpus
from .runner import run_petta_job


def _make_llm_client(provider: str, model: str) -> Optional[LLMClient]:
    if provider == "none":
        return None
    if provider == "openrouter":
        return OpenRouterClient(model=model)
    raise ValueError(f"Unsupported LLM provider: {provider}")


def _load_extra_corpora(snapshot_args: Optional[list[str]]) -> Dict[str, Path]:
    extra: Dict[str, Path] = {}
    for item in snapshot_args or []:
        if "=" not in item:
            raise ValueError(f"--snapshot must be ID=PATH, got {item!r}")
        cid, raw_path = item.split("=", 1)
        extra[cid.strip()] = Path(raw_path.strip()).resolve()
    return extra


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="llm-miner", description="PeTTa Hyperon Pattern Miner + Pretrained LLM CLI")
    parser.add_argument("--hyperon-miner-root", type=Path, default=DEFAULT_HYPERON_MINER_ROOT)
    parser.add_argument("--snapshot", action="append", help="Register approved snapshot as ID=PATH")
    sub = parser.add_subparsers(dest="command", required=True)

    # profile
    p_prof = sub.add_parser("profile", help="Deterministically inspect a .metta corpus")
    p_prof.add_argument("--corpus", required=True)
    p_prof.add_argument("--json", action="store_true")

    # propose-transform
    p_prop = sub.add_parser("propose-transform", help="Show unified diff preview for a preprocessing proposal")
    p_prop.add_argument("--corpus", required=True)
    p_prop.add_argument("--proposal", required=True)

    # apply-transform
    p_apply = sub.add_parser("apply-transform", help="Apply an approved proposal into a new immutable snapshot")
    p_apply.add_argument("--corpus", required=True)
    p_apply.add_argument("--proposal", required=True)
    p_apply.add_argument("--out-dir", type=Path, required=True)
    p_apply.add_argument("--new-id")

    # plan
    p_plan = sub.add_parser("plan", help="Translate natural language to a validated configuration preview")
    p_plan.add_argument("--query", required=True)
    p_plan.add_argument("--corpus")
    p_plan.add_argument("--llm", choices=["none", "openrouter"], default="none")
    p_plan.add_argument("--model", default=DEFAULT_OPENROUTER_MODEL)
    p_plan.add_argument("--json", action="store_true")

    # run
    p_run = sub.add_parser("run", help="Run PeTTa in an isolated job dir from manual JSON or NL query")
    p_run.add_argument("--config", type=Path, help="Path to manual JSON config")
    p_run.add_argument("--query", help="Natural-language mining request")
    p_run.add_argument("--corpus")
    p_run.add_argument("--llm", choices=["none", "openrouter"], default="none")
    p_run.add_argument("--model", default=DEFAULT_OPENROUTER_MODEL)
    p_run.add_argument("--jobs-dir", type=Path)
    p_run.add_argument("--explain", action="store_true")
    p_run.add_argument("--json", action="store_true")

    # evaluate
    p_eval = sub.add_parser("evaluate", help="Run Section 7 evaluation gates")
    p_eval.add_argument("--output", type=Path)
    p_eval.add_argument("--run-live-petta", action="store_true", help="Also run live PeTTa miner independence checks")

    args = parser.parse_args(argv)
    extra_corpora = _load_extra_corpora(args.snapshot)
    hm_root: Path = args.hyperon_miner_root.resolve()

    if args.command == "profile":
        cpath = resolve_corpus_path(args.corpus, hyperon_miner_root=hm_root, extra_corpora=extra_corpora)
        prof = profile_corpus(cpath, corpus_id=args.corpus)
        if args.json:
            print(json.dumps(prof.to_dict(), indent=2))
        else:
            print(f"Corpus: {prof.corpus_id} ({prof.snapshot_path})")
            print(f"SHA256: {prof.corpus_sha256}")
            print(f"Facts:  source={prof.source_fact_count}, active={prof.active_fact_count} ({prof.active_count_source})")
            print(f"Predicates: {prof.predicate_distribution}")
            print(f"Argument counts: {prof.argument_symbol_counts}")
            print(f"Issues: nested={len(prof.nested_expressions)}, malformed={len(prof.malformed_terms)}, duplicates={len(prof.duplicate_facts)}, spellings={len(prof.inconsistent_symbol_spellings)}")
            for prop in prof.proposals:
                print(f"  - [{prop.proposal_id}] {prop.title} (facts={prop.evidence_fact_ids})")
        return 0

    if args.command == "propose-transform":
        cpath = resolve_corpus_path(args.corpus, hyperon_miner_root=hm_root, extra_corpora=extra_corpora)
        prof = profile_corpus(cpath, corpus_id=args.corpus)
        matches = [p for p in prof.proposals if p.proposal_id == args.proposal]
        if not matches:
            print(f"Proposal '{args.proposal}' not found.", file=sys.stderr)
            return 1
        prop = matches[0]
        print(f"[{prop.proposal_id}] {prop.title}")
        print(f"Evidence: {prop.observed_evidence} ({prop.evidence_fact_ids})")
        print(f"Effect:   {prop.potential_support_effect}")
        print(prop.preview_diff)
        return 0

    if args.command == "apply-transform":
        cpath = resolve_corpus_path(args.corpus, hyperon_miner_root=hm_root, extra_corpora=extra_corpora)
        prof = profile_corpus(cpath, corpus_id=args.corpus)
        matches = [p for p in prof.proposals if p.proposal_id == args.proposal]
        if not matches:
            print(f"Proposal '{args.proposal}' not found.", file=sys.stderr)
            return 1
        res = apply_proposal_to_new_snapshot(cpath, matches[0], args.out_dir, new_corpus_id=args.new_id)
        print(json.dumps(res, indent=2))
        return 0

    if args.command == "plan":
        client = _make_llm_client(args.llm, args.model)
        prof_summary = None
        if args.corpus:
            cpath = resolve_corpus_path(args.corpus, hyperon_miner_root=hm_root, extra_corpora=extra_corpora)
            prof_summary = profile_corpus(cpath, corpus_id=args.corpus).summary_for_llm()
        draft, meta = translate_nl_to_config(
            args.query,
            corpus_id=args.corpus,
            llm_client=client,
            profile_summary=prof_summary,
            extra_corpora=extra_corpora,
        )
        if args.json:
            print(json.dumps({"config": draft.to_dict(), "llm_metadata": meta.to_dict()}, indent=2))
        else:
            if meta.used_fallback and meta.error:
                print(f"[Config LLM fallback reason: {meta.error}]")
            print(render_run_preview(draft))
        return 0

    if args.command == "run":
        llm_meta: Optional[Dict[str, Any]] = None
        client = _make_llm_client(args.llm, args.model)
        if args.config:
            payload = json.loads(args.config.read_text(encoding="utf-8"))
            draft = validate_config_payload(payload, extra_corpora=extra_corpora)
        elif args.query:
            prof_summary = None
            if args.corpus:
                cpath = resolve_corpus_path(args.corpus, hyperon_miner_root=hm_root, extra_corpora=extra_corpora)
                prof_summary = profile_corpus(cpath, corpus_id=args.corpus).summary_for_llm()
            draft, meta = translate_nl_to_config(
                args.query,
                corpus_id=args.corpus,
                llm_client=client,
                profile_summary=prof_summary,
                extra_corpora=extra_corpora,
            )
            llm_meta = meta.to_dict() if args.llm != "none" else None
            if meta.used_fallback and meta.error and not args.json:
                print(f"[Config LLM fallback reason: {meta.error}]", file=sys.stderr)
        else:
            print("Specify either --config or --query.", file=sys.stderr)
            return 2

        if draft.status != "ready":
            print(render_run_preview(draft))
            return 1

        cpath = resolve_corpus_path(draft.corpus_id, hyperon_miner_root=hm_root, extra_corpora=extra_corpora)
        prof = profile_corpus(cpath, corpus_id=draft.corpus_id)
        manifest = run_petta_job(
            draft,
            hyperon_miner_root=hm_root,
            extra_corpora=extra_corpora,
            jobs_base_dir=args.jobs_dir,
            llm_metadata=llm_meta,
        )
        pkg = attach_verified_evidence(
            manifest,
            prof,
            max_witnesses_per_pattern=draft.limits.max_witnesses_per_pattern,
        )
        if args.explain:
            expl = generate_grounded_explanation(
                pkg,
                profile=prof,
                llm_client=client,
                user_query=args.query,
            )
            if args.json:
                print(json.dumps({"package": pkg.to_dict(), "explanation": expl.to_dict()}, indent=2))
            else:
                print(expl.rendered_output)
        else:
            if args.json:
                print(json.dumps(pkg.to_dict(), indent=2))
            else:
                print(pkg.deterministic_summary)
        return 0 if manifest.status == "complete" else 1

    if args.command == "evaluate":
        from .eval.benchmarks import run_full_evaluation

        report = run_full_evaluation(
            hyperon_miner_root=hm_root,
            run_live_petta=args.run_live_petta,
        )
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report["summary"], indent=2))
        return 0 if report["summary"]["all_gates_passed"] else 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
