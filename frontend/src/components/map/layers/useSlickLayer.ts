import { useEffect } from 'react';
import maplibregl from 'maplibre-gl';
import { DriftRun, SlickDetection } from '../../../types';
import { useOilTraceStore } from '../../../store/useOilTraceStore';

export function useSlickLayer(
  map: maplibregl.Map | null,
  mapLoaded: boolean,
  detection: SlickDetection | null,
  driftRun: DriftRun | null,
  isVisible: boolean
) {
  const playbackTimeHours = useOilTraceStore((s) => s.playbackTimeHours);
  useEffect(() => {
    if (!map || !mapLoaded) return;

    const slickSourceId = 'slick-source';
    const centroidSourceId = 'slick-centroid-source';
    const axisSourceId = 'slick-axis-source';
    const bandsSourceId = 'slick-bands-source';

    if (!detection) {
      if (map.getSource(slickSourceId)) {
        (map.getSource(slickSourceId) as maplibregl.GeoJSONSource).setData({
          type: 'FeatureCollection',
          features: [],
        });
      }
      if (map.getSource(centroidSourceId)) {
        (map.getSource(centroidSourceId) as maplibregl.GeoJSONSource).setData({
          type: 'FeatureCollection',
          features: [],
        });
      }
      if (map.getSource(axisSourceId)) {
        (map.getSource(axisSourceId) as maplibregl.GeoJSONSource).setData({
          type: 'FeatureCollection',
          features: [],
        });
      }
      if (map.getSource(bandsSourceId)) {
        (map.getSource(bandsSourceId) as maplibregl.GeoJSONSource).setData({
          type: 'FeatureCollection',
          features: [],
        });
      }
      return;
    }

    const hasSlick = (detection.area_km2 || 0) > 0 && Array.isArray(detection.geometry?.coordinates) && detection.geometry.coordinates.length > 0;
    if (!hasSlick) {
      if (map.getSource(slickSourceId)) {
        (map.getSource(slickSourceId) as maplibregl.GeoJSONSource).setData({
          type: 'FeatureCollection',
          features: [],
        });
      }
      if (map.getSource(centroidSourceId)) {
        (map.getSource(centroidSourceId) as maplibregl.GeoJSONSource).setData({
          type: 'FeatureCollection',
          features: [],
        });
      }
      if (map.getSource(axisSourceId)) {
        (map.getSource(axisSourceId) as maplibregl.GeoJSONSource).setData({
          type: 'FeatureCollection',
          features: [],
        });
      }
      if (map.getSource(bandsSourceId)) {
        (map.getSource(bandsSourceId) as maplibregl.GeoJSONSource).setData({
          type: 'FeatureCollection',
          features: [],
        });
      }
      return;
    }

    // 1. Calculate spatiotemporal advection translation and Fay spreading shrinkage
    // Detection horizon is 0.0h; negative values (-1h to -48h) scrub backward in time.
    let dLon = 0;
    let dLat = 0;
    let scale = 1.0;
    let opacityMultiplier = 1.0;
    let effectiveArea = detection.area_km2;

    let onsetHours = 20.0;
    if (driftRun?.origin_zone?.estimated_onset_time && detection?.detected_at) {
      const onsetMs = new Date(driftRun.origin_zone.estimated_onset_time).getTime();
      const detMs = new Date(detection.detected_at).getTime();
      if (!isNaN(onsetMs) && !isNaN(detMs) && detMs > onsetMs) {
        const diffHours = (detMs - onsetMs) / (3600 * 1000);
        if (diffHours >= 1.0 && diffHours <= 48.0) {
          onsetHours = Math.round(diffHours * 10) / 10;
        }
      }
    }

    // Compute exact origin cone hotspot centroid (p50 Bayesian hotspot)
    const c0 = detection.centroid;
    let originCentroid: [number, number] = [c0[0] - 0.25, c0[1] - 0.15];
    if (driftRun?.origin_zone?.p50) {
      const p50Geom = driftRun.origin_zone.p50 as any;
      const allPoints: [number, number][] = [];
      if (p50Geom?.type === 'MultiPolygon' && Array.isArray(p50Geom.coordinates)) {
        for (const poly of p50Geom.coordinates) {
          if (Array.isArray(poly) && Array.isArray(poly[0])) {
            for (const pt of poly[0]) {
              if (Array.isArray(pt) && typeof pt[0] === 'number' && !isNaN(pt[0])) {
                allPoints.push([pt[0], pt[1]]);
              }
            }
          }
        }
      } else if (Array.isArray(p50Geom?.coordinates) && Array.isArray(p50Geom.coordinates[0])) {
        for (const pt of p50Geom.coordinates[0]) {
          if (Array.isArray(pt) && typeof pt[0] === 'number' && !isNaN(pt[0])) {
            allPoints.push([pt[0], pt[1]]);
          }
        }
      }
      if (allPoints.length > 1) {
        const cx = allPoints.reduce((s: number, p: [number, number]) => s + p[0], 0) / allPoints.length;
        const cy = allPoints.reduce((s: number, p: [number, number]) => s + p[1], 0) / allPoints.length;
        originCentroid = [Number(cx.toFixed(5)), Number(cy.toFixed(5))];
      }
    }

    if (playbackTimeHours < -0.01) {
      // Progress fraction: 0.0 at T <= -onsetHours (discharge origin), 1.0 at T = 0.0h (detection horizon)
      const tau = Math.max(0.0, Math.min(1.0, (playbackTimeHours + onsetHours) / onsetHours));

      if (tau <= 0.0001) {
        // At or before discharge window: slick is strictly anchored at origin cone hotspot
        dLon = originCentroid[0] - c0[0];
        dLat = originCentroid[1] - c0[1];
      } else if (tau >= 0.9999) {
        dLon = 0;
        dLat = 0;
      } else {
        // Intermediate advection: follow hydrodynamic curvature of ensemble trajectories
        let ux = tau;
        let uy = tau;

        if (driftRun?.members?.length) {
          let sumX = 0;
          let sumY = 0;
          let sumX0 = 0;
          let sumY0 = 0;
          let sumX1 = 0;
          let sumY1 = 0;
          let validCount = 0;

          driftRun.members.forEach((m) => {
            const track = m.backward_track;
            if (!track || track.length < 2) return;
            const n = track.length;
            const idx = (n - 1) * tau;
            const i0 = Math.floor(idx);
            const i1 = Math.min(n - 1, i0 + 1);
            const f = idx - i0;

            sumX += track[i0].lon + f * (track[i1].lon - track[i0].lon);
            sumY += track[i0].lat + f * (track[i1].lat - track[i0].lat);
            sumX0 += track[0].lon;
            sumY0 += track[0].lat;
            sumX1 += track[n - 1].lon;
            sumY1 += track[n - 1].lat;
            validCount += 1;
          });

          if (validCount > 0) {
            const spanX = (sumX1 - sumX0) / validCount;
            const spanY = (sumY1 - sumY0) / validCount;
            if (Math.abs(spanX) > 1e-5) {
              ux = Math.max(0.0, Math.min(1.0, ((sumX - sumX0) / validCount) / spanX));
            }
            if (Math.abs(spanY) > 1e-5) {
              uy = Math.max(0.0, Math.min(1.0, ((sumY - sumY0) / validCount) / spanY));
            }
          }
        }

        const curLon = originCentroid[0] + ux * (c0[0] - originCentroid[0]);
        const curLat = originCentroid[1] + uy * (c0[1] - originCentroid[1]);
        dLon = curLon - c0[0];
        dLat = curLat - c0[1];
      }

      // Fay spreading shrinkage looking backwards in time
      if (playbackTimeHours <= -onsetHours) {
        // Point release / nascent slick at vessel manifold
        scale = 0.18;
        opacityMultiplier = 0.25;
        effectiveArea = Math.max(0.2, detection.area_km2 * 0.05);
      } else {
        const hoursSinceDischarge = playbackTimeHours + onsetHours;
        const timeFracSinceDischarge = Math.max(0.05, Math.min(1.0, hoursSinceDischarge / onsetHours));
        scale = 0.25 + 0.75 * Math.pow(timeFracSinceDischarge, 0.375);
        opacityMultiplier = Math.min(1.0, 0.25 + timeFracSinceDischarge * 0.75);
        effectiveArea = detection.area_km2 * Math.pow(timeFracSinceDischarge, 0.75);
      }
    }

    // 2. Transform slick polygon coordinates
    const curCentroid: [number, number] = [
      Number((c0[0] + dLon).toFixed(5)),
      Number((c0[1] + dLat).toFixed(5)),
    ];

    const transformRing = (ring: number[][]) => {
      if (!Array.isArray(ring) || ring.length === 0) return ring;
      const isClosed =
        ring.length >= 4 &&
        ring[0][0] === ring[ring.length - 1][0] &&
        ring[0][1] === ring[ring.length - 1][1];
      const pts = ring.map(([lon, lat], idx) => {
        const dX = lon - c0[0];
        const dY = lat - c0[1];
        const angle = Math.atan2(dY, dX);
        // Organic viscous-gravitational fingering relaxes backwards towards point release
        const fingerPerturbation = 1.0 + 0.07 * Math.sin(4.0 * angle + idx * 0.3) * (scale > 0.3 ? scale : 0.3);
        return [
          Number((curCentroid[0] + dX * scale * fingerPerturbation).toFixed(5)),
          Number((curCentroid[1] + dY * scale * fingerPerturbation).toFixed(5)),
        ];
      });
      if (isClosed && pts.length > 0) {
        pts[pts.length - 1] = [pts[0][0], pts[0][1]];
      }
      return pts;
    };

    const transformGeometry = (geom: any) => {
      if (!geom) return null;
      if (geom.type === 'Polygon' && Array.isArray(geom.coordinates)) {
        return {
          type: 'Polygon',
          coordinates: (geom.coordinates as number[][][]).map(transformRing),
        };
      } else if (geom.type === 'MultiPolygon' && Array.isArray(geom.coordinates)) {
        return {
          type: 'MultiPolygon',
          coordinates: (geom.coordinates as number[][][][]).map((poly) => poly.map(transformRing)),
        };
      }
      return geom;
    };

    const transformedGeometry: any = transformGeometry(detection.geometry) || detection.geometry;

    const isSimulated = Math.abs(playbackTimeHours) > 0.01;
    const slickGeoJson = {
      type: 'Feature' as const,
      properties: {
        name: isSimulated
          ? `Advected Oil Slick (T ${playbackTimeHours.toFixed(1)}h)`
          : 'Observed SAR Oil Slick',
        area: `${effectiveArea.toFixed(2)} km²`,
        confidence: `${(detection.oil_confidence * 100).toFixed(1)}%`,
        status: isSimulated ? 'Hindcast Advection State' : 'SAR Observation Horizon',
      },
      geometry: transformedGeometry,
    };

    // Multi-Level Confidence Boundary Bands (p50 outer sheen, p75 transition, p90 dense core)
    const bandFeatures: any[] = [];
    if (detection.confidence_bands) {
      if (detection.confidence_bands.p50) {
        const g50 = transformGeometry(detection.confidence_bands.p50);
        if (g50) bandFeatures.push({ type: 'Feature', properties: { band: 'p50', label: 'Sheen Boundary (P ≥ 0.50)' }, geometry: g50 });
      }
      if (detection.confidence_bands.p75) {
        const g75 = transformGeometry(detection.confidence_bands.p75);
        if (g75) bandFeatures.push({ type: 'Feature', properties: { band: 'p75', label: 'Transition Body (P ≥ 0.75)' }, geometry: g75 });
      }
      if (detection.confidence_bands.p90) {
        const g90 = transformGeometry(detection.confidence_bands.p90);
        if (g90) bandFeatures.push({ type: 'Feature', properties: { band: 'p90', label: 'Core Emulsion (P ≥ 0.90)' }, geometry: g90 });
      }
    }

    const bandsGeoJson = {
      type: 'FeatureCollection' as const,
      features: bandFeatures,
    };

    const centroidGeoJson = {
      type: 'Feature' as const,
      properties: {
        name: `Slick Centroid (${curCentroid[0].toFixed(3)}°E, ${curCentroid[1].toFixed(3)}°N)`,
      },
      geometry: {
        type: 'Point' as const,
        coordinates: curCentroid,
      },
    };

    // 3. Multi-Level Confidence Bands Layers
    if (map.getSource(bandsSourceId)) {
      (map.getSource(bandsSourceId) as maplibregl.GeoJSONSource).setData(bandsGeoJson);
    } else {
      map.addSource(bandsSourceId, { type: 'geojson', data: bandsGeoJson });

      map.addLayer({
        id: 'slick-band-fill',
        type: 'fill',
        source: bandsSourceId,
        paint: {
          'fill-color': [
            'match',
            ['get', 'band'],
            'p90', '#DC2626',
            'p75', '#F59E0B',
            '#0284c7',
          ],
          'fill-opacity': 0.25,
        },
      });

      map.addLayer({
        id: 'slick-band-line',
        type: 'line',
        source: bandsSourceId,
        paint: {
          'line-color': [
            'match',
            ['get', 'band'],
            'p90', '#EF4444',
            'p75', '#F59E0B',
            '#38BDF8',
          ],
          'line-width': [
            'match',
            ['get', 'band'],
            'p90', 1.8,
            'p75', 1.3,
            0.8,
          ],
          'line-dasharray': [3, 2],
          'line-opacity': 0.75,
        },
      });
    }

    if (map.getLayer('slick-band-fill')) {
      map.setPaintProperty('slick-band-fill', 'fill-opacity', 0.25 * opacityMultiplier);
    }
    if (map.getLayer('slick-band-line')) {
      map.setPaintProperty('slick-band-line', 'line-opacity', 0.75 * opacityMultiplier);
    }

    // 4. Slick Primary Polygon Layers
    if (map.getSource(slickSourceId)) {
      (map.getSource(slickSourceId) as maplibregl.GeoJSONSource).setData(slickGeoJson);
    } else {
      map.addSource(slickSourceId, { type: 'geojson', data: slickGeoJson });

      map.addLayer({
        id: 'slick-glow',
        type: 'fill',
        source: slickSourceId,
        paint: {
          'fill-color': '#0284c7',
          'fill-opacity': 0.25,
        },
      });

      map.addLayer({
        id: 'slick-fill',
        type: 'fill',
        source: slickSourceId,
        paint: {
          'fill-color': '#2DD4BF',
          'fill-opacity': 0.55,
        },
      });

      map.addLayer({
        id: 'slick-core',
        type: 'line',
        source: slickSourceId,
        paint: {
          'line-color': '#F59E0B',
          'line-width': 1.8,
          'line-opacity': 0.75,
        },
      });

      map.addLayer({
        id: 'slick-line',
        type: 'line',
        source: slickSourceId,
        paint: {
          'line-color': '#2DD4BF',
          'line-width': 3,
        },
      });
    }

    // Dynamic Opacity Modulation based on spill onset
    if (map.getLayer('slick-fill')) {
      map.setPaintProperty('slick-fill', 'fill-opacity', 0.55 * opacityMultiplier);
    }
    if (map.getLayer('slick-glow')) {
      map.setPaintProperty('slick-glow', 'fill-opacity', 0.25 * opacityMultiplier);
    }
    if (map.getLayer('slick-line')) {
      map.setPaintProperty('slick-line', 'line-opacity', 1.0 * opacityMultiplier);
    }
    if (map.getLayer('slick-core')) {
      map.setPaintProperty('slick-core', 'line-opacity', 0.75 * opacityMultiplier);
    }

    // 4. Centroid Marker Layers
    if (map.getSource(centroidSourceId)) {
      (map.getSource(centroidSourceId) as maplibregl.GeoJSONSource).setData(centroidGeoJson);
    } else {
      map.addSource(centroidSourceId, { type: 'geojson', data: centroidGeoJson });

      map.addLayer({
        id: 'slick-centroid-pulse',
        type: 'circle',
        source: centroidSourceId,
        paint: {
          'circle-radius': 14,
          'circle-color': '#2DD4BF',
          'circle-opacity': 0.2,
          'circle-stroke-width': 1.5,
          'circle-stroke-color': '#2DD4BF',
        },
      });

      map.addLayer({
        id: 'slick-centroid-core',
        type: 'circle',
        source: centroidSourceId,
        paint: {
          'circle-radius': 4,
          'circle-color': '#FFFFFF',
          'circle-stroke-width': 2,
          'circle-stroke-color': '#060B11',
        },
      });
    }

    // 5. Principal Elongation Axis Vector (Seed for OpenDrift Anisotropic Diffusion)
    const principalHeading = detection.principal_axis_deg ?? 104.7;
    const headingRad = (principalHeading * Math.PI) / 180.0;
    const axisSpanDeg = 0.012 * scale;
    const dx = axisSpanDeg * Math.sin(headingRad);
    const dy = axisSpanDeg * Math.cos(headingRad);
    const axisGeoJson = {
      type: 'Feature' as const,
      properties: {
        name: `Principal Axis (${principalHeading.toFixed(1)}° True)`,
      },
      geometry: {
        type: 'LineString' as const,
        coordinates: [
          [Number((curCentroid[0] - dx).toFixed(5)), Number((curCentroid[1] - dy).toFixed(5))],
          [Number((curCentroid[0] + dx).toFixed(5)), Number((curCentroid[1] + dy).toFixed(5))],
        ],
      },
    };

    if (map.getSource(axisSourceId)) {
      (map.getSource(axisSourceId) as maplibregl.GeoJSONSource).setData(axisGeoJson);
    } else {
      map.addSource(axisSourceId, { type: 'geojson', data: axisGeoJson });

      map.addLayer({
        id: 'slick-axis-line',
        type: 'line',
        source: axisSourceId,
        paint: {
          'line-color': '#F59E0B',
          'line-width': 1.8,
          'line-dasharray': [3, 2],
          'line-opacity': 0.85,
        },
      });
    }

    if (map.getLayer('slick-centroid-pulse')) {
      map.setPaintProperty('slick-centroid-pulse', 'circle-opacity', 0.2 * opacityMultiplier);
    }
    if (map.getLayer('slick-centroid-core')) {
      map.setPaintProperty('slick-centroid-core', 'circle-opacity', 1.0 * opacityMultiplier);
    }
    if (map.getLayer('slick-axis-line')) {
      map.setPaintProperty('slick-axis-line', 'line-opacity', 0.85 * opacityMultiplier);
    }

    // Toggle visibility
    const slickLayers = [
      'slick-band-fill',
      'slick-band-line',
      'slick-glow',
      'slick-fill',
      'slick-core',
      'slick-line',
      'slick-axis-line',
      'slick-centroid-pulse',
      'slick-centroid-core',
    ];
    slickLayers.forEach((layerId) => {
      if (map.getLayer(layerId)) {
        map.setLayoutProperty(layerId, 'visibility', isVisible && opacityMultiplier > 0 ? 'visible' : 'none');
      }
    });
  }, [map, mapLoaded, detection, driftRun, playbackTimeHours, isVisible]);
}
