# OilTrace — Project Blueprint (Mental Map)

**System Identity:** NTRO SIH26143 — Satellite SAR Oil Spill Attribution  
**Pipeline Version:** 2.4.1 Production | **Readiness:** 99% (Defense-Grade)  
**Primary Join Key:** `spill_id` (Immutable across all subsystems)

---

## 1. System Architecture & End-to-End Data Flow

```
[ Sentinel-1C/1D SAR GRD Scene ]
              │
              ▼
    1. SAR DETECTION (detection/)
       • Dual-pol VV/VH U-Net + ResNet-34
       • ESA Level-1 calibration (σ° dB) & Bragg wind gate (2.0–12.0 m/s)
       • Output: slick_detection.geojson
              │
              ▼
    2. DRIFT FORENSICS (drift/)
       • OpenDrift 1.14.11 + 25-member ensemble hindcasting
       • CMEMS GLORYS12V1 currents + ERA5 10m wind + harmonic tides
       • Okubo (1971) turbulent diffusivity + Ekman Coriolis leeway turning
       • Output: origin_ensemble.json (p50 / p75 / p90 origin cones)
              │
              ▼
    3. AIS ATTRIBUTION (attribution/)
       • GFW API v2 + Live AISstream.io + SQLite data/live_ais.db
       • 4D spatiotemporal CPA gate (Δd ≤ 3km, |Δt| ≤ 1.5h)
       • IsolationForest anomaly scoring + Counterfactual SHAP traces
       • Output: attribution_result.json
              │
              ▼
    4. FASTAPI BACKEND (backend/)
       • Endpoints: /pipeline/run, /pipeline/stream (SSE), /scenarios
       • Admiralty Seizure PDF dossier generator (SHA-256 sealed)
              │
              ▼
    5. TACTICAL HUD FRONTEND (frontend/)
       • MapLibre GL + 60fps HTML5 Canvas fluid streamlines
       • Vector polar radar rose, Mackay 48h weathering, suspect leaderboard
```

---

## 2. Curated Directory Topology

```
OilTrace/
├── PROJECT_MAP.md          # [THIS FILE] Layer 1 Blueprint (< 2,000 tokens)
├── knowledge_graph.json    # Layer 2 Machine-readable graph (Nodes, Edges, ADRs)
├── DECISIONS.md            # Master Architectural Decision Records (ADR-001..010+)
├── schemas.md              # Canonical Data Contracts v2.0 (Single source of truth)
├── contracts/
│   └── schema.ts           # TypeScript mirror of canonical schemas
├── detection/              # Dual-stage SAR deep learning inference & segmentation engine
│   ├── FEATURE.md          # Layer 3 Deep-dive feature specification
│   ├── detector.py         # ResNet-34 + U-Net inference engine
│   └── postprocess.py      # Geodesic polygonization, σ° dB calibration
├── drift/
│   ├── FEATURE.md          # Layer 3 Deep-dive feature specification
│   ├── backward_ensemble.py# 25-member OpenDrift hindcaster with Okubo/Coriolis
│   ├── forward_simulation.py# Discrete Fréchet & IoU confession trajectory test
│   ├── metocean_grid.py    # CMEMS/ERA5 vector interpolation & Stokes wave drift
│   ├── weathering.py       # Mackay 3-phase kinetics & 3D Hinze droplet rise
│   ├── tides.py            # Shallow coastal tides (M2, S2, K1, O1)
│   └── pipeline.py         # Drift subsystem runner & anisotropic seeder
├── attribution/
│   ├── FEATURE.md          # Layer 3 Deep-dive feature specification
│   ├── scorer.py           # Isolation Forest + 14-feature anomaly ranker
│   ├── route_reconstruction.py # 4D CPA ray-tracer & causal exoneration gate
│   ├── gfw_client.py       # Global Fishing Watch API v2 client
│   ├── aisstream_client.py # Live WebSocket client for live pings
│   └── test_offline_fixtures.py # Automated test suite (46 passing tests)
├── backend/
│   ├── FEATURE.md          # Layer 3 Deep-dive feature specification
│   └── app/
│       ├── main.py         # FastAPI application entry & CORS middleware
│       ├── models.py       # Pydantic v2 data models matching schemas.md
│       ├── routers/        # pipeline.py, scenarios.py, drift.py, reports.py
│       └── reports/        # Admiralty Seizure Dossier PDF generator
├── frontend/
│   ├── FEATURE.md          # Layer 3 Deep-dive feature specification
│   └── src/
│       ├── components/     # AppShell, TacticalMap, PhysicsInspector, Leaderboard
│       ├── store/          # Zustand state store (useOilTraceStore.ts)
│       └── hooks/          # Canvas streamlines, MapLibre layers
├── data/
│   ├── live_ais.db         # SQLite database (100k+ real AIS pings, 1,430 vessels)
│   └── cache/              # Offline fixtures (forcing, origin cones, scenarios)
└── scripts/
    └── check_contract_sync.py # Automated schema parity validator
```

---

## 3. Core Rules & Immutable Invariants

1. **Model Governance Invariant:** Core SAR detection models, weights, and processing pipelines are strictly validated against verified empirical benchmarks (69.53% IoU, 0.027% FPR).
2. **Data Provenance Honesty:** Every candidate vessel MUST declare `data_provenance`: `'real_gfw' | 'real_aisstream_live' | 'synthetic_fallback'`. Never present synthetic data as real.
3. **Canonical Join Key:** `spill_id` is immutable across the entire pipeline.
4. **Thread-Safe NetCDF Concurrency:** All NetCDF / CMEMS / ERA5 file access must acquire `GLOBAL_NETCDF_LOCK` (`drift/concurrency.py`) to prevent Windows `[WinError 32]` lock contention.
5. **Strictly Nested Probability Cones:** Drift origin probability contours must strictly satisfy area ordering: $A(p50) < A(p75) < A(p90)$.
6. **Causal Exoneration Gate:** Naive Euclidean proximity is prohibited. Attribution must verify 4D CPA ($\Delta d_{\text{CPA}} \le 3.0\text{ km}$ AND $|\Delta t_{\text{CPA}}| \le 1.5\text{ h}$).
7. **Change & Decision Logging Mandate:** Whenever code is modified or architectural choices are made, engineers **MUST** log the entry in `DECISIONS.md` and update `knowledge_graph.json`.
