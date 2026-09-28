# Feature: React Tactical HUD Cockpit & Visualizer

**Subsystem Directory:** `frontend/`  
**Primary Responsibilities:**
- Render military-grade tactical command center interface (`#060B11` deep background, `#2DD4BF` neon teal accents).
- High-performance MapLibre GL geospatial map stage with full-bleed cockpit layout and collapsible telemetry drawers.
- Living fluid streamlines rendered via 60fps HTML5 Canvas overlay (`useFluidParticleLayer.ts`).
- Physics telemetry inspector: Polar vector radar rose, Mackay 48h oil fate chart, and 3D Hinze droplet spectrum.
- Suspect attribution leaderboard with SHAP counterfactual decomposition, Bayesian factors, and Admiralty PDF export.
- State management via Zustand (`useOilTraceStore.ts`) supporting both benchmark ground-truth replay and live SSE pipeline runs.

---

## 1. Tactical Mode Presets & Map Layers

The HUD simplifies complex multi-layer views into 3 tactical presets (`MapControls.tsx`):
1. `🛰️ DETECTION MODE`:
   - Active Sentinel-1 SAR slick polygon with confidence bands (`p50`, `p75`, `p90`).
   - Exclusive Economic Zone (EEZ) boundaries and offshore platform markers.
2. `🌊 DRIFT & OCEAN MODE`:
   - Nested origin probability contours ($p50 \subset p75 \subset p90$) with multi-stop radial glow.
   - 25-member backward ensemble particle trajectories.
   - 60fps living Canvas fluid streamlines displaying surface current transport.
3. `🚢 ATTRIBUTION MODE`:
   - Origin probability envelope with pulsing sonar target reticle.
   - High-contrast candidate vessel tracks (Lead Suspect in vibrant teal/gold, secondary in muted amber).
   - AIS transponder gap segments marked in dashed red.
   - Ambient maritime fleet pings.

---

## 2. Key Component Topology

```
frontend/src/
├── components/
│   ├── AppShell.tsx            # Fluid map cockpit shell with '[' and ']' keyboard drawer shortcuts
│   ├── TacticalMap.tsx         # MapLibre GL map instance, layer lifecycle, and viewport control
│   ├── MapControls.tsx         # Tactical mode preset switch (Detection / Drift / Attribution)
│   ├── PhysicsInspector.tsx    # Radar rose compass, Mackay fate area chart, 3D droplet breakdown
│   ├── SuspectLeaderboard.tsx  # Ranked candidates, SHAP explanation drawer, PDF dossier export
│   └── SarTelemetryPanel.tsx   # SAR scene metadata, Bragg wind window gauge, lookalike diagnostic
├── hooks/
│   ├── useFluidParticleLayer.ts# HTML5 Canvas 60fps particle advection over MapLibre viewport
│   ├── useOriginConeLayer.ts   # Multi-stop glowing origin contours and sonar reticle
│   └── useSlickLayer.ts        # Organic slick boundary and subpixel confidence halos
└── store/
    └── useOilTraceStore.ts     # Central Zustand store (benchmark replay vs live SSE pipeline)
```

---

## 3. Critical Code "Gotchas" & Invariants (DO NOT REFACTOR)

> [!CAUTION]
> 1. **The Scenario Cache Trap:**  
>    `useOilTraceStore.ts` has two distinct modes: `'benchmark'` and `'live_pipeline'`. Benchmark mode reads cached scenarios from `/scenarios/{id}`, while Live Pipeline mode calls `/pipeline/run` and connects to `/pipeline/stream`. Never force live runs to read from the cached scenario dictionary.
>
> 2. **Coordinate Ordering (`[lon, lat]` vs `[lat, lon]`):**  
>    All GeoJSON features and MapLibre coordinates require `[longitude, latitude]`. Swapping to `[lat, lon]` will render slicks and vessels in the Indian Ocean interior or Antarctica.
>
> 3. **HTML5 Canvas Retina / High-DPI Scaling:**  
>    In `useFluidParticleLayer.ts`, canvas dimensions must be multiplied by `window.devicePixelRatio` with 2D context scaled accordingly:
>    ```ts
>    canvas.width = rect.width * dpr;
>    canvas.height = rect.height * dpr;
>    ctx.scale(dpr, dpr);
>    ```
>    Failing to do this causes blurry particle trails or coordinate misalignment on high-DPI displays.
>
> 4. **MapLibre WebGL Context Cleanup:**  
>    Always ensure `map.remove()` is called in the `useEffect` cleanup hook in `TacticalMap.tsx` to prevent WebGL context exhaustion during rapid component remounting.
