"""Live PeTTa integration tests (T1, T5, T6, Section 7.4 miner independence)."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from llm_miner.capability import DEFAULT_HYPERON_MINER_ROOT, resolve_corpus_path
from llm_miner.cli import main as cli_main
from llm_miner.config import validate_config_payload
from llm_miner.eval.benchmarks import evaluate_miner_independence
from llm_miner.evidence import attach_verified_evidence
from llm_miner.explainer import generate_grounded_explanation
from llm_miner.profiler import profile_corpus
from llm_miner.runner import run_petta_job


class TestLivePettaIntegration(unittest.TestCase):
    def test_frequent_only_golden_run_and_witnesses(self) -> None:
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
            }
        )
        cpath = resolve_corpus_path("inheritance-fixture", DEFAULT_HYPERON_MINER_ROOT)
        prof = profile_corpus(cpath, "inheritance-fixture")
        manifest = run_petta_job(cfg, hyperon_miner_root=DEFAULT_HYPERON_MINER_ROOT)
        self.assertEqual(manifest.status, "complete", msg=manifest.errors)
        self.assertEqual(manifest.active_fact_count, 60)
        self.assertEqual(len(manifest.raw_output_lines), 12)
        self.assertEqual(len(manifest.patterns), 11)

        pkg = attach_verified_evidence(manifest, prof, max_witnesses_per_pattern=5)
        for pat in pkg.manifest.patterns:
            self.assertEqual(pat.support, pat.witness_count_total)
        expl = generate_grounded_explanation(pkg, profile=prof, llm_client=None)
        self.assertTrue(expl.verification.passed)

    def test_scored_isurp_with_petta_reference_support_counter(self) -> None:
        cfg = validate_config_payload(
            {
                "status": "ready",
                "corpus_id": "inheritance-fixture",
                "initial_pattern_id": "generic-seed",
                "min_support": 5,
                "depth": 1,
                "surprisingness_mode": "isurp",
                "normalization": True,
                "db_ratio": 0.2,
                "conjunction_expansion": True,
            }
        )
        cpath = resolve_corpus_path("inheritance-fixture", DEFAULT_HYPERON_MINER_ROOT)
        prof = profile_corpus(cpath, "inheritance-fixture")
        manifest = run_petta_job(
            cfg,
            hyperon_miner_root=DEFAULT_HYPERON_MINER_ROOT,
            verify_scored_support_with_petta=True,
        )
        self.assertEqual(manifest.status, "complete", msg=manifest.errors)
        self.assertEqual(len(manifest.patterns), 22)
        for pat in manifest.patterns:
            self.assertEqual(pat.support_source, "petta_reference_counter")
            self.assertIsNotNone(pat.support)
            self.assertGreaterEqual(pat.support, 5)
            self.assertIsNotNone(pat.score_value)

        # Verify exact golden score from Section 5.2
        target_scores = [p for p in manifest.patterns if abs((p.score_value or 0) - 0.6666666666666665) < 1e-12]
        self.assertTrue(target_scores, "Expected golden score 0.6666666666666665 in isurp depth=1 output")

        pkg = attach_verified_evidence(manifest, prof, max_witnesses_per_pattern=3)
        for pat in pkg.manifest.patterns:
            self.assertEqual(pat.support, pat.witness_count_total)
        expl = generate_grounded_explanation(pkg, profile=prof, llm_client=None)
        self.assertTrue(expl.verification.passed)

    def test_miner_independence_gate(self) -> None:
        res = evaluate_miner_independence(DEFAULT_HYPERON_MINER_ROOT)
        self.assertTrue(res["gate_passed"], msg=json.dumps(res, indent=2))

    def test_cli_profile_and_plan(self) -> None:
        rc = cli_main(["profile", "--corpus", "inheritance-fixture"])
        self.assertEqual(rc, 0)
        rc2 = cli_main(
            [
                "plan",
                "--corpus",
                "inheritance-fixture",
                "--query",
                "Find common two-clause inheritance patterns with at least ten matches.",
            ]
        )
        self.assertEqual(rc2, 0)


if __name__ == "__main__":
    unittest.main()
