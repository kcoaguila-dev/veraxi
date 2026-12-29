"""Deterministic CI regression gate for Dart tree-sitter code intelligence (ADR-0008).

Runs the 17-case Dart accuracy fixture from ``backend.evaluation.dart_code_accuracy``
with zero DB or network dependency so call-edge precision/recall in
``backend/ingestion/code_graph.py`` cannot silently regress back toward the
pre-ADR-0008 baseline (0.0000 recall).
"""

from __future__ import annotations

from backend.evaluation.dart_code_accuracy import evaluate_dart_cases


def test_dart_code_accuracy_fixture_meets_adr_0008_thresholds() -> None:
    """Tree-sitter Dart fallback meets precision >= 0.80 and recall >= 0.65."""
    result = evaluate_dart_cases()

    assert len(result["cases"]) == 17
    assert result["true_positives"] + result["false_negatives"] >= 23
    assert result["precision"] is not None
    assert result["precision"] >= 0.80, (
        f"Dart call-edge precision regressed: {result['precision']}"
    )
    assert result["recall"] >= 0.65, (
        f"Dart call-edge recall regressed: {result['recall']}"
    )
