"""Unit tests covering T2-T4, T6-T8 contracts without requiring live PeTTa."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from llm_miner.capability import DEFAULT_HYPERON_MINER_ROOT, resolve_corpus_path
from llm_miner.config import ConfigValidationError, render_run_preview, to_petta_invocation, validate_config_payload
from llm_miner.eval.benchmarks import run_full_evaluation
from llm_miner.evidence import attach_verified_evidence, verify_explanation_claims
from llm_miner.explainer import generate_grounded_explanation
from llm_miner.llm_adapter import (
    CallableMockClient,
    DEFAULT_OPENROUTER_MODEL,
    OpenRouterClient,
    translate_nl_to_config,
)
from llm_miner.profiler import apply_proposal_to_new_snapshot, profile_corpus
from llm_miner.runner import MinedPatternRecord, RunManifest, parse_petta_result_lines
from llm_miner.sexpr import canonicalize_pattern, parse_single_sexpr, petta_match_assignments


class TestSexprAndCanonicalization(unittest.TestCase):
    def test_alpha_equivalence_and_topology_preservation(self) -> None:
        # Commuted conjunction with alpha-renamed vars should share canonical pattern_id
        p1 = parse_single_sexpr("(, (Inheritance $_627562 sodaDrinker) (Inheritance $_627562 human))")
        p2 = parse_single_sexpr("(, (Inheritance $_10 human) (Inheritance $_10 sodaDrinker))")
        _, c1, id1 = canonicalize_pattern(p1)
        _, c2, id2 = canonicalize_pattern(p2)
        self.assertEqual(c1, c2)
        self.assertEqual(id1, id2)

        # Distinct variable sharing topologies MUST NOT merge!
        t1 = parse_single_sexpr("(, (Inheritance $_0 $_1) (Inheritance $_0 $_2))")  # same subject
        t2 = parse_single_sexpr("(, (Inheritance $_0 $_1) (Inheritance $_2 $_1))")  # same object
        _, ct1, tid1 = canonicalize_pattern(t1)
        _, ct2, tid2 = canonicalize_pattern(t2)
        self.assertNotEqual(ct1, ct2)
        self.assertNotEqual(tid1, tid2)


class TestConfigValidationAndLLM(unittest.TestCase):
    def test_valid_example_from_section_4_1(self) -> None:
        cfg = validate_config_payload(
            {
                "status": "ready",
                "corpus_id": "inheritance-fixture",
                "initial_pattern_id": "generic-seed",
                "min_support": 10,
                "depth": 0,
                "surprisingness_mode": "none",
                "normalization": "none",
                "db_ratio": "none",
                "conjunction_expansion": True,
                "assumptions": [],
            }
        )
        self.assertEqual(
            to_petta_invocation(cfg),
            "(PatternMiner.MineWith &res &db $x 10 0 none False 0.2 True)",
        )
        self.assertIn("inheritance-fixture", render_run_preview(cfg))

    def test_rejects_unsafe_and_unsupported_configs(self) -> None:
        bad_payloads = [
            {"status": "ready", "corpus_id": "inheritance-fixture", "raw_pattern": "(Exec)", "min_support": 5},
            {"status": "ready", "corpus_id": "unknown-corpus", "min_support": 5},
            {"status": "ready", "corpus_id": "inheritance-fixture", "initial_pattern_id": "$x", "min_support": 5},
            {"status": "ready", "corpus_id": "inheritance-fixture", "min_support": 0},
            {"status": "ready", "corpus_id": "inheritance-fixture", "min_support": 5, "depth": 2},
            {"status": "ready", "corpus_id": "inheritance-fixture", "min_support": 5, "surprisingness_mode": "jsd"},
            {
                "status": "ready",
                "corpus_id": "inheritance-fixture",
                "min_support": 5,
                "depth": 1,
                "conjunction_expansion": False,
            },
            {
                "status": "ready",
                "corpus_id": "inheritance-fixture",
                "min_support": 5,
                "surprisingness_mode": "isurp",
                "conjunction_expansion": False,
            },
        ]
        for payload in bad_payloads:
            with self.assertRaises(ConfigValidationError, msg=f"Should reject {payload}"):
                validate_config_payload(payload)

    def test_llm_fallback_on_unsafe_output(self) -> None:
        self.assertEqual(DEFAULT_OPENROUTER_MODEL, "google/gemini-2.5-flash-lite")
        malicious = CallableMockClient(
            lambda s, u: '{"status":"ready","corpus_id":"inheritance-fixture","metta_code":"!(shell)","min_support":5}'
        )
        draft, meta = translate_nl_to_config(
            "Find two-clause patterns in inheritance-fixture with at least 10 matches.",
            corpus_id="inheritance-fixture",
            llm_client=malicious,
            allow_fallback=True,
        )
        self.assertTrue(meta.used_fallback)
        self.assertFalse(meta.raw_response_valid)
        self.assertEqual(draft.min_support, 10)

    def test_openrouter_reads_dotenv_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            env_path.write_text('OPENROUTER_API_KEY="sk-test-dotenv"\n', encoding="utf-8")
            client = OpenRouterClient(env_search_dirs=[Path(tmp)])
            self.assertEqual(client._api_key, "sk-test-dotenv")


class TestProfilerAndProposals(unittest.TestCase):
    def test_worked_inheritance_fixture_counts(self) -> None:
        path = resolve_corpus_path("inheritance-fixture", hyperon_miner_root=DEFAULT_HYPERON_MINER_ROOT)
        prof = profile_corpus(path, corpus_id="inheritance-fixture")
        self.assertEqual(prof.source_fact_count, 60)
        self.assertEqual(prof.active_fact_count, 60)
        self.assertEqual(
            prof.argument_symbol_counts["Inheritance[arg2]"],
            {"human": 20, "man": 10, "sodaDrinker": 10, "ugly": 10, "woman": 10},
        )

    def test_spelling_proposal_and_immutable_snapshot(self) -> None:
        path = resolve_corpus_path("very-small-ugly", hyperon_miner_root=DEFAULT_HYPERON_MINER_ROOT)
        prof = profile_corpus(path, corpus_id="very-small-ugly")
        spell_props = [p for p in prof.proposals if p.kind == "normalize_symbol_spelling"]
        self.assertTrue(spell_props)
        self.assertIn("cason", spell_props[0].observed_evidence)
        with tempfile.TemporaryDirectory() as tmp:
            res = apply_proposal_to_new_snapshot(path, spell_props[0], Path(tmp))
            self.assertNotEqual(res["source_sha256"], res["snapshot_sha256"])
            self.assertEqual(profile_corpus(path, "very-small-ugly").corpus_sha256, prof.corpus_sha256)


class TestEvidenceAndExplainer(unittest.TestCase):
    def test_witness_retrieval_and_claim_verifier(self) -> None:
        path = resolve_corpus_path("inheritance-fixture", hyperon_miner_root=DEFAULT_HYPERON_MINER_ROOT)
        prof = profile_corpus(path, corpus_id="inheritance-fixture")
        cfg = validate_config_payload(
            {"status": "ready", "corpus_id": "inheritance-fixture", "min_support": 10, "depth": 0}
        )
        raw_lines = [
            "(supportOf (, (Inheritance $_1 sodaDrinker) (Inheritance $_1 human)) 10)",
            "(supportOf (, (Inheritance $_2 $_3) (Inheritance $_4 $_3)) 800)",
        ]
        recs, errs = parse_petta_result_lines(raw_lines, cfg)
        self.assertEqual(errs, [])
        self.assertEqual(len(recs), 2)

        manifest = RunManifest(
            run_id="run_test_01",
            timestamp_utc="2026-11-24T00:00:00Z",
            status="complete",
            corpus_id="inheritance-fixture",
            corpus_sha256=prof.corpus_sha256,
            snapshot_path=str(path),
            petta_revision="fea83178",
            miner_revision="80e80cd",
            script_template_version="petta-lib-pattern-miner-v1",
            config_schema_version="1.0.0",
            execution_mode="manual",
            llm_metadata=None,
            config=cfg.to_dict(),
            petta_invocation=to_petta_invocation(cfg),
            exit_code=0,
            duration_ms=10.0,
            active_fact_count=60,
            raw_output_lines=raw_lines,
            patterns=recs,
            errors=[],
        )
        pkg = attach_verified_evidence(manifest, prof, max_witnesses_per_pattern=3)
        p0 = pkg.manifest.patterns[0]
        self.assertEqual(p0.support, 10)
        self.assertEqual(p0.witness_count_total, 10)
        self.assertTrue(p0.witnesses_truncated)
        self.assertEqual(len(p0.evidence_ids), 3)

        expl = generate_grounded_explanation(pkg, profile=prof, llm_client=None)
        self.assertTrue(expl.verification.passed)

        # Reject fabricated numeric claim & causal language
        bad_ver = verify_explanation_claims(
            [
                {
                    "text": f"Pattern {p0.pattern_id} causes people to drink soda with support 99.",
                    "pattern_id": p0.pattern_id,
                    "evidence_ids": [p0.evidence_ids[0]],
                    "quoted_support": 99,
                }
            ],
            pkg,
            profile=prof,
        )
        self.assertFalse(bad_ver.passed)
        self.assertGreaterEqual(len(bad_ver.violations), 2)


class TestSection7OfflineGates(unittest.TestCase):
    def test_evaluation_gates_offline(self) -> None:
        report = run_full_evaluation(hyperon_miner_root=DEFAULT_HYPERON_MINER_ROOT, run_live_petta=False)
        self.assertTrue(report["summary"]["all_gates_passed"], msg=json.dumps(report, indent=2))


if __name__ == "__main__":
    unittest.main()
