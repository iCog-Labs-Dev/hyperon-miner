"""PeTTa capability table, approved corpora registry, and initial-pattern presets."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, FrozenSet, Optional, Tuple

def _detect_hyperon_miner_root() -> Path:
    parent = Path(__file__).resolve().parents[3]
    if (parent / "lib_pattern_miner.metta").is_file():
        return parent
    return (parent / "hyperon-miner").resolve()


DEFAULT_HYPERON_MINER_ROOT = _detect_hyperon_miner_root()

PINNED_PETTA_REVISION = "fea83178af3722666d2948d074591d10a3134f56"
SCRIPT_TEMPLATE_VERSION = "petta-lib-pattern-miner-v1"
CONFIG_SCHEMA_VERSION = "1.0.0"


@dataclass(frozen=True)
class ApprovedCorpus:
    """An approved read-only .metta corpus snapshot."""

    corpus_id: str
    relative_path: str
    description: str
    proven_tested: bool = False


@dataclass(frozen=True)
class InitialPatternPreset:
    """Reviewed initial-pattern preset mapped to a safe PeTTa term."""

    preset_id: str
    petta_term: str
    description: str


@dataclass(frozen=True)
class ModeCapability:
    """Tested capabilities and parameter constraints for a surprisingness mode."""

    mode: str
    supported_in_first_release: bool
    requires_conjunctions: bool
    supports_normalization: bool
    supports_db_ratio: bool
    default_normalization: object  # bool or "none"
    default_db_ratio: object  # float or "none"
    output_predicate: str
    notes: str


APPROVED_CORPORA: Dict[str, ApprovedCorpus] = {
    "inheritance-fixture": ApprovedCorpus(
        corpus_id="inheritance-fixture",
        relative_path="experiments/data/ugly_man_sodaDrinker.metta",
        description="Golden PeTTa integration fixture (60 Inheritance facts: human, man, woman, ugly, sodaDrinker).",
        proven_tested=True,
    ),
    "small-ugly": ApprovedCorpus(
        corpus_id="small-ugly",
        relative_path="experiments/data/small-ugly.metta",
        description="Small inheritance fixture (24 Inheritance facts).",
        proven_tested=True,
    ),
    "very-small-ugly": ApprovedCorpus(
        corpus_id="very-small-ugly",
        relative_path="experiments/data/very-small-ugly.metta",
        description="Tiny inheritance fixture (11 facts, includes cason/Cason case inconsistency).",
        proven_tested=True,
    ),
    "sample-nested": ApprovedCorpus(
        corpus_id="sample-nested",
        relative_path="experiments/data/sample-data.metta",
        description="Nested expression fixture (includes And/Or nested terms and double-wrapped list).",
        proven_tested=False,
    ),
    "n-ary-couples": ApprovedCorpus(
        corpus_id="n-ary-couples",
        relative_path="experiments/data/dataset_for_n_arry_format.metta",
        description="N-ary Inheritance dataset with couple/interest/venue facts.",
        proven_tested=False,
    ),
    "norm-isurp-valid": ApprovedCorpus(
        corpus_id="norm-isurp-valid",
        relative_path="experiments/data/norm-isupr-valid/ugly_soda-drinker.metta",
        description="Normalized isurp validation dataset.",
        proven_tested=False,
    ),
}

INITIAL_PATTERN_PRESETS: Dict[str, InitialPatternPreset] = {
    "generic-seed": InitialPatternPreset(
        preset_id="generic-seed",
        petta_term="$x",
        description="Unconstrained variable seed ($x) matching all predicates and arities in the corpus.",
    ),
    "inheritance-any": InitialPatternPreset(
        preset_id="inheritance-any",
        petta_term="(Inheritance $x $y)",
        description="Binary Inheritance relation seed (Inheritance $x $y).",
    ),
    "inheritance-human": InitialPatternPreset(
        preset_id="inheritance-human",
        petta_term="(Inheritance $x human)",
        description="Binary Inheritance constrained to target 'human'.",
    ),
    "inheritance-soda-drinker": InitialPatternPreset(
        preset_id="inheritance-soda-drinker",
        petta_term="(Inheritance $x sodaDrinker)",
        description="Binary Inheritance constrained to target 'sodaDrinker'.",
    ),
    "likes-any": InitialPatternPreset(
        preset_id="likes-any",
        petta_term="(Likes $who $what)",
        description="Binary Likes relation seed (Likes $who $what).",
    ),
    "likes-tea": InitialPatternPreset(
        preset_id="likes-tea",
        petta_term="(Likes $who tea)",
        description="Binary Likes relation constrained to 'tea'.",
    ),
}

MODE_CAPABILITIES: Dict[str, ModeCapability] = {
    "none": ModeCapability(
        mode="none",
        supported_in_first_release=True,
        requires_conjunctions=False,
        supports_normalization=False,
        supports_db_ratio=False,
        default_normalization="none",
        default_db_ratio="none",
        output_predicate="supportOf",
        notes="Frequent pattern mining without surprisingness scoring. Emits (supportOf pattern count).",
    ),
    "isurp": ModeCapability(
        mode="isurp",
        supported_in_first_release=True,
        requires_conjunctions=True,
        supports_normalization=True,
        supports_db_ratio=True,
        default_normalization=True,
        default_db_ratio=0.2,
        output_predicate="surprisingnessOf",
        notes="Information-theoretic surprisingness (no SciPy required). Supports normalization True/False and db_ratio.",
    ),
    "isurp-old": ModeCapability(
        mode="isurp-old",
        supported_in_first_release=True,
        requires_conjunctions=True,
        supports_normalization=True,
        supports_db_ratio=False,
        default_normalization=False,
        default_db_ratio="none",
        output_predicate="surprisingnessOf",
        notes="Legacy information-theoretic surprisingness (no SciPy required). Ignores db_ratio.",
    ),
    "jsd": ModeCapability(
        mode="jsd",
        supported_in_first_release=False,
        requires_conjunctions=True,
        supports_normalization=False,
        supports_db_ratio=False,
        default_normalization="none",
        default_db_ratio="none",
        output_predicate="surprisingnessOf",
        notes="Disabled in default first release: fails in system Python due to NumPy/SciPy binary mismatch.",
    ),
    "IIsurp-old": ModeCapability(
        mode="IIsurp-old",
        supported_in_first_release=False,
        requires_conjunctions=True,
        supports_normalization=True,
        supports_db_ratio=False,
        default_normalization=False,
        default_db_ratio="none",
        output_predicate="surprisingnessOf",
        notes="Experimental legacy mode not exposed by lib_pattern_miner.metta.",
    ),
    "IIsurp-new": ModeCapability(
        mode="IIsurp-new",
        supported_in_first_release=False,
        requires_conjunctions=True,
        supports_normalization=True,
        supports_db_ratio=True,
        default_normalization=False,
        default_db_ratio=0.2,
        output_predicate="surprisingnessOf",
        notes="Experimental legacy mode not exposed by lib_pattern_miner.metta.",
    ),
}

ALLOWED_DEPTHS: FrozenSet[int] = frozenset({0, 1})
MIN_SUPPORT_BOUNDS: Tuple[int, int] = (1, 100_000)
DB_RATIO_BOUNDS: Tuple[float, float] = (0.01, 1.0)
TIMEOUT_BOUNDS: Tuple[int, int] = (5, 300)
ALLOWED_STACK_LIMITS: FrozenSet[str] = frozenset({"2g", "4g", "8g"})
MAX_WITNESSES_BOUNDS: Tuple[int, int] = (1, 50)
DEFAULT_TIMEOUT_SECONDS = 60
DEFAULT_STACK_LIMIT = "8g"
DEFAULT_MAX_WITNESSES = 10


def resolve_corpus_path(
    corpus_id: str,
    hyperon_miner_root: Optional[Path] = None,
    extra_corpora: Optional[Dict[str, Path]] = None,
) -> Path:
    """Look up an approved corpus path by ID; never accept raw paths."""
    if extra_corpora and corpus_id in extra_corpora:
        path = extra_corpora[corpus_id].resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Registered snapshot for '{corpus_id}' missing at {path}")
        return path

    if corpus_id not in APPROVED_CORPORA:
        allowed = sorted(list(APPROVED_CORPORA.keys()) + (list(extra_corpora.keys()) if extra_corpora else []))
        raise ValueError(f"Unapproved corpus_id '{corpus_id}'. Approved IDs: {allowed}")

    root = (hyperon_miner_root or DEFAULT_HYPERON_MINER_ROOT).resolve()
    path = (root / APPROVED_CORPORA[corpus_id].relative_path).resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Approved corpus '{corpus_id}' not found at {path}")
    return path
