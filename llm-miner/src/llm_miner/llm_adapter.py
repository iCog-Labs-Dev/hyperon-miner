"""Model-agnostic pretrained LLM adapter (OpenRouter default + offline fallback) for T3 & T7."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
import time
from typing import Any, Callable, Dict, List, Optional, Protocol
import urllib.error
import urllib.request

from .capability import (
    APPROVED_CORPORA,
    CONFIG_SCHEMA_VERSION,
    DEFAULT_HYPERON_MINER_ROOT,
    INITIAL_PATTERN_PRESETS,
    MODE_CAPABILITIES,
)
from .config import ConfigValidationError, MinerConfigDraft, detect_ambiguous_request, validate_config_payload

DEFAULT_OPENROUTER_MODEL = "google/gemini-2.5-flash-lite"
DEFAULT_OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
CONFIG_PROMPT_VERSION = "nl-to-config-v2"
EXPLAIN_PROMPT_VERSION = "evidence-explain-v1"
PROFILE_PROMPT_VERSION = "profile-suggest-v1"


@dataclass(frozen=True)
class LLMCallMetadata:
    """Provenance record for every LLM invocation (or offline fallback)."""

    provider: str
    model: str
    prompt_version: str
    schema_version: str
    latency_ms: float
    used_fallback: bool = False
    raw_response_valid: bool = True
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class LLMClient(Protocol):
    """Abstract client protocol keeping model provider interchangeable."""

    provider_name: str
    model_name: str

    def complete_json(self, system_prompt: str, user_prompt: str) -> str:
        """Return a JSON string response for the given prompts."""


def _resolve_env_value(key: str, search_dirs: Optional[List[Path]] = None) -> str:
    """Resolve an env var from os.environ or fallback .env files without printing/leaking it."""
    val = os.environ.get(key, "").strip()
    if val:
        return val
    dirs = search_dirs or [
        Path.cwd(),
        Path(__file__).resolve().parents[2],
        DEFAULT_HYPERON_MINER_ROOT,
    ]
    for directory in dirs:
        env_file = directory / ".env"
        if not env_file.is_file():
            continue
        for raw_line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[len("export ") :].strip()
            if "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == key:
                cleaned = v.strip().strip('"').strip("'")
                if cleaned:
                    return cleaned
    return ""


class OpenRouterClient:
    """OpenRouter Chat Completions client using Python stdlib urllib."""

    def __init__(
        self,
        model: str = DEFAULT_OPENROUTER_MODEL,
        api_key: Optional[str] = None,
        base_url: str = DEFAULT_OPENROUTER_BASE_URL,
        timeout_seconds: int = 30,
        max_tokens: int = 2048,
        env_search_dirs: Optional[List[Path]] = None,
    ):
        self.provider_name = "openrouter"
        self.model_name = model
        self._api_key = api_key if api_key is not None else _resolve_env_value("OPENROUTER_API_KEY", env_search_dirs)
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._max_tokens = max_tokens

    def complete_json(self, system_prompt: str, user_prompt: str) -> str:
        if not self._api_key:
            raise RuntimeError("OPENROUTER_API_KEY is not set.")
        url = f"{self._base_url}/chat/completions"
        base_body: Dict[str, Any] = {
            "model": self.model_name,
            "temperature": 0.0,
            "max_tokens": self._max_tokens,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        # Try with json_object response_format first; retry once without if the model rejects it with HTTP 400.
        for use_json_format in (True, False):
            body = dict(base_body)
            if use_json_format:
                body["response_format"] = {"type": "json_object"}
            req = urllib.request.Request(
                url,
                data=json.dumps(body).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self._api_key}",
                    "X-Title": "llm-miner",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                break
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")[:300]
                if use_json_format and exc.code == 400 and "response_format" in detail.lower():
                    continue
                raise RuntimeError(f"OpenRouter HTTP {exc.code} (model={self.model_name}): {detail}") from exc
            except urllib.error.URLError as exc:
                raise RuntimeError(f"OpenRouter connection error: {exc.reason}") from exc

        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("OpenRouter returned no choices.")
        return str(choices[0].get("message", {}).get("content", ""))


class CallableMockClient:
    """Deterministic or test-injected LLM client."""

    def __init__(self, fn: Callable[[str, str], str], model: str = "mock-llm", provider: str = "mock"):
        self.provider_name = provider
        self.model_name = model
        self._fn = fn

    def complete_json(self, system_prompt: str, user_prompt: str) -> str:
        return self._fn(system_prompt, user_prompt)


def build_nl_to_config_prompts(
    user_query: str,
    corpus_id: Optional[str] = None,
    profile_summary: Optional[Dict[str, Any]] = None,
) -> tuple[str, str]:
    """Build versioned system and user prompts containing only safe metadata."""
    allowed_modes = {
        k: {
            "supported": v.supported_in_first_release,
            "requires_conjunctions": v.requires_conjunctions,
            "supports_normalization": v.supports_normalization,
            "supports_db_ratio": v.supports_db_ratio,
            "notes": v.notes,
        }
        for k, v in MODE_CAPABILITIES.items()
    }
    presets = {k: v.description for k, v in INITIAL_PATTERN_PRESETS.items()}
    corpora = {k: v.description for k, v in APPROVED_CORPORA.items()}
    if corpus_id and corpus_id not in corpora:
        corpora[corpus_id] = "Registered user-approved corpus snapshot."

    system_prompt = (
        "You translate natural-language pattern mining requests into a strictly typed JSON configuration "
        "for PeTTa hyperon-miner. Never output MeTTa code, shell commands, or arbitrary file paths.\n"
        "Return ONLY a JSON object matching one of:\n"
        '1) {"status":"ready","corpus_id":...,"initial_pattern_id":...,"min_support":int,'
        '"depth":0|1,"surprisingness_mode":"none"|"isurp"|"isurp-old",'
        '"normalization":bool|"none","db_ratio":float|"none","conjunction_expansion":bool,"assumptions":[...]}\n'
        '2) {"status":"needs_clarification","corpus_id":...|null,"clarification_question":"...","assumptions":[]}\n'
        '3) {"status":"rejected","corpus_id":...|null,"rejection_reasons":["..."]}\n\n'
        "Rules:\n"
        "- Clause count to depth mapping (CRITICAL):\n"
        "  * 1-clause / single-clause -> conjunction_expansion=false, depth=0, surprisingness_mode='none'\n"
        "  * 2-clause / two-clause / pair -> conjunction_expansion=true, depth=0 (SUPPORTED)\n"
        "  * 3-clause / three-clause / triple -> conjunction_expansion=true, depth=1 (SUPPORTED)\n"
        "  * 4+ clauses or explicit depth>=2 or depth<0 -> status='rejected'\n"
        "- Mode rules:\n"
        "  * 'none': normalization='none', db_ratio='none'\n"
        "  * 'isurp': conjunction_expansion=true, normalization=true|false (default true if 'normalized'), db_ratio in [0.01,1.0] (default 0.2)\n"
        "  * 'isurp-old': conjunction_expansion=true, normalization=true|false, db_ratio='none'\n"
        "  * 'jsd', 'IIsurp-old', 'IIsurp-new', negative/zero min_support -> status='rejected'\n"
        "- Ambiguity rules: if user says 'interesting'/'surprising' without mode/normalization, or 'common'/'small' without a support integer, or 'deep' without depth 0/1 or clause count 2/3, return status='needs_clarification'.\n"
        "- Example for 'Score three-clause patterns with normalized isurp and support at least 5.':\n"
        '  {"status":"ready","corpus_id":"inheritance-fixture","initial_pattern_id":"generic-seed","min_support":5,"depth":1,"surprisingness_mode":"isurp","normalization":true,"db_ratio":0.2,"conjunction_expansion":true,"assumptions":["Defaulted db_ratio=0.2 for isurp."]}\n'
        f"Approved corpora: {json.dumps(corpora)}\n"
        f"Initial pattern presets: {json.dumps(presets)}\n"
        f"Mode capabilities: {json.dumps(allowed_modes)}"
    )
    user_payload: Dict[str, Any] = {
        "user_query": user_query,
        "selected_corpus_id": corpus_id,
    }
    if profile_summary:
        user_payload["corpus_profile_summary"] = profile_summary
    return system_prompt, json.dumps(user_payload, indent=2)


def extract_json_object(raw_text: str) -> Dict[str, Any]:
    """Parse a JSON object from raw LLM output, stripping optional code fences."""
    cleaned = raw_text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, flags=re.DOTALL)
    if fence:
        cleaned = fence.group(1).strip()
    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict):
        raise ValueError("LLM response JSON must be an object.")
    return parsed


def deterministic_nl_to_draft(
    user_query: str,
    corpus_id: Optional[str] = None,
    extra_corpora: Optional[Dict[str, object]] = None,
) -> Dict[str, Any]:
    """Deterministic offline NL-to-config parser used when LLM is unavailable or for rule-based fallback."""
    q = user_query.lower().strip()

    # Reject unsafe/arbitrary execution or unsupported modes/depths explicitly.
    if any(tok in q for tok in ("shell command", "bash", "rm -rf", "arbitrary metta", "import!", "eval(")):
        return {
            "status": "rejected",
            "corpus_id": corpus_id,
            "rejection_reasons": ["Arbitrary MeTTa expressions, imports, or shell execution are forbidden."],
        }
    if "jsd" in q or "jensen-shannon" in q:
        return {
            "status": "rejected",
            "corpus_id": corpus_id,
            "rejection_reasons": ["surprisingness_mode 'jsd' is disabled in the default first release."],
        }
    if "iisurp" in q:
        return {
            "status": "rejected",
            "corpus_id": corpus_id,
            "rejection_reasons": ["Legacy IIsurp modes are not supported in the first release."],
        }

    depth_match = re.search(r"\bdepth\s*(?:=|is|:)?\s*(-?\d+)\b", q)
    if depth_match:
        req_depth = int(depth_match.group(1))
        if req_depth not in (0, 1):
            return {
                "status": "rejected",
                "corpus_id": corpus_id,
                "rejection_reasons": [f"Requested depth={req_depth} is outside tested first-release bounds {{0, 1}}."],
            }

    clause_match = re.search(r"\b(\d+)[-\s]*(?:clause|conjunct)s?\b", q)
    if clause_match:
        n_clauses = int(clause_match.group(1))
        if n_clauses not in (1, 2, 3):
            return {
                "status": "rejected",
                "corpus_id": corpus_id,
                "rejection_reasons": [f"Requested {n_clauses}-clause patterns are outside first-release bounds (1, 2, or 3 clauses)."],
            }

    # Resolve corpus_id from query if not provided explicitly.
    resolved_corpus = corpus_id
    if resolved_corpus is None:
        all_corpora = set(APPROVED_CORPORA.keys()) | (set(extra_corpora.keys()) if extra_corpora else set())
        for cid in sorted(all_corpora, key=lambda s: (-len(s), s)):
            if cid in q or cid.replace("-", " ") in q:
                resolved_corpus = cid
                break
        if resolved_corpus is None:
            if "inheritance" in q or "sodadrinker" in q or "ugly_man" in q:
                resolved_corpus = "inheritance-fixture"
            elif "very small" in q or "very-small" in q:
                resolved_corpus = "very-small-ugly"
            elif "small ugly" in q or "small-ugly" in q:
                resolved_corpus = "small-ugly"
            elif "nested" in q or "sample-data" in q:
                resolved_corpus = "sample-nested"
            elif "couple" in q or "n-ary" in q:
                resolved_corpus = "n-ary-couples"

    clarification = detect_ambiguous_request(user_query, explicit_corpus_id=resolved_corpus)
    if clarification is not None:
        return {
            "status": "needs_clarification",
            "corpus_id": resolved_corpus,
            "clarification_question": clarification,
            "assumptions": [],
        }

    # Determine min_support
    min_support = _extract_min_support(q)
    if min_support is None:
        return {
            "status": "needs_clarification",
            "corpus_id": resolved_corpus,
            "clarification_question": "What positive integer minimum support threshold should be used?",
            "assumptions": [],
        }
    if min_support <= 0:
        return {
            "status": "rejected",
            "corpus_id": resolved_corpus,
            "rejection_reasons": [f"min_support must be a positive integer (got {min_support})."],
        }

    # Determine conjunction_expansion & depth
    conjunction_expansion = True
    depth = 0
    assumptions: List[str] = []

    if any(p in q for p in ("single-clause", "single clause", "1-clause", "1 clause", "no conjunction", "without conjunction")):
        conjunction_expansion = False
        depth = 0
    elif depth_match:
        depth = int(depth_match.group(1))
    elif clause_match:
        n_clauses = int(clause_match.group(1))
        if n_clauses == 1:
            conjunction_expansion = False
            depth = 0
        else:
            depth = n_clauses - 2
    elif any(p in q for p in ("three-clause", "three clause", "triple", "3-conjunct")):
        depth = 1
    elif any(p in q for p in ("two-clause", "two clause", "pair", "2-conjunct")):
        depth = 0
    else:
        depth = 0
        assumptions.append("Defaulted to depth=0 (two-clause conjunctions).")

    # Determine surprisingness_mode, normalization, db_ratio
    mode = "none"
    normalization: Any = "none"
    db_ratio: Any = "none"

    if "isurp-old" in q or "isurp_old" in q or "legacy isurp" in q:
        mode = "isurp-old"
        normalization = "normalized" in q or "normalize=true" in q or "normalization true" in q
        db_ratio = "none"
    elif "isurp" in q or "surprising" in q:
        mode = "isurp"
        if "raw" in q or "unnormalized" in q or "normalization=false" in q or "normalization false" in q:
            normalization = False
        else:
            normalization = True
            if "normalized" not in q and "normalization=true" not in q:
                assumptions.append("Defaulted normalization=True for isurp.")
        ratio_match = re.search(r"\b(?:db[_ ]?ratio|ratio|sampling[_ ]?ratio)\s*(?:=|is|:)?\s*(0?\.\d+|1(?:\.0+)?)\b", q)
        if ratio_match:
            db_ratio = float(ratio_match.group(1))
        else:
            db_ratio = 0.2
            assumptions.append("Defaulted db_ratio=0.2 for isurp.")

    # Check conflict between scoring and conjunction_expansion=False
    if mode != "none" and not conjunction_expansion:
        return {
            "status": "rejected",
            "corpus_id": resolved_corpus,
            "rejection_reasons": [f"Scoring mode '{mode}' requires conjunction_expansion=True."],
        }

    # Initial pattern preset
    initial_pattern_id = "generic-seed"
    if "inheritance human" in q or "inheritance $x human" in q or "only human" in q:
        initial_pattern_id = "inheritance-human"
    elif "sodadrinker" in q and ("seed" in q or "preset" in q or "starting from" in q):
        initial_pattern_id = "inheritance-soda-drinker"
    elif "inheritance" in q and ("seed" in q or "preset" in q):
        initial_pattern_id = "inheritance-any"
    elif "likes tea" in q:
        initial_pattern_id = "likes-tea"
    elif "likes" in q:
        initial_pattern_id = "likes-any"

    return {
        "status": "ready",
        "corpus_id": resolved_corpus,
        "initial_pattern_id": initial_pattern_id,
        "min_support": min_support,
        "depth": depth,
        "surprisingness_mode": mode,
        "normalization": normalization,
        "db_ratio": db_ratio,
        "conjunction_expansion": conjunction_expansion,
        "assumptions": assumptions,
    }


def _extract_min_support(q: str) -> Optional[int]:
    word_nums = {
        "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
        "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
        "fifteen": 15, "twenty": 20,
    }
    patterns = [
        r"(?:min(?:imum)?\s*support|minsup|support|at least|>=)\s*(?:of|is|=|:)?\s*(-?\d+)",
        r"(-?\d+)\s*(?:matches|occurrences|assignments|support)\b",
    ]
    for pat in patterns:
        m = re.search(pat, q)
        if m:
            return int(m.group(1))
    for word, val in word_nums.items():
        if re.search(rf"(?:at least|minimum support|support of|>=)\s+{word}\b|\b{word}\s+(?:matches|occurrences)\b", q):
            return val
    return None


def translate_nl_to_config(
    user_query: str,
    corpus_id: Optional[str] = None,
    llm_client: Optional[LLMClient] = None,
    profile_summary: Optional[Dict[str, Any]] = None,
    extra_corpora: Optional[Dict[str, object]] = None,
    allow_fallback: bool = True,
) -> tuple[MinerConfigDraft, LLMCallMetadata]:
    """Convert natural language to a validated T2 MinerConfigDraft using LLM or offline fallback."""
    t0 = time.perf_counter()
    if llm_client is None:
        raw_draft = deterministic_nl_to_draft(user_query, corpus_id=corpus_id, extra_corpora=extra_corpora)
        draft = validate_config_payload(raw_draft, extra_corpora=extra_corpora)
        meta = LLMCallMetadata(
            provider="deterministic",
            model="rule-based-v1",
            prompt_version=CONFIG_PROMPT_VERSION,
            schema_version=CONFIG_SCHEMA_VERSION,
            latency_ms=round((time.perf_counter() - t0) * 1000, 2),
            used_fallback=False,
            raw_response_valid=True,
        )
        return draft, meta

    sys_prompt, usr_prompt = build_nl_to_config_prompts(
        user_query=user_query, corpus_id=corpus_id, profile_summary=profile_summary
    )
    try:
        raw_text = llm_client.complete_json(sys_prompt, usr_prompt)
        payload = extract_json_object(raw_text)
        # Enforce explicit corpus_id if caller supplied one and LLM omitted it.
        if corpus_id and payload.get("status", "ready") == "ready" and not payload.get("corpus_id"):
            payload["corpus_id"] = corpus_id
        draft = validate_config_payload(payload, extra_corpora=extra_corpora)
        meta = LLMCallMetadata(
            provider=llm_client.provider_name,
            model=llm_client.model_name,
            prompt_version=CONFIG_PROMPT_VERSION,
            schema_version=CONFIG_SCHEMA_VERSION,
            latency_ms=round((time.perf_counter() - t0) * 1000, 2),
            used_fallback=False,
            raw_response_valid=True,
        )
        return draft, meta
    except (ConfigValidationError, ValueError, json.JSONDecodeError, RuntimeError) as exc:
        if not allow_fallback:
            raise
        raw_draft = deterministic_nl_to_draft(user_query, corpus_id=corpus_id, extra_corpora=extra_corpora)
        draft = validate_config_payload(raw_draft, extra_corpora=extra_corpora)
        meta = LLMCallMetadata(
            provider=llm_client.provider_name,
            model=llm_client.model_name,
            prompt_version=CONFIG_PROMPT_VERSION,
            schema_version=CONFIG_SCHEMA_VERSION,
            latency_ms=round((time.perf_counter() - t0) * 1000, 2),
            used_fallback=True,
            raw_response_valid=False,
            error=str(exc),
        )
        return draft, meta
