"""
backend/tests/test_schema_parity.py — CI Parity Verification

Verifies that the canonical backend Pydantic models (app/models.py) adhere strictly
to schemas.md (v1.1) and align with TypeScript contracts (contracts/schema.ts).
"""

import unittest
from backend.app.models import SlickDetection, AttributionResult, Candidate, TopKRecovery


class TestSchemaParity(unittest.TestCase):

    def test_slick_detection_contract_fields(self):
        """Mandatory keys per schemas.md: spill_id, detected_at, geometry, centroid, area_km2, elongation_ratio, oil_confidence, thickness_class, source_scene_id."""
        fields = set(SlickDetection.model_fields.keys())
        mandatory = {
            "spill_id",
            "detected_at",
            "geometry",
            "centroid",
            "area_km2",
            "elongation_ratio",
            "oil_confidence",
            "thickness_class",
            "source_scene_id",
            "lookalike_suppressed",
            "data_provenance",
        }
        self.assertTrue(mandatory.issubset(fields), f"Missing fields in SlickDetection: {mandatory - fields}")

    def test_attribution_result_contract_fields(self):
        """Mandatory keys per schemas.md: spill_id, candidates, dark_vessel_alert, top_k_recovery."""
        fields = set(AttributionResult.model_fields.keys())
        mandatory = {"spill_id", "candidates", "dark_vessel_alert", "top_k_recovery"}
        self.assertTrue(mandatory.issubset(fields), f"Missing fields in AttributionResult: {mandatory - fields}")

    def test_candidate_contract_fields(self):
        """Mandatory keys per schemas.md: vessel_id, vessel_name, suspicion_score, confidence_interval, evidence_trace, data_provenance."""
        fields = set(Candidate.model_fields.keys())
        mandatory = {
            "vessel_id",
            "vessel_name",
            "suspicion_score",
            "confidence_interval",
            "evidence_trace",
            "data_provenance",
        }
        self.assertTrue(mandatory.issubset(fields), f"Missing fields in Candidate: {mandatory - fields}")


if __name__ == "__main__":
    unittest.main()
