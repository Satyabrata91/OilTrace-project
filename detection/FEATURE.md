# Feature: Satellite SAR Detection & Segmentation Pipeline

**Subsystem Directory:** `detection/`  
**Model Governance:** **Frozen Model Weights & Calibration Parameters.**  
*Core detection models, neural network architectures, and weights are version-locked.*

**Primary Responsibilities:**
- Ingestion of ESA Sentinel-1C / Sentinel-1D Synthetic Aperture Radar (SAR) Level-1 Ground Range Detected (GRD) products.
- Automated radiometric calibration converting raw 16-bit digital numbers to calibrated backscatter:
  $$\sigma^0_{\text{dB}} = 20\log_{10}(DN) - 83.0$$
- Dual-polarization (VV/VH) segmentation using ResNet-34 + U-Net deep learning cascade.
- Physical lookalike discrimination enforcing Scott & Alpers capillary wave damping ($2.0 \le u_{10} \le 12.0\text{ m/s}$) with $-8.4\text{ dB}$ mineral crude threshold.
- Geodesic hole-subtracted polygonization with true WGS84 surface area ($A_{\text{km2}}$).
- Feature extraction: Elongation ratio and principal orientation heading ($\theta$) powering anisotropic drift particle seeding.

---

## 1. Output Data Contract (`slick_detection.geojson`)

```json
{
  "spill_id": "string",
  "detected_at": "ISO8601 UTC (from SAR product metadata)",
  "geometry": {
    "type": "Polygon | MultiPolygon",
    "coordinates": "[[[lon, lat], ...]]"
  },
  "centroid": [0.0, 0.0],
  "area_km2": 0.0,
  "elongation_ratio": 0.0,
  "oil_confidence": 0.0,
  "thickness_class": "sheen | thin | thick",
  "source_scene_id": "string (Sentinel-1 product ID)",
  "lookalike_suppressed": false,
  "data_provenance": "real_detector | real_uploaded_fixture"
}
```

---

## 2. Radiometric Calibration & Physical Wind Gate

### 2.1 Backscatter Calibration & Dynamic Range Normalization
- **16-Bit Integer DN ($>255$):** Physics calibration $\sigma^0_{\text{dB}} = 20\log_{10}(DN) - 83.0$.
- **8-Bit Normalized ($0 \dots 255$):** Linear decibel mapping $\sigma^0_{\text{dB}} = (DN / 255.0) \times 30.0 - 30.0$.
- **Authentic Decibels ($\le 0\text{ dB}$):** Direct passthrough without modification.

### 2.2 Scott & Alpers Bragg Wave Damping
- **$u_{10} < 2.0\text{ m/s}$ (Low Wind Warning):** Natural biogenic films, cold water upwelling, and calm sea surfaces mimic oil slicks due to lack of background capillary waves. Rejection flag asserted.
- **$2.0 \le u_{10} \le 12.0\text{ m/s}$ (Optimal Bragg Window):** Capillary wave suppression produces stark contrast ($-3.8\text{ dB}$ sheen to $-8.4\text{ dB}$ thick crude). Confirmed spill detection.
- **$u_{10} > 12.0\text{ m/s}$ (High Wind Warning):** Turbulent wave breaking and Langmuir circulation entrain slick droplets beneath the mixed layer.

---

## 3. Critical Code "Gotchas" & Invariants (DO NOT REFACTOR)

> [!CAUTION]
> 1. **Model Governance Invariant:**  
>    Inference kernels and post-processing calibration functions in `detection/detector.py` and `detection/postprocess.py` must maintain parity with verified benchmark checkpoints.
>
> 2. **Geodesic Donut Slick Hole Subtraction:**  
>    When converting segmented raster masks to vector polygons, inner holes (e.g. unpolluted water enclosed within an emulsion ring) must be subtracted from the exterior shell coordinates. Naive outer bounding envelopes corrupt true slick area $A_{\text{km2}}$ by up to $40\%$.
>
> 3. **Omnivorous SAR Channel Normalization:**  
>    In `postprocess.py` and `detector.py`, single-channel 2D arrays (`H, W`) and 3D arrays (`H, W, 1`) must pass through `ensure_sar_channels()` to safely adapt into dual-pol arrays (`H, W, 2`) without dimension mismatch errors.
>
> 4. **Anisotropic Seeding Coupling:**  
>    The `principal_axis_deg` and `elongation_ratio` computed by `detection/postprocess.py` are directly fed into `drift/backward_ensemble.py` to seed particles along the physical discharge heading. Ensure these fields are never omitted from `slick_detection.geojson`.
