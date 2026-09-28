# Feature: AIS & Dark-Vessel Attribution Forensics

**Subsystem Directory:** `attribution/`  
**Primary Responsibilities:**
- Intersect candidate vessel trajectories with OpenDrift origin probability cones ($p50, p75, p90$).
- Enforce 4D spatiotemporal Closest Point of Approach (CPA) causal exoneration gate.
- Extract 14-dimensional anomaly feature vectors from AIS kinematics and historical gaps.
- Run Isolation Forest scoring combined with Counterfactual SHAP feature attributions.
- Identify deliberate dark-vessel AIS transmission disabling events.
- Filter stationary offshore oil rigs and drilling installations.

---

## 1. Input & Output Data Contracts

### 1.1 Ingestion Contract (Consumes `origin_ensemble.json`)
Requires `spill_id`, `origin_zone.p50/p75/p90` polygon geometries, and `estimated_onset_time`.

### 1.2 Output Contract (Produces `attribution_result.json`)
```json
{
  "spill_id": "string",
  "candidates": [
    {
      "vessel_id": "string (MMSI where real)",
      "vessel_name": "string | null",
      "imo": "string | null",
      "flag_country": "string | null",
      "vessel_type": "string | null",
      "last_known_position": [0.0, 0.0],
      "ais_positions": [
        {
          "timestamp": "ISO8601 UTC",
          "lat": 0.0,
          "lon": 0.0,
          "sog": 0.0,
          "cog": 0.0,
          "is_reconstructed": false
        }
      ],
      "route_reconstruction": {
        "intersects_50pct": false,
        "intersects_75pct": false,
        "intersects_90pct": true,
        "min_distance_km": 1.2,
        "ray_trace_score": 0.88
      },
      "suspicion_score": 0.89,
      "confidence_interval": [0.82, 0.94],
      "confidence_interval_method": "placeholder_width_pending_bootstrap",
      "evidence_trace": {
        "proximity_score": 0.92,
        "path_match_score": 0.88,
        "confession_match_score": 0.84,
        "anomaly_score": 0.91,
        "vessel_type_prior": 0.85,
        "dominant_factor": "path_match_score",
        "shap_explanation": { "lane_deviation": 0.31, "dark_gap_duration": 0.28 },
        "counterfactuals": [ "AIS gap during reverse drift transit window" ],
        "narrative": "Vessel exhibited an unannounced AIS gap intersecting the 90% drift origin zone."
      },
      "proximate_but_absent_at_origin": false,
      "data_provenance": "real_gfw | real_aisstream_live | synthetic_fallback"
    }
  ],
  "dark_vessel_alert": false,
  "top_k_recovery": { "k": 3, "recovered": true, "confidence": 0.89 },
  "real_vessel_fraction": 0.87
}
```

---

## 2. 14-Feature Anomaly Matrix & Scoring Pipeline

The candidate scoring pipeline evaluates 14 kinematic, behavioral, and forensic metrics:
1. `min_distance_to_cone_km`: Geodesic proximity to drift origin envelope.
2. `temporal_delta_hours`: Alignment with inverted spill onset window ($t_0$).
3. `ais_gap_duration_hours`: Length of unannounced transponder silence.
4. `ais_gap_in_cone`: Boolean flag indicating gap initiation inside origin contours.
5. `speed_anomaly_score`: Deviation from standard transit speed for vessel class.
6. `course_change_deg`: Erratic heading variations during slick formation.
7. `draught_change_meters`: Bilge discharge or cargo transfer displacement indicator.
8. `vessel_type_risk_prior`: Prior risk weight (Crude Tanker > Cargo > Tug > Fishing).
9. `flag_state_risk`: High-risk flag state or flags of convenience index.
10. `historical_violation_count`: GFW historical incident record.
11. `discrete_frechet_distance`: Shape alignment between vessel track and forward slick trail.
12. `reverse_drift_intersection_rank`: Deepest contour level intersected ($p50 > p75 > p90$).
13. `nighttime_transit_flag`: Discharge under cover of darkness indicator.
14. `stationary_exclusion_flag`: Inert platform filter.

---

## 3. Critical Code "Gotchas" & Invariants (DO NOT REFACTOR)

> [!CAUTION]
> 1. **Data Provenance Honesty Rule:**  
>    `data_provenance` is strictly mandatory per candidate. Acceptable values are `'real_gfw'`, `'real_aisstream_live'`, or `'synthetic_fallback'`. Never silently forge synthetic AIS pings as real data; courts and forensic inspectors require clear provenance markers.
>
> 2. **Causal Exoneration Gate (4D Spatiotemporal CPA):**  
>    In `attribution/route_reconstruction.py`, proximity alone does not imply culpability. Both $\Delta d_{\text{CPA}} \le 3.0\text{ km}$ AND $|\Delta t_{\text{CPA}}| \le 1.5\text{ h}$ must be satisfied. Vessels failing this condition receive a $0.25\times$ penalty and `proximate_but_absent_at_origin = true`.
>
> 3. **Stationary Rig Filter:**  
>    Offshore platforms (e.g. MOPU SAGAR SAMRAT, FPSOs) produce low speed and localized positions that naive anomaly models flag as anomalous loitering. `_is_stationary_installation()` in `scorer.py` filters these prior to Isolation Forest ranking.
>
> 4. **Candidate Rank 6+ Distance Decay:**  
>    When ranking $>5$ candidates, ensure ray-trace coordinate fallback applies exponential distance decay to prevent coordinate collision with the centroid.
