"""Pure entity-key normalization helpers shared by storage and ingestion.

Lives in ``backend.storage`` so ``backend.storage`` never imports from
``backend.ingestion`` (enforced by ``backend/.importlinter``).
"""

import re
import unicodedata

GENERIC_SUFFIXES = {
    # Academic / analytical suffixes
    "model",
    "formula",
    "equation",
    "theory",
    "method",
    "algorithm",
    "framework",
    "approach",
    # Corporate / legal suffixes
    "inc",
    "incorporated",
    "corp",
    "corporation",
    "ltd",
    "limited",
    "llc",
    "plc",
    "co",
    "company",
    "group",
    "holdings",
    # Institutional / organizational structure suffixes
    "system",
    "board",
}


def normalize_name(name: str) -> str:
    """Casefold, NFKC, replace `_`, `-`, `.`, `'` with space, collapse whitespace, strip."""
    norm = unicodedata.normalize("NFKC", name).casefold()
    norm = re.sub(r"[_\-\.']", " ", norm)
    norm = re.sub(r"\s+", " ", norm).strip()
    return norm


def strip_generic_suffix(norm: str) -> str:
    """Strips leading articles ('the', 'a', 'an') and trailing generic/corporate/institutional suffixes."""
    words = norm.split()
    if len(words) > 1 and words[0] in {"the", "a", "an"}:
        words = words[1:]

    while len(words) > 1 and words[-1] in GENERIC_SUFFIXES:
        words = words[:-1]

    return " ".join(words)


def acronym_of(norm: str) -> str | None:
    """Returns initials for phrases with >= 2 words after suffix stripping."""
    stripped = strip_generic_suffix(norm)
    words = stripped.split()
    if len(words) >= 2:
        return "".join(w[0] for w in words if w)
    return None


def entity_key(tenant_id: str, label: str, name: str) -> str:
    """Formatted as ``{tenant_id}::{label}::{strip_generic_suffix(normalize_name(name))}``."""
    norm = strip_generic_suffix(normalize_name(name))
    return f"{tenant_id}::{label}::{norm}"
