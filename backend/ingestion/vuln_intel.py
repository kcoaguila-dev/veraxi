"""Vuln Intel: NVD / CISA KEV parsing, version matching and Neo4j writes.

Three separable halves, mirroring ``code_graph.py``:

* Pure parsers — :func:`parse_nvd_payload` (NVD API 2.0 JSON),
  :func:`parse_kev_payload` (CISA KEV JSON) and :func:`parse_kev_csv`
  (KEV CSV export). They operate on already-parsed payloads / text, so
  tests need no network.
* Conservative version matching — :func:`parse_version` /
  :func:`version_in_range`. Only plain numeric dotted versions are
  comparable. FAIL CLOSED: an unparseable installed version, an
  unparseable range bound, or a range with no usable bound yields
  ``"unknown"``, never ``"matched"``.
* Persistence — :func:`write_vuln_records` writes CVE / CWE / Package
  nodes through the storage client with parameterized Cypher only,
  following ``graph_write.py`` / ``code_graph.py`` patterns.

Tenant convention: vulnerability intelligence is shared public data,
but — like the code graph — it is written under the *requesting
tenant* (``tenant_id`` is stamped on every node and edge, and node
keys are tenant-prefixed). That keeps reads tenant-scoped and
consistent with Phase 3, at the cost of duplicating the public corpus
per tenant that ingests it. No cross-tenant reads happen here.

Fetch layer: :func:`fetch_nvd_records` / :func:`fetch_kev_records`
are thin ``httpx`` wrappers over the public NVD API 2.0 and the CISA
KEV JSON feed. The optional NVD API key is read only from the
``NVD_API_KEY`` environment variable (or an explicit argument); it is
never hardcoded. Tests inject a mock-transport ``httpx.Client`` — no
network in tests.

Graph model:

* ``CVE`` nodes: ``id``, ``description``, ``severity``, ``cvss_score``,
  ``published``, ``last_modified``, ``kev`` (bool), ``kev_date``.
* ``CWE`` nodes: ``id`` (e.g. ``CWE-79``).
* ``Package`` nodes: ``name`` (normalized), ``vendor``, ``ecosystem``
  (``"cpe"`` for NVD-derived packages, the OSV ecosystem name such as
  ``"PyPI"`` / ``"npm"`` / ``"Maven"`` for OSV-derived packages).
  Package nodes are keyed by ``(ecosystem, normalized_name)`` so the
  same name in different ecosystems never collides.
* Edges: ``CVE -[:HAS_WEAKNESS]-> CWE`` and
  ``CVE -[:AFFECTS]-> Package`` with the CPE version-range properties
  (``criteria``, ``version_start_including``,
  ``version_start_excluding``, ``version_end_including``,
  ``version_end_excluding``, ``criteria_version``, ``vulnerable``)
  stored on the AFFECTS edge so the join can re-evaluate ranges.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

import httpx
from backend.storage.errors import SERVICE_BOUNDARY_ERRORS

logger = logging.getLogger(__name__)

NVD_API_URL = "https://services.nvd.nist.gov/rest/json/cves/2.0"
OSV_API_URL = "https://api.osv.dev/v1"
OSV_BATCH_URL = f"{OSV_API_URL}/querybatch"

# Veraxi / dependency-extractor ecosystem names (lowercase, see
# ``ingestion/dependencies.py``) -> OSV ecosystem names. Canonical OSV
# names are also accepted unchanged (case-insensitive lookup).
OSV_ECOSYSTEM_MAP = {
    "pypi": "PyPI",
    "pip": "PyPI",
    "npm": "npm",
    "maven": "Maven",
    "pub": "Pub",
    "go": "Go",
    "cargo": "crates.io",
    "crates.io": "crates.io",
    "crates": "crates.io",
    "cpe": "cpe",
}
KEV_JSON_URL = (
    "https://www.cisa.gov/sites/default/files/feeds/"
    "known_exploited_vulnerabilities.json"
)
EPSS_API_URL = "https://api.first.org/data/v1/epss"

NODE_LABELS = ("CVE", "CWE", "Package")
EDGE_TYPES = ("HAS_WEAKNESS", "AFFECTS")

_VERSION_RE = re.compile(r"^\d+(?:\.\d+)*$")


# ---------------------------------------------------------------------------
# Version comparison (conservative, fail closed)
# ---------------------------------------------------------------------------


def parse_version(version: str | None) -> tuple[int, ...] | None:
    """Parse a plain numeric dotted version, or ``None`` if unparseable.

    A leading ``v`` is tolerated. Anything with pre-release / build
    suffixes, wildcards or non-numeric components is unparseable —
    callers must treat that as unknown, never as a match.
    """
    if version is None:
        return None
    text = str(version).strip()
    if text.startswith(("v", "V")):
        text = text[1:]
    if not _VERSION_RE.match(text):
        return None
    return tuple(int(part) for part in text.split("."))


def compare_versions(left: str | None, right: str | None) -> int | None:
    """-1/0/1 comparison, or ``None`` when either side is unparseable."""
    parsed_left, parsed_right = parse_version(left), parse_version(right)
    if parsed_left is None or parsed_right is None:
        return None
    width = max(len(parsed_left), len(parsed_right))
    padded_left = parsed_left + (0,) * (width - len(parsed_left))
    padded_right = parsed_right + (0,) * (width - len(parsed_right))
    if padded_left < padded_right:
        return -1
    if padded_left > padded_right:
        return 1
    return 0


@dataclass
class VersionRange:
    """One CPE match entry: a product plus its affected version range."""

    criteria: str = ""
    vendor: str = ""
    product: str = ""
    criteria_version: str = ""
    vulnerable: bool = True
    version_start_including: str | None = None
    version_start_excluding: str | None = None
    version_end_including: str | None = None
    version_end_excluding: str | None = None
    # OSV-derived ranges: the ecosystem of ``product`` and the raw
    # OSV ``introduced`` / ``fixed`` range events (mirrored into the
    # version_start_including / version_end_excluding fields above so
    # the fail-closed comparator above applies unchanged).
    ecosystem: str = ""
    introduced: str | None = None
    fixed: str | None = None

    def properties(self) -> dict[str, Any]:
        return {
            "criteria": self.criteria,
            "criteria_version": self.criteria_version,
            "vulnerable": self.vulnerable,
            "version_start_including": self.version_start_including,
            "version_start_excluding": self.version_start_excluding,
            "version_end_including": self.version_end_including,
            "version_end_excluding": self.version_end_excluding,
            "ecosystem": self.ecosystem,
            "introduced": self.introduced,
            "fixed": self.fixed,
        }


def version_in_range(version: str | None, version_range: VersionRange) -> str:
    """Classify ``version`` against ``version_range``.

    Returns ``"matched"``, ``"not_matched"`` or ``"unknown"``. Unknown
    is returned whenever a confident decision is impossible: the
    installed version is missing/unparseable, a stated bound is
    unparseable, the CPE entry is not marked vulnerable has already
    been handled by the caller, or the entry carries neither bounds
    nor a concrete criteria version.
    """
    if not version_range.vulnerable:
        return "not_matched"
    if parse_version(version) is None:
        return "unknown"
    bounds = (
        version_range.version_start_including,
        version_range.version_start_excluding,
        version_range.version_end_including,
        version_range.version_end_excluding,
    )
    if all(bound is None for bound in bounds):
        criteria_version = version_range.criteria_version
        if not criteria_version or criteria_version in ("*", "-"):
            return "unknown"
        comparison = compare_versions(version, criteria_version)
        if comparison is None:
            return "unknown"
        return "matched" if comparison == 0 else "not_matched"
    checks: list[bool] = []
    start_incl = version_range.version_start_including
    if start_incl is not None:
        comparison = compare_versions(version, start_incl)
        if comparison is None:
            return "unknown"
        checks.append(comparison >= 0)
    start_excl = version_range.version_start_excluding
    if start_excl is not None:
        comparison = compare_versions(version, start_excl)
        if comparison is None:
            return "unknown"
        checks.append(comparison > 0)
    end_incl = version_range.version_end_including
    if end_incl is not None:
        comparison = compare_versions(version, end_incl)
        if comparison is None:
            return "unknown"
        checks.append(comparison <= 0)
    end_excl = version_range.version_end_excluding
    if end_excl is not None:
        comparison = compare_versions(version, end_excl)
        if comparison is None:
            return "unknown"
        checks.append(comparison < 0)
    return "matched" if all(checks) else "not_matched"


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------


@dataclass
class CVERecord:
    """One parsed CVE with its weaknesses and affected packages."""

    id: str
    description: str = ""
    severity: str | None = None
    cvss_score: float | None = None
    published: str | None = None
    last_modified: str | None = None
    cwe_ids: list[str] = field(default_factory=list)
    affected: list[VersionRange] = field(default_factory=list)
    # Advisory aliases (e.g. a GHSA-/PYSEC- record's CVE-* alias) so
    # KEV enrichment can match OSV records whose primary id is not a CVE.
    aliases: list[str] = field(default_factory=list)
    kev: bool = False
    kev_date: str | None = None
    epss_score: float | None = None
    epss_percentile: float | None = None
    qdrant_point_ids: list[str] = field(default_factory=list)

    def properties(self, tenant_id: str) -> dict[str, Any]:
        props: dict[str, Any] = {
            "id": self.id,
            "description": self.description,
            "severity": self.severity,
            "cvss_score": self.cvss_score,
            "published": self.published,
            "last_modified": self.last_modified,
            "kev": self.kev,
            "kev_date": self.kev_date,
            "epss_score": self.epss_score,
            "epss_percentile": self.epss_percentile,
            "aliases": list(self.aliases),
            "tenant_id": tenant_id,
        }
        if self.qdrant_point_ids:
            props["qdrant_point_ids"] = list(self.qdrant_point_ids)
        return props


# ---------------------------------------------------------------------------
# NVD API 2.0 parsing (pure)
# ---------------------------------------------------------------------------


def _vuln_key(tenant_id: str, label: str, identifier: str) -> str:
    return f"{tenant_id}::{label}::{identifier}"


def _package_ecosystem(affected: VersionRange) -> str:
    """Ecosystem for a package node: OSV ecosystem, or ``"cpe"`` for NVD."""
    return affected.ecosystem or "cpe"


def _package_key(tenant_id: str, affected: VersionRange, package_name: str) -> str:
    """Package node key: ``(ecosystem, normalized_name)`` scoped to tenant."""
    return _vuln_key(
        tenant_id, "Package", f"{_package_ecosystem(affected)}:{package_name}"
    )


def _write_cve(client: Any, record: CVERecord, tenant_id: str) -> None:
    query = """
    MERGE (n:CVE {vuln_key: $vuln_key})
    SET n += $properties
    """
    properties = record.properties(tenant_id)
    properties["vuln_key"] = _vuln_key(tenant_id, "CVE", record.id)
    client.execute_write(
        query, {"vuln_key": properties["vuln_key"], "properties": properties}
    )


def _write_cwe_link(client: Any, record: CVERecord, cwe_id: str, tenant_id: str) -> None:
    node_query = """
    MERGE (n:CWE {vuln_key: $vuln_key})
    SET n += $properties
    """
    properties = {"id": cwe_id, "tenant_id": tenant_id}
    properties["vuln_key"] = _vuln_key(tenant_id, "CWE", cwe_id)
    client.execute_write(
        node_query, {"vuln_key": properties["vuln_key"], "properties": properties}
    )
    edge_query = """
    MATCH (a {vuln_key: $from_key})
    MATCH (b {vuln_key: $to_key})
    MERGE (a)-[r:HAS_WEAKNESS]->(b)
    SET r.tenant_id = $tenant_id
    """
    client.execute_write(
        edge_query,
        {
            "from_key": _vuln_key(tenant_id, "CVE", record.id),
            "to_key": _vuln_key(tenant_id, "CWE", cwe_id),
            "tenant_id": tenant_id,
        },
    )


def _write_affects_link(
    client: Any, record: CVERecord, affected: VersionRange, tenant_id: str
) -> None:
    from backend.ingestion.dependencies import normalize_package_name

    package_name = normalize_package_name(affected.product)
    node_query = """
    MERGE (n:Package {vuln_key: $vuln_key})
    SET n += $properties
    """
    properties = {
        "name": package_name,
        "vendor": affected.vendor,
        "ecosystem": _package_ecosystem(affected),
        "tenant_id": tenant_id,
    }
    properties["vuln_key"] = _package_key(tenant_id, affected, package_name)
    client.execute_write(
        node_query, {"vuln_key": properties["vuln_key"], "properties": properties}
    )
    edge_query = """
    MATCH (a {vuln_key: $from_key})
    MATCH (b {vuln_key: $to_key})
    MERGE (a)-[r:AFFECTS {criteria: $criteria}]->(b)
    SET r += $properties, r.tenant_id = $tenant_id
    """
    properties = affected.properties()
    client.execute_write(
        edge_query,
        {
            "from_key": _vuln_key(tenant_id, "CVE", record.id),
            "to_key": _package_key(tenant_id, affected, package_name),
            "criteria": affected.criteria,
            "properties": properties,
            "tenant_id": tenant_id,
        },
    )


def write_vuln_records(
    client: Any,
    records: list[CVERecord],
    tenant_id: str,
    kev_records: list[dict[str, Any]] | None = None,
) -> dict[str, int]:
    """Persist parsed CVE records to Neo4j via ``client``.

    ``client`` is the existing Neo4j storage client (anything exposing
    ``execute_write(query, parameters)``). Every query is
    parameterized; labels/relationship types are fixed literals in
    this module. When ``kev_records`` are given they are applied to
    the CVE records first. Vuln nodes are public reference data, NOT
    text chunks, so — like code-graph nodes — they carry no Qdrant
    point ID. Returns write counts.
    """
    if kev_records:
        apply_kev(records, kev_records)
    cwe_links = 0
    affects_links = 0
    for record in records:
        _write_cve(client, record, tenant_id)
        for cwe_id in record.cwe_ids:
            _write_cwe_link(client, record, cwe_id, tenant_id)
            cwe_links += 1
        for affected in record.affected:
            _write_affects_link(client, record, affected, tenant_id)
            affects_links += 1
    return {
        "cves_written": len(records),
        "cwe_links_written": cwe_links,
        "affects_links_written": affects_links,
    }


def write_vuln_records_batch(
    client: Any,
    records: list[CVERecord],
    tenant_id: str,
    kev_records: list[dict[str, Any]] | None = None,
) -> dict[str, int]:
    """Batch-persist parsed CVE records to Neo4j via ``UNWIND`` queries.

    Reduces N+1 round-trips in ``vuln sync`` to at most 5 parameterized
    writes regardless of record count.
    """
    if kev_records:
        apply_kev(records, kev_records)
    if not records:
        return {"cves_written": 0, "cwe_links_written": 0, "affects_links_written": 0}

    from backend.ingestion.dependencies import normalize_package_name

    cve_rows = []
    cwe_nodes: dict[str, dict[str, Any]] = {}
    cwe_edges = []
    pkg_nodes: dict[str, dict[str, Any]] = {}
    affects_edges = []

    for record in records:
        cve_key = _vuln_key(tenant_id, "CVE", record.id)
        props = record.properties(tenant_id)
        props["vuln_key"] = cve_key
        cve_rows.append({"vuln_key": cve_key, "properties": props})

        for cwe_id in record.cwe_ids:
            cwe_key = _vuln_key(tenant_id, "CWE", cwe_id)
            cwe_nodes.setdefault(
                cwe_key,
                {"vuln_key": cwe_key, "properties": {"id": cwe_id, "tenant_id": tenant_id, "vuln_key": cwe_key}},
            )
            cwe_edges.append({"from_key": cve_key, "to_key": cwe_key, "tenant_id": tenant_id})

        for affected in record.affected:
            pkg_name = normalize_package_name(affected.product)
            pkg_key = _package_key(tenant_id, affected, pkg_name)
            pkg_nodes.setdefault(
                pkg_key,
                {
                    "vuln_key": pkg_key,
                    "properties": {
                        "name": pkg_name,
                        "vendor": affected.vendor,
                        "ecosystem": _package_ecosystem(affected),
                        "tenant_id": tenant_id,
                        "vuln_key": pkg_key,
                    },
                },
            )
            affects_edges.append(
                {
                    "from_key": cve_key,
                    "to_key": pkg_key,
                    "criteria": affected.criteria,
                    "properties": affected.properties(),
                    "tenant_id": tenant_id,
                }
            )

    client.execute_write(
        "UNWIND $rows AS row MERGE (n:CVE {vuln_key: row.vuln_key}) SET n += row.properties",
        {"rows": cve_rows},
    )
    if cwe_nodes:
        client.execute_write(
            "UNWIND $rows AS row MERGE (n:CWE {vuln_key: row.vuln_key}) SET n += row.properties",
            {"rows": list(cwe_nodes.values())},
        )
        client.execute_write(
            "UNWIND $rows AS row MATCH (a {vuln_key: row.from_key}) MATCH (b {vuln_key: row.to_key}) "
            "MERGE (a)-[r:HAS_WEAKNESS]->(b) SET r.tenant_id = row.tenant_id",
            {"rows": cwe_edges},
        )
    if pkg_nodes:
        client.execute_write(
            "UNWIND $rows AS row MERGE (n:Package {vuln_key: row.vuln_key}) SET n += row.properties",
            {"rows": list(pkg_nodes.values())},
        )
        client.execute_write(
            "UNWIND $rows AS row MATCH (a {vuln_key: row.from_key}) MATCH (b {vuln_key: row.to_key}) "
            "MERGE (a)-[r:AFFECTS {criteria: row.criteria}]->(b) SET r += row.properties, r.tenant_id = row.tenant_id",
            {"rows": affects_edges},
        )

    return {
        "cves_written": len(cve_rows),
        "cwe_links_written": len(cwe_edges),
        "affects_links_written": len(affects_edges),
    }



# ---------------------------------------------------------------------------
# OSV.dev parsing + fetch (pure parser; fetch via injected httpx client)
# ---------------------------------------------------------------------------


from backend.ingestion.vuln_feeds import (  # noqa: E402, F401
    _collect_cpe_matches,
    _collect_cve_ids,
    _default_nvd_params,
    _english_description,
    _extract_affected,
    _extract_cwe_ids,
    _extract_severity,
    _osv_queries,
    _osv_range,
    _osv_ranges,
    _parse_cpe,
    apply_epss,
    apply_kev,
    fetch_epss_scores,
    fetch_kev_records,
    fetch_nvd_records,
    fetch_osv_for_packages,
    osv_ecosystem,
    parse_epss_payload,
    parse_kev_csv,
    parse_kev_payload,
    parse_nvd_payload,
    parse_osv_payload,
)


def format_cve_text(record: CVERecord) -> str:
    """Format a CVE record into a searchable text passage for Qdrant."""
    parts = [record.id]
    if record.severity:
        parts.append(f"[{record.severity}]")
    if record.kev:
        parts.append("[CISA KEV]")
    if record.epss_score is not None:
        parts.append(f"[EPSS {record.epss_score:.3f}]")
    if record.cwe_ids:
        parts.append(f"({', '.join(record.cwe_ids)})")
    pkgs = sorted({a.product for a in record.affected if a.product})
    if pkgs:
        parts.append(f"Affects: {', '.join(pkgs[:10])}.")
    if record.description:
        parts.append(record.description)
    return " ".join(parts)


def index_vuln_vectors(
    qdrant_client: Any,
    records: list[CVERecord],
    tenant_id: str,
    collection_name: str | None = None,
) -> int:
    """Embed and upsert CVE records into Qdrant, linking ``qdrant_point_ids``.

    Uses deterministic UUID5 point IDs so re-syncing is idempotent, and stamps
    ``record.qdrant_point_ids`` so Neo4j ``:CVE`` nodes stay bidirectionally
    linked to Qdrant points.
    """
    if not records:
        return 0
    import uuid

    from backend.config import get_config
    from backend.ingestion.chunk_embed import embed_text, embed_text_sparse

    col = collection_name or get_config().qdrant_collection_name
    vectors: list[list[float]] = []
    sparse_vectors: list[dict[str, Any]] = []
    payloads: list[dict[str, Any]] = []
    for record in records:
        text = format_cve_text(record)
        point_id = str(
            uuid.uuid5(uuid.NAMESPACE_URL, f"veraxi:vuln:{tenant_id}:{record.id}")
        )
        record.qdrant_point_ids = [point_id]
        vectors.append(embed_text(text))
        sparse_vectors.append(embed_text_sparse(text))
        payloads.append(
            {
                "point_id": point_id,
                "text": text,
                "title": record.id,
                "cve_id": record.id,
                "severity": record.severity,
                "kev": record.kev,
                "epss_score": record.epss_score,
                "cwe_ids": list(record.cwe_ids),
                "source_type": "vuln_intel",
                "tenant_id": tenant_id,
            }
        )
    qdrant_client.insert_points(
        col,
        vectors,
        sparse_vectors=sparse_vectors,
        payloads=payloads,
        tenant_id=tenant_id,
    )
    return len(payloads)


def fetch_and_write_vuln_intel(
    client: Any,
    tenant_id: str,
    http_client: httpx.Client | None = None,
    api_key: str | None = None,
    qdrant_client: Any = None,
) -> dict[str, int]:
    """Fetch NVD + KEV (+ best-effort EPSS) data and write it for ``tenant_id``."""
    records = fetch_nvd_records(client=http_client, api_key=api_key)
    kev_records = fetch_kev_records(client=http_client)
    cve_ids = _collect_cve_ids(records)
    if cve_ids:
        try:
            apply_epss(records, fetch_epss_scores(cve_ids, client=http_client))
        except SERVICE_BOUNDARY_ERRORS as exc:
            import sentry_sdk

            sentry_sdk.capture_exception(exc)
            logger.warning("EPSS enrichment failed: %s", exc)
    vectors_written = 0
    if qdrant_client is not None:
        vectors_written = index_vuln_vectors(
            qdrant_client, records, tenant_id=tenant_id
        )
    result = write_vuln_records_batch(
        client, records, tenant_id=tenant_id, kev_records=kev_records
    )
    if qdrant_client is not None:
        result["vectors_written"] = vectors_written
    return result


__all__ = [
    "EDGE_TYPES",
    "EPSS_API_URL",
    "KEV_JSON_URL",
    "NODE_LABELS",
    "NVD_API_URL",
    "OSV_API_URL",
    "OSV_BATCH_URL",
    "OSV_ECOSYSTEM_MAP",
    "CVERecord",
    "VersionRange",
    "apply_epss",
    "apply_kev",
    "compare_versions",
    "fetch_and_write_vuln_intel",
    "fetch_epss_scores",
    "fetch_kev_records",
    "fetch_nvd_records",
    "fetch_osv_for_packages",
    "format_cve_text",
    "index_vuln_vectors",
    "osv_ecosystem",
    "parse_epss_payload",
    "parse_kev_csv",
    "parse_kev_payload",
    "parse_nvd_payload",
    "parse_osv_payload",
    "parse_version",
    "version_in_range",
    "write_vuln_records",
    "write_vuln_records_batch",
]
