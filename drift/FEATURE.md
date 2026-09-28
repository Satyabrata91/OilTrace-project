# Feature: Ocean Drift Forensics & Metocean Engine

**Subsystem Directory:** `drift/`  
**Primary Responsibilities:** 
- Invert oil spill age using Fay viscous spreading physics.
- Backward-in-time 25-member ensemble simulation via OpenDrift 1.14.11.
- Ingestion of CMEMS GLORYS12V1 ocean currents and ERA5 surface wind.
- Modeling scale-dependent Okubo turbulent diffusivity and Ekman Coriolis leeway deflection.
- Three-phase Mackay weathering kinetics (evaporation, mousse, dispersion) and 3D Hinze droplet rise.
- Forward confession simulation with discrete Fréchet and IoU shape matching.

---

## 1. Input & Output Data Contracts

### 1.1 Ingestion Contract (Consumes `slick_detection.geojson`)
```json
{
  "spill_id": "string",
  "detected_at": "ISO8601 UTC",
  "geometry": { "type": "Polygon", "coordinates": "[[[lon, lat], ...]]" },
  "centroid": [0.0, 0.0],
  "area_km2": 0.0,
  "elongation_ratio": 0.0,
  "oil_confidence": 0.0,
  "thickness_class": "sheen | thin | thick"
}
```

### 1.2 Output Contract (Produces `origin_ensemble.json`)
```json
{
  "spill_id": "string",
  "forcing": {
    "current_dataset": "cmems_mod_glo_phy_anfc_0.083deg_PT1H-m",
    "wind_dataset": "ERA5 reanalysis-era5-single-levels",
    "window_start": "ISO8601 UTC",
    "window_end": "ISO8601 UTC"
  },
  "ensemble_size": 25,
  "members_complete": 25,
  "members_dropped": 0,
  "members": [
    {
      "member_id": 0,
      "windage_coefficient": 0.032,
      "current_scale": 1.0,
      "backward_track": [
        { "lon": 71.61, "lat": 18.42, "t": "2026-08-25T03:45:00Z" }
      ]
    }
  ],
  "origin_zone": {
    "p50": { "type": "Polygon", "coordinates": "[[[lon, lat], ...]]" },
    "p75": { "type": "Polygon", "coordinates": "[[[lon, lat], ...]]" },
    "p90": { "type": "Polygon", "coordinates": "[[[lon, lat], ...]]" },
    "estimated_onset_time": "ISO8601 UTC",
    "estimated_onset_spread_hours": 3.5,
    "age_method": "fay_spreading_inversion"
  }
}
```

---

## 2. Mathematical & Oceanographic Physics Formulations

### 2.1 Fay Viscous-Gravity Age Inversion
$$t_{\text{age}} \approx C \cdot (A_{\text{slick}})^{2/3} \cdot \text{elongation}$$
- Surface thickness factors: `sheen` ($0.5\times$), `thin` ($0.8\times$), `thick` ($1.15\times$).
- Yields estimated onset timestamp ($t_0 - \Delta t$) with $\pm 3.5\text{h}$ confidence bounds.

### 2.2 Scale-Dependent Okubo (1971) Turbulent Diffusivity
$$K_h(\ell) = 1.03 \times 10^{-4} \cdot \ell^{1.15}\text{ m}^2/\text{s}$$
- Evaluated dynamically at each RK4 integration step using ensemble horizontal spread $\ell = \max(200\text{ m}, 2 \cdot \sigma_r)$.

### 2.3 Ekman Leeway Coriolis Turning
$$\theta_{\text{deflect}} = \text{sign}(\text{lat}) \cdot \max\left(8.0^\circ, 20.0^\circ \cdot \exp(-0.04 \cdot U_{10})\right)$$
- Northern Hemisphere: Clockwise deflection.
- Southern Hemisphere: Counter-clockwise deflection.

### 2.4 3D Hinze Droplet Rise Velocity & Wave Entrainment
$$w_r(d) = \frac{g d^2 (\rho_w - \rho_o)}{18 \mu_w}, \quad f_{\text{sub}} = \frac{w_*}{w_* + w_r}$$
- 5 droplet bins: $25\,\mu\text{m}, 50\,\mu\text{m}, 120\,\mu\text{m}, 300\,\mu\text{m}, 800\,\mu\text{m}$.
- Volume distribution follows Delvigne & Sweeney (1988): $V(d) \propto d^{0.70}$.

---

## 3. Critical Code "Gotchas" & Invariants (DO NOT REFACTOR)

> [!CAUTION]
> 1. **Windows `[WinError 32]` NetCDF Contention:**  
>    Never call `xarray.open_dataset()` or `netCDF4.Dataset()` directly without acquiring `GLOBAL_NETCDF_LOCK` from `drift/concurrency.py`. Multi-threaded FastAPI requests will crash if two threads open the same NetCDF file concurrently on Windows.
>
> 2. **KDE Probability Ordering ($p50 \subset p75 \subset p90$):**  
>    Contour extraction in `backward_ensemble.py` uses cumulative density thresholds. Because $p50$ represents the densest 50% core of particles, its area MUST be smaller than $p75$ and $p90$. Do NOT invert the sorting index.
>
> 3. **Trajectory Interpolation (PCHIP vs Spline):**  
>    Always use `drift/trajectory_interpolator.py` which uses Piecewise Cubic Hermite Interpolating Polynomials (PCHIP). Standard cubic splines suffer from Runge oscillations that create false paths crossing land barriers.
>
> 4. **Anisotropic Seeding Ellipse:**  
>    Particles are seeded according to the slick's principal axis and elongation ratio ($dx = u\sin\theta - v\cos\theta$, $dy = u\cos\theta + v\sin\theta$). Never replace this with an isotropic circular distribution, as directional spreading concentration encodes discharge heading.
