# `llm-miner`: Grounded Pretrained LLM Wrapper for PeTTa Hyperon Pattern Miner

`llm-miner` is a Python CLI and library inside `hyperon-miner/llm-miner` wrapping [hyperon-miner](..) at its pinned PeTTa revision (`fea83178af3722666d2948d074591d10a3134f56`).

## Design Guarantees
- **PeTTa computes everything:** pattern generation, support counting, and surprisingness scoring run exclusively inside PeTTa (`lib_pattern_miner.metta`).
- **Untrusted LLM & corpus boundary:** the LLM never emits MeTTa code, import paths, or shell commands; it outputs only a typed JSON config draft or clarification request, which is deterministically validated before rendering a fixed script template.
- **No-LLM parity:** identical validated configurations execute identically with `--llm none` (manual JSON config or deterministic parser) and `--llm openrouter` (default model `openai/gpt-4o-mini`).
- **Evidence-grounded explanations:** PeTTa's `surprisingnessOf` results contain a pattern's surprisingness score, but not its support count. For each scored pattern, the runner therefore asks PeTTa to evaluate `(counter &db pattern)` against the same unchanged corpus snapshot used for mining. The resulting support count is recorded separately from the score. Explanations can cite verified pattern IDs, evidence IDs, source fact IDs, and numeric values; if claim verification fails, the CLI uses a deterministic explanation template.

## Quick Start

```bash
PYTHONPATH=llm-miner/src python3 -m llm_miner.cli profile --corpus inheritance-fixture
PYTHONPATH=llm-miner/src python3 -m llm_miner.cli plan --corpus inheritance-fixture --query "Find two-clause patterns with at least 10 matches"
PYTHONPATH=llm-miner/src python3 -m llm_miner.cli run --corpus inheritance-fixture --query "Find two-clause patterns with at least 10 matches" --explain
```

To use OpenRouter (default model `openai/gpt-4o-mini`), set `OPENROUTER_API_KEY` in your shell and pass `--llm openrouter`.

## Run Tests & Evaluation Gates

```bash
PYTHONPATH=llm-miner/src python3 -m unittest discover -s llm-miner/tests -v
PYTHONPATH=llm-miner/src python3 -m llm_miner.cli evaluate --run-live-petta
```
