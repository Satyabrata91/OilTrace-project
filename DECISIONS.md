# OilTrace — Architectural Decision Records (ADR Log)

This document is the historical and ongoing register of architectural decisions for **OilTrace (SIH26143)**. 

> [!IMPORTANT]
> **MANDATORY MAINTENANCE RULE:**  
> Any code change, bug fix, or design decision **MUST** be recorded here as a new ADR entry (or append to existing ADRs) and synchronized into `knowledge_graph.json`.

---

## Decision Record Template (For Future Decisions)

```markdown
### ADR-XXX: [Descriptive Title of Decision]
- **Date:** YYYY-MM-DD
- **Status:** [Proposed | Accepted | Superseded | Deprecated]
- **Subsystem:** [Detection | Drift | Attribution | Backend | Frontend | Contracts]
- **Context & Problem:** What challenge, bug, or design tradeoff triggered this decision?
- **Decision & Implementation:** What concrete technical architecture, algorithm, or pattern was chosen?
- **Impact & Affected Files:** List of files, contracts, or tests modified or constrained.
- **Verification:** How was this decision validated (tests, benchmarks, metrics)?
```

---

## Historical & Active Decision Records

### ADR-001: Immutable `spill_id` as Universal Relational Key
- **Date:** 2026-08-15
- **Status:** Accepted
- **Subsystem:** Contracts / Cross-System
- **Context & Problem:** Early prototypes suffered mismatched naming conventions across subsystems (`SPILL-2026-001` in drift vs `SPILL-2026-ARABIAN-001` in attribution and cache), leading to failed joins and dropped candidate lookups.
- **Decision & Implementation:** Enforced `spill_id` as an immutable, globally unique string primary key joining `slick_detection.geojson` $\rightarrow$ `origin_ensemble.json` $\rightarrow$ `attribution_result.json` $\rightarrow$ `EvidenceDossier`.
- **Impact & Affected Files:** `schemas.md`, `contracts/schema.ts`, `backend/app/models.py`, `drift/pipeline.py`, `attribution/scorer.py`.
- **Verification:** Validated by `scripts/check_contract_sync.py` and scenario cache normalization.

---

### ADR-002: Strict Data Provenance Honesty & Anti-Hallucination Gate
- **Date:** 2026-08-18
- **Status:** Accepted
- **Subsystem:** Attribution / Backend / Frontend
- **Context & Problem:** In defense and maritime security investigations, synthesizing or faking suspect vessels without explicit disclosure destroys legal evidentiary credibility.
- **Decision & Implementation:** Every candidate vessel must declare `data_provenance` strictly constrained to `'real_gfw' | 'real_aisstream_live' | 'synthetic_fallback'`. Synthetic candidates must explicitly present fallback badges in the UI and dossier.
- **Impact & Affected Files:** `schemas.md`, `attribution/scorer.py`, `backend/app/models.py`, `frontend/src/components/SuspectLeaderboard.tsx`.
- **Verification:** Automated tests in `attribution/test_offline_fixtures.py` verify rejection of unknown provenance values.

---

### ADR-003: 4D Spatiotemporal CPA & Causal Exoneration Gate
- **Date:** 2026-08-22
- **Status:** Accepted
- **Subsystem:** Attribution Forensics
- **Context & Problem:** 2D Euclidean distance flags innocent "red herring" vessels that happen to be passing near the slick hours after discharge, while missing the true polluter who has steamed away.
- **Decision & Implementation:** Implemented 4D dead-reckoning evaluating both closest point of approach distance ($\Delta d_{\text{CPA}} \le 3.0\text{ km}$) AND temporal intersection ($|\Delta t_{\text{CPA}}| \le 1.5\text{ h}$). Vessels failing the causal window receive a 0.25× suspicion penalty and an explicit exoneration tag.
- **Impact & Affected Files:** `attribution/route_reconstruction.py`, `attribution/scorer.py`.
- **Verification:** 46/46 automated offline fixture tests passing.

---

### ADR-004: Strict Nested Ordering of Drift Probability Contours ($p50 \subset p75 \subset p90$)
- **Date:** 2026-08-28
- **Status:** Accepted
- **Subsystem:** Drift Forensics
- **Context & Problem:** A critical inversion bug in early KDE contour polygon extraction resulted in inverted geometry where $A(p50) > A(p90)$, violating basic probability density axioms.
- **Decision & Implementation:** Implemented explicit probability threshold sorting and cumulative density slicing ensuring $A(p50) < A(p75) < A(p90)$ strictly nested.
- **Impact & Affected Files:** `drift/backward_ensemble.py`, `data/cache/scenarios/*.json`.
- **Verification:** Automated contour area assertion tests across all 9 cached benchmark scenarios.

---

### ADR-005: Scale-Dependent Okubo (1971) Diffusivity & Ekman Leeway Coriolis Deflection
- **Date:** 2026-09-02
- **Status:** Accepted
- **Subsystem:** Drift Forensics
- **Context & Problem:** Standard static isotropic diffusion fails in open ocean conditions where turbulent eddies scale with patch size, and wind leeway deflects clockwise in the Northern Hemisphere due to Earth's rotation.
- **Decision & Implementation:** Coupled dynamic Okubo oceanic turbulent diffusivity $K_h(\ell) = 1.03 \times 10^{-4} \cdot \ell^{1.15}\text{ m}^2/\text{s}$ to ensemble spread $\ell$, and added Coriolis wind leeway deflection $\theta = \text{sign}(\text{lat}) \cdot \max(8.0^\circ, 20.0^\circ \exp(-0.04 U_{10}))$.
- **Impact & Affected Files:** `drift/backward_ensemble.py`, `drift/forward_simulation.py`, `backend/app/routers/drift.py`.
- **Verification:** NOAA drifter benchmark achieved Molcard & Boffetta skill score $s = 0.839$ (exceeding $0.40$ oceanographic standard).

---

### ADR-006: 3-Phase Mackay Weathering Kinetics & 3D Hinze Droplet Dynamics
- **Date:** 2026-09-05
- **Status:** Accepted
- **Subsystem:** Drift Forensics / Metocean
- **Context & Problem:** Oil does not remain inert floating mass; it evaporates, forms water-in-oil emulsion mousse, disperses into the water column, and increases exponentially in viscosity.
- **Decision & Implementation:** Integrated Mackay evaporation, mousse kinetics, Delvigne & Sweeney wave dispersion, and 5 Hinze droplet scale bins ($25\,\mu\text{m}$ to $800\,\mu\text{m}$) with Stokes buoyant rise velocity in `drift/weathering.py`.
- **Impact & Affected Files:** `drift/weathering.py`, `frontend/src/components/PhysicsInspector.tsx`.
- **Verification:** Time-series validation over 48 hours matching empirical crude weathering curves.

---

### ADR-007: NetCDF Global Lock (`GLOBAL_NETCDF_LOCK`) for Windows Concurrency
- **Date:** 2026-09-08
- **Status:** Accepted
- **Subsystem:** Drift / Concurrency
- **Context & Problem:** On Windows, multiple threads opening NetCDF forcing files simultaneously trigger OS file lock violations (`[WinError 32] The process cannot access the file because it is being used by another process`).
- **Decision & Implementation:** Implemented a centralized re-entrant mutex `GLOBAL_NETCDF_LOCK` and LRU dataset handle cache in `drift/concurrency.py` wrapped around all xarray/netCDF4 open and close calls.
- **Impact & Affected Files:** `drift/concurrency.py`, `drift/metocean_grid.py`, `drift/fetch_forcing.py`.
- **Verification:** Concurrent multi-client stress test in FastAPI without file locking errors.

---

### ADR-008: Shape-Preserving Monotonic PCHIP Trajectory Interpolation
- **Date:** 2026-09-10
- **Status:** Accepted
- **Subsystem:** Drift / Trajectory Smoothing
- **Context & Problem:** Standard cubic splines produced Runge phenomenon oscillations near coastlines, artificially projecting vessel and drift tracks onto landmasses.
- **Decision & Implementation:** Replaced cubic spline interpolation with Piecewise Cubic Hermite Interpolating Polynomial (PCHIP), strictly preserving trajectory monotonicity without land overshoot.
- **Impact & Affected Files:** `drift/trajectory_interpolator.py`.
- **Verification:** Landmask intersection test verifying zero coastal penetration.

---

### ADR-009: Separation of Benchmark Ground-Truth Replay vs Live Pipeline Simulation
- **Date:** 2026-09-12
- **Status:** Accepted
- **Subsystem:** Frontend / State Management
- **Context & Problem:** The frontend UI previously short-circuited all pipeline requests to cached JSON fixtures, creating a "cache trap" where live executions never touched the backend.
- **Decision & Implementation:** Refactored `frontend/src/store/useOilTraceStore.ts` to introduce explicit `executionMode: 'benchmark' | 'live_pipeline'`, routing live runs to `/pipeline/run` with real Server-Sent Events (SSE) streaming progress.
- **Impact & Affected Files:** `frontend/src/store/useOilTraceStore.ts`, `backend/app/routers/pipeline.py`.
- **Verification:** End-to-end live execution tested against live backend service.

---

### ADR-010: Sentinel-1 Radiometric Calibration & Scott & Alpers Wind Gate
- **Date:** 2026-09-14
- **Status:** Accepted
- **Subsystem:** Detection / Pre-Processing
- **Context & Problem:** Uncalibrated SAR digital numbers (DN) produce erratic damping ratios; calm winds ($<2.0\text{ m/s}$) produce biogenic lookalikes (algae blooms) mimicking oil slicks.
- **Decision & Implementation:** Automated ESA Level-1 calibration ($\sigma^0\text{ dB} = 20\log_{10}(DN) - 83.0$) and implemented Scott & Alpers capillary wave damping gate: rejecting calm wind scenes ($u_{10} < 2.0\text{ m/s}$) as unverified lookalikes and asserting $-8.4\text{ dB}$ mineral damping criteria.
- **Impact & Affected Files:** `detection/postprocess.py`, `detection/test_detection_edge_cases.py`.
- **Verification:** 10/10 edge-case tests passing in `detection/test_detection_edge_cases.py`.
