"""NVD, CISA KEV, EPSS, and OSV vulnerability feed parsers and HTTP fetchers."""

from __future__ import annotations

import csv
import io
import logging
import os
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from backend.ingestion.vuln_intel import (
    EPSS_API_URL,
    KEV_JSON_URL,
    NVD_API_URL,
    OSV_API_URL,
    OSV_BATCH_URL,
    OSV_ECOSYSTEM_MAP,
    CVERecord,
    VersionRange,
)

logger = logging.getLogger(__name__)


def _english_description(descriptions: Any) -> str:
    for entry in descriptions or []:
        if entry.get("lang") == "en":
            return entry.get("value", "") or ""
    for entry in descriptions or []:
        return entry.get("value", "") or ""
    return ""


def _extract_cwe_ids(weaknesses: Any) -> list[str]:
    cwe_ids: list[str] = []
    for weakness in weaknesses or []:
        for entry in weakness.get("description") or []:
            value = (entry.get("value") or "").strip()
            if value.startswith("CWE-") and value not in cwe_ids:
                cwe_ids.append(value)
    return cwe_ids


def _extract_severity(metrics: Any) -> tuple[str | None, float | None]:
    metrics = metrics or {}
    for key in ("cvssMetricV31", "cvssMetricV30", "cvssMetricV2"):
        entries = metrics.get(key) or []
        if not entries:
            continue
        ordered = sorted(
            entries, key=lambda e: 0 if e.get("type") == "Primary" else 1
        )
        cvss_data = ordered[0].get("cvssData") or {}
        severity = cvss_data.get("baseSeverity") or ordered[0].get("baseSeverity")
        score = cvss_data.get("baseScore")
        return severity, float(score) if score is not None else None
    return None, None


def _parse_cpe(criteria: str) -> tuple[str, str, str]:
    """Split a CPE 2.3 criteria string into (vendor, product, version)."""
    parts = (criteria or "").split(":")
    # cpe:2.3:<part>:<vendor>:<product>:<version>:...
    vendor = parts[3] if len(parts) > 3 else ""
    product = parts[4] if len(parts) > 4 else ""
    version = parts[5] if len(parts) > 5 else ""
    return vendor, product, version


def _collect_cpe_matches(nodes: Any) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    for node in nodes or []:
        matches.extend(node.get("cpeMatch") or [])
        matches.extend(_collect_cpe_matches(node.get("children")))
    return matches


def _extract_affected(configurations: Any) -> list[VersionRange]:
    affected: list[VersionRange] = []
    for config in configurations or []:
        for match in _collect_cpe_matches(config.get("nodes")):
            criteria = match.get("criteria", "") or ""
            vendor, product, version = _parse_cpe(criteria)
            if not product:
                continue
            affected.append(
                VersionRange(
                    criteria=criteria,
                    vendor=vendor,
                    product=product,
                    criteria_version=version,
                    vulnerable=bool(match.get("vulnerable", True)),
                    version_start_including=match.get("versionStartIncluding"),
                    version_start_excluding=match.get("versionStartExcluding"),
                    version_end_including=match.get("versionEndIncluding"),
                    version_end_excluding=match.get("versionEndExcluding"),
                )
            )
    return affected


def parse_nvd_payload(payload: dict) -> list[CVERecord]:
    """Parse an NVD API 2.0 response payload into :class:`CVERecord`s.

    Pure function over the already-decoded JSON body
    (``vulnerabilities[].cve``). Malformed entries are skipped.
    """
    records: list[CVERecord] = []
    for item in (payload or {}).get("vulnerabilities") or []:
        cve = (item or {}).get("cve") or {}
        cve_id = cve.get("id")
        if not cve_id:
            continue
        severity, score = _extract_severity(cve.get("metrics"))
        records.append(
            CVERecord(
                id=cve_id,
                description=_english_description(cve.get("descriptions")),
                severity=severity,
                cvss_score=score,
                published=cve.get("published"),
                last_modified=cve.get("lastModified"),
                cwe_ids=_extract_cwe_ids(cve.get("weaknesses")),
                affected=_extract_affected(cve.get("configurations")),
            )
        )
    return records


# ---------------------------------------------------------------------------
# CISA KEV parsing (pure; JSON + CSV shapes)
# ---------------------------------------------------------------------------


def parse_kev_payload(payload: dict) -> list[dict[str, Any]]:
    """Parse the CISA KEV JSON feed into plain record dicts."""
    records: list[dict[str, Any]] = []
    for entry in (payload or {}).get("vulnerabilities") or []:
        cve_id = entry.get("cveID")
        if not cve_id:
            continue
        records.append(
            {
                "cve_id": cve_id,
                "vendor_project": entry.get("vendorProject", ""),
                "product": entry.get("product", ""),
                "vulnerability_name": entry.get("vulnerabilityName", ""),
                "date_added": entry.get("dateAdded"),
                "known_ransomware_campaign_use": entry.get(
                    "knownRansomwareCampaignUse", ""
                ),
                "description": entry.get("shortDescription", ""),
            }
        )
    return records


def parse_kev_csv(text: str) -> list[dict[str, Any]]:
    """Parse the CISA KEV CSV export (same fields, CSV headers)."""
    records: list[dict[str, Any]] = []
    reader = csv.DictReader(io.StringIO(text or ""))
    for row in reader:
        cve_id = (row.get("cveID") or "").strip()
        if not cve_id:
            continue
        records.append(
            {
                "cve_id": cve_id,
                "vendor_project": (row.get("vendorProject") or "").strip(),
                "product": (row.get("product") or "").strip(),
                "vulnerability_name": (row.get("vulnerabilityName") or "").strip(),
                "date_added": (row.get("dateAdded") or "").strip() or None,
                "known_ransomware_campaign_use": (
                    row.get("knownRansomwareCampaignUse") or ""
                ).strip(),
                "description": (row.get("shortDescription") or "").strip(),
            }
        )
    return records


def apply_kev(records: list[CVERecord], kev_records: list[dict[str, Any]]) -> list[CVERecord]:
    """Mark CVE records that appear in the KEV catalogue (mutates + returns).

    A record matches when its own id *or any of its aliases* is a KEV
    CVE id — OSV advisories are often keyed by GHSA-/PYSEC- ids whose
    CVE id only appears in ``aliases``.
    """
    kev_by_id = {entry["cve_id"]: entry for entry in kev_records}
    for record in records:
        kev_entry = kev_by_id.get(record.id)
        if kev_entry is None:
            for alias in record.aliases:
                kev_entry = kev_by_id.get(alias)
                if kev_entry is not None:
                    break
        if kev_entry is not None:
            record.kev = True
            record.kev_date = kev_entry.get("date_added")
    return records


def parse_epss_payload(payload: dict[str, Any]) -> dict[str, tuple[float, float]]:
    """Parse a FIRST EPSS API response into ``{cve_id: (epss, percentile)}``."""
    scores: dict[str, tuple[float, float]] = {}
    for entry in (payload or {}).get("data") or []:
        cve_id = (entry.get("cve") or "").strip().upper()
        if not cve_id:
            continue
        try:
            epss = float(entry["epss"])
            percentile = float(entry["percentile"])
        except (KeyError, TypeError, ValueError):
            continue
        scores[cve_id] = (epss, percentile)
    return scores


def apply_epss(
    records: list[CVERecord], epss_map: dict[str, tuple[float, float]]
) -> list[CVERecord]:
    """Attach EPSS score and percentile to CVE records (mutates + returns).

    Matches ``record.id`` or any ``CVE-*`` alias, taking the highest EPSS
    score if multiple aliases match.
    """
    if not epss_map:
        return records
    for record in records:
        candidates = [record.id.upper()] + [a.upper() for a in record.aliases]
        best: tuple[float, float] | None = None
        for cid in candidates:
            hit = epss_map.get(cid)
            if hit is not None and (best is None or hit[0] > best[0]):
                best = hit
        if best is not None:
            record.epss_score, record.epss_percentile = best
    return records


# ---------------------------------------------------------------------------
# Neo4j writer (code_graph.py patterns: tenant-scoped, parameterized)
# ---------------------------------------------------------------------------




def osv_ecosystem(ecosystem: str | None) -> str | None:
    """Map a Veraxi ecosystem name to its OSV ecosystem name, or None."""
    if not ecosystem:
        return None
    return OSV_ECOSYSTEM_MAP.get(str(ecosystem).strip().lower())


def _osv_ranges(affected_entry: dict[str, Any], package: dict[str, Any]) -> list[VersionRange]:
    """Convert one OSV ``affected`` entry into VersionRange objects."""
    name = package.get("name", "") or ""
    ecosystem = package.get("ecosystem", "") or ""
    ranges: list[VersionRange] = []
    for rng in affected_entry.get("ranges") or []:
        if rng.get("type") not in (None, "ECOSYSTEM", "SEMVER"):
            continue
        introduced: str | None = None
        for event in rng.get("events") or []:
            if "introduced" in event:
                if introduced is not None:
                    ranges.append(_osv_range(name, ecosystem, introduced, None, None))
                introduced = event.get("introduced")
            elif "fixed" in event:
                ranges.append(_osv_range(name, ecosystem, introduced, event.get("fixed"), None))
                introduced = None
            elif "last_affected" in event:
                ranges.append(_osv_range(name, ecosystem, introduced, None, event.get("last_affected")))
                introduced = None
        if introduced is not None:
            ranges.append(_osv_range(name, ecosystem, introduced, None, None))
    for version in affected_entry.get("versions") or []:
        ranges.append(
            VersionRange(
                criteria=f"osv:{ecosystem}:{name}:{version}",
                product=name,
                criteria_version=str(version),
                vulnerable=True,
                ecosystem=ecosystem,
            )
        )
    return ranges


def _osv_range(
    name: str,
    ecosystem: str,
    introduced: str | None,
    fixed: str | None,
    last_affected: str | None,
) -> VersionRange:
    start = introduced if introduced and introduced != "0" else None
    return VersionRange(
        criteria=f"osv:{ecosystem}:{name}:{introduced or ''}-{fixed or last_affected or ''}",
        product=name,
        vulnerable=True,
        version_start_including=start,
        version_end_excluding=fixed,
        version_end_including=last_affected,
        ecosystem=ecosystem,
        introduced=introduced,
        fixed=fixed,
    )


def parse_osv_payload(payload: dict[str, Any]) -> CVERecord | None:
    """Parse one OSV advisory document (``GET /v1/vulns/{id}`` shape)."""
    if not payload or not payload.get("id"):
        return None
    aliases = [a for a in (payload.get("aliases") or []) if a]
    severity = None
    db_specific = payload.get("database_specific") or {}
    if isinstance(db_specific.get("severity"), str):
        severity = db_specific["severity"].upper()
    cwe_ids = [c for c in (db_specific.get("cwe_ids") or []) if str(c).startswith("CWE-")]
    affected: list[VersionRange] = []
    for entry in payload.get("affected") or []:
        affected.extend(_osv_ranges(entry, entry.get("package") or {}))
    return CVERecord(
        id=payload["id"],
        description=payload.get("summary") or payload.get("details") or "",
        severity=severity,
        published=payload.get("published"),
        last_modified=payload.get("modified"),
        cwe_ids=cwe_ids,
        affected=affected,
        aliases=aliases,
    )


def _osv_queries(packages: list[dict[str, Any]]) -> list[dict[str, Any] | None]:
    """Build OSV querybatch queries; None marks an unmappable package."""
    queries: list[dict[str, Any] | None] = []
    for package in packages or []:
        ecosystem = osv_ecosystem(package.get("ecosystem"))
        name = (package.get("name") or "").strip()
        version = package.get("version")
        if not ecosystem or ecosystem == "cpe" or not name or not version:
            queries.append(None)
            continue
        queries.append(
            {"package": {"name": name, "ecosystem": ecosystem}, "version": str(version)}
        )
    return queries


def fetch_osv_for_packages(
    packages: list[dict[str, Any]],
    client: httpx.Client | None = None,
) -> list[CVERecord]:
    """Batch-query OSV.dev for ``packages`` and hydrate full advisories.

    ``packages`` are dependency records (``name`` / ``version`` /
    ``ecosystem``). Queries are POSTed to ``/v1/querybatch`` in chunks
    of at most 1000; each returned advisory id is then hydrated via
    ``GET /v1/vulns/{id}`` and parsed with :func:`parse_osv_payload`.
    Packages whose ecosystem has no OSV mapping, or that carry no
    concrete version, are skipped (fail closed — no version, no query).
    Tests inject a mock-transport ``httpx.Client``; no key is needed.
    """
    queries = _osv_queries(packages)
    valid = [q for q in queries if q is not None]
    if not valid:
        return []
    own_client = client is None
    http_client = client or httpx.Client(timeout=30.0)
    try:
        vuln_ids: list[str] = []
        for start in range(0, len(valid), 1000):
            chunk = valid[start : start + 1000]
            response = http_client.post(OSV_BATCH_URL, json={"queries": chunk})
            response.raise_for_status()
            for result in (response.json() or {}).get("results") or []:
                for vuln in (result or {}).get("vulns") or []:
                    vuln_id = vuln.get("id")
                    if vuln_id and vuln_id not in vuln_ids:
                        vuln_ids.append(vuln_id)
        records: list[CVERecord] = []
        for vuln_id in vuln_ids:
            detail = http_client.get(f"{OSV_API_URL}/vulns/{vuln_id}")
            detail.raise_for_status()
            record = parse_osv_payload(detail.json() or {})
            if record is not None:
                records.append(record)
        return records
    finally:
        if own_client:
            http_client.close()


# ---------------------------------------------------------------------------
# Fetch layer (thin httpx wrappers; tests inject a mock-transport client)
# ---------------------------------------------------------------------------


def _default_nvd_params(days: int = 30, results_per_page: int = 100) -> dict[str, Any]:
    """Return bounded NVD query params for recent CVEs."""
    end = datetime.now(UTC)
    start = end - timedelta(days=days)
    fmt = "%Y-%m-%dT%H:%M:%S.000Z"
    return {
        "resultsPerPage": results_per_page,
        "lastModStartDate": start.strftime(fmt),
        "lastModEndDate": end.strftime(fmt),
    }


def fetch_nvd_records(
    client: httpx.Client | None = None,
    api_key: str | None = None,
    extra_params: dict[str, Any] | None = None,
) -> list[CVERecord]:
    """GET the NVD API 2.0 CVE endpoint and parse the response.

    The API key comes from the ``NVD_API_KEY`` environment variable
    unless explicitly passed; it is sent as the ``apiKey`` header and
    never hardcoded or logged.
    """
    key = api_key if api_key is not None else os.environ.get("NVD_API_KEY")
    headers = {"apiKey": key} if key else {}
    params = extra_params if extra_params is not None else _default_nvd_params()
    own_client = client is None
    http_client = client or httpx.Client(timeout=30.0)
    try:
        response = http_client.get(
            NVD_API_URL, headers=headers, params=params
        )
        response.raise_for_status()
        return parse_nvd_payload(response.json())
    finally:
        if own_client:
            http_client.close()


def fetch_kev_records(client: httpx.Client | None = None) -> list[dict[str, Any]]:
    """GET the CISA KEV JSON feed and parse it into record dicts."""
    own_client = client is None
    http_client = client or httpx.Client(timeout=30.0)
    try:
        response = http_client.get(KEV_JSON_URL)
        response.raise_for_status()
        return parse_kev_payload(response.json())
    finally:
        if own_client:
            http_client.close()


def _collect_cve_ids(records: list[CVERecord]) -> list[str]:
    """Collect unique ``CVE-*`` ids across record ids and aliases."""
    seen: list[str] = []
    seen_set: set[str] = set()
    for record in records:
        for cid in [record.id, *record.aliases]:
            upper = (cid or "").strip().upper()
            if upper.startswith("CVE-") and upper not in seen_set:
                seen_set.add(upper)
                seen.append(upper)
    return seen


def fetch_epss_scores(
    cve_ids: list[str], client: httpx.Client | None = None
) -> dict[str, tuple[float, float]]:
    """Batch-fetch EPSS scores from FIRST.org (chunks of 100, no key needed)."""
    clean_ids = sorted({c.strip().upper() for c in cve_ids if c and c.strip().upper().startswith("CVE-")})
    if not clean_ids:
        return {}
    own_client = client is None
    http_client = client or httpx.Client(timeout=30.0)
    scores: dict[str, tuple[float, float]] = {}
    try:
        for start in range(0, len(clean_ids), 100):
            chunk = clean_ids[start : start + 100]
            response = http_client.get(EPSS_API_URL, params={"cve": ",".join(chunk)})
            response.raise_for_status()
            scores.update(parse_epss_payload(response.json()))
        return scores
    finally:
        if own_client:
            http_client.close()


