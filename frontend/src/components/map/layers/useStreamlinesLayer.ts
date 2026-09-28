import { useEffect, useMemo } from 'react';
import maplibregl from 'maplibre-gl';
import { DriftRun } from '../../../types';
import { useOilTraceStore } from '../../../store/useOilTraceStore';

export function useStreamlinesLayer(
  map: maplibregl.Map | null,
  mapLoaded: boolean,
  driftRun: DriftRun | null,
  isVisible: boolean
) {
  const playbackTimeHours = useOilTraceStore((s) => s.playbackTimeHours);
  const detection = useOilTraceStore((s) => s.detection);

  // 1. Static Setup: Full Ensemble Dispersion Fan, Lagrangian Ribbon, and Layers
  useEffect(() => {
    if (!map || !mapLoaded || !driftRun?.members?.length) return;

    const fanSourceId = 'ensemble-fan-source';
    const ribbonSourceId = 'advection-ribbon-source';
    const streamSourceId = 'streamlines-source';
    const headsSourceId = 'particle-heads-source';
    const beaconSourceId = 'discharge-beacon-source';

    // A. Full Stochastic Ensemble Fan (All 25 member trajectories showing complete dispersion corridor)
    const fanFeatures: any[] = [];
    const ribbonCoords: [number, number][] = [];
    const medianIdx = Math.floor(driftRun.members.length / 2);

    driftRun.members.forEach((m, idx) => {
      const fullCoords = m.backward_track.map((pt) => [pt.lon, pt.lat] as [number, number]);
      if (fullCoords.length < 2) return;

      fanFeatures.push({
        type: 'Feature',
        properties: { member_id: m.member_id, windage: m.windage_coefficient },
        geometry: { type: 'LineString', coordinates: fullCoords },
      });

      if (idx === medianIdx) {
        ribbonCoords.push(...fullCoords);
      }
    });

    if (!map.getSource(fanSourceId)) {
      map.addSource(fanSourceId, {
        type: 'geojson',
        data: { type: 'FeatureCollection', features: fanFeatures },
      });

      map.addLayer({
        id: 'ensemble-fan-lines',
        type: 'line',
        source: fanSourceId,
        paint: {
          'line-color': '#0284C7',
          'line-width': 1.2,
          'line-opacity': 0.22,
          'line-dasharray': [3, 2],
        },
      });
    } else {
      (map.getSource(fanSourceId) as maplibregl.GeoJSONSource).setData({
        type: 'FeatureCollection',
        features: fanFeatures,
      });
    }

    // B. Central Lagrangian Advection Ribbon (Dominant Hydrodynamic Current Streamline)
    const ribbonGeoJson = {
      type: 'FeatureCollection' as const,
      features: ribbonCoords.length >= 2 ? [
        {
          type: 'Feature' as const,
          properties: { label: 'Lagrangian Hydrodynamic Advection Streamline' },
          geometry: { type: 'LineString' as const, coordinates: ribbonCoords },
        },
      ] : [],
    };

    if (!map.getSource(ribbonSourceId)) {
      map.addSource(ribbonSourceId, {
        type: 'geojson',
        data: ribbonGeoJson,
      });

      map.addLayer({
        id: 'advection-ribbon-glow',
        type: 'line',
        source: ribbonSourceId,
        paint: {
          'line-color': '#06B6D4',
          'line-width': 5.0,
          'line-opacity': 0.35,
          'line-blur': 2.5,
        },
      });

      map.addLayer({
        id: 'advection-ribbon-line',
        type: 'line',
        source: ribbonSourceId,
        paint: {
          'line-color': '#38BDF8',
          'line-width': 2.2,
          'line-dasharray': [4, 2],
          'line-opacity': 0.85,
        },
      });
    } else {
      (map.getSource(ribbonSourceId) as maplibregl.GeoJSONSource).setData(ribbonGeoJson);
    }

    // C. Dynamic Active Streamlines (Illuminated trails up to current time)
    if (!map.getSource(streamSourceId)) {
      map.addSource(streamSourceId, {
        type: 'geojson',
        data: { type: 'FeatureCollection', features: [] },
      });

      map.addLayer({
        id: 'streamlines-line',
        type: 'line',
        source: streamSourceId,
        paint: {
          'line-color': '#2DD4BF',
          'line-width': 1.8,
          'line-opacity': 0.85,
        },
      });
    }

    // D. Dynamic Droplet Heads (Glowing particles with turbulent dispersion)
    if (!map.getSource(headsSourceId)) {
      map.addSource(headsSourceId, {
        type: 'geojson',
        data: { type: 'FeatureCollection', features: [] },
      });

      map.addLayer({
        id: 'particle-heads-glow',
        type: 'circle',
        source: headsSourceId,
        paint: {
          'circle-radius': 8,
          'circle-color': ['coalesce', ['get', 'color'], '#2DD4BF'],
          'circle-opacity': 0.55,
        },
      });

      map.addLayer({
        id: 'particle-heads-core',
        type: 'circle',
        source: headsSourceId,
        paint: {
          'circle-radius': 3.5,
          'circle-color': '#FFFFFF',
          'circle-stroke-width': 1.6,
          'circle-stroke-color': ['coalesce', ['get', 'strokeColor'], '#0F766E'],
        },
      });
    }

    // E. Discharge Origin Beacon (Pulsing release beacon at estimated onset position)
    let originPoint: [number, number] = ribbonCoords.length > 0 ? ribbonCoords[0] : [0, 0];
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
        originPoint = [Number(cx.toFixed(5)), Number(cy.toFixed(5))];
      }
    }
    if (!map.getSource(beaconSourceId)) {
      map.addSource(beaconSourceId, {
        type: 'geojson',
        data: {
          type: 'FeatureCollection',
          features: [
            {
              type: 'Feature',
              properties: { label: 'Discharge Origin' },
              geometry: { type: 'Point', coordinates: originPoint },
            },
          ],
        },
      });

      map.addLayer({
        id: 'discharge-beacon-ping',
        type: 'circle',
        source: beaconSourceId,
        paint: {
          'circle-radius': 18,
          'circle-color': '#F59E0B',
          'circle-opacity': 0.35,
          'circle-stroke-width': 2,
          'circle-stroke-color': '#F59E0B',
        },
      });

      map.addLayer({
        id: 'discharge-beacon-core',
        type: 'circle',
        source: beaconSourceId,
        paint: {
          'circle-radius': 4.5,
          'circle-color': '#FFFFFF',
          'circle-stroke-width': 2,
          'circle-stroke-color': '#F59E0B',
        },
      });
    } else {
      (map.getSource(beaconSourceId) as maplibregl.GeoJSONSource).setData({
        type: 'FeatureCollection',
        features: [
          {
            type: 'Feature',
            properties: { label: 'Discharge Origin' },
            geometry: { type: 'Point', coordinates: originPoint },
          },
        ],
      });
    }

    // Toggle visibility
    [
      'ensemble-fan-lines',
      'advection-ribbon-glow',
      'advection-ribbon-line',
      'streamlines-line',
      'particle-heads-glow',
      'particle-heads-core',
      'discharge-beacon-ping',
      'discharge-beacon-core',
    ].forEach((layerId) => {
      if (map.getLayer(layerId)) {
        map.setLayoutProperty(layerId, 'visibility', isVisible ? 'visible' : 'none');
      }
    });
  }, [map, mapLoaded, driftRun, isVisible]);

  // Memoize forward-chronological tracks for all ensemble members once per driftRun
  const cachedMemberTracks = useMemo(() => {
    if (!driftRun?.members?.length) return [];
    return driftRun.members
      .map((m) => {
        const rawCoords = m.backward_track.map((pt) => [pt.lon, pt.lat] as [number, number]);
        const timestamps = m.backward_track.map((pt) => new Date(pt.t).getTime());
        if (rawCoords.length < 2) return null;
        return {
          member_id: m.member_id,
          windage_coefficient: m.windage_coefficient,
          fullCoords: rawCoords,
          timestamps,
        };
      })
      .filter(Boolean) as {
        member_id: number | string;
        windage_coefficient: number;
        fullCoords: [number, number][];
        timestamps: number[];
      }[];
  }, [driftRun]);

  // 2. High-performance Scrubber Animation (Physical chronological forward advection: Origin -> Slick)
  useEffect(() => {
    if (!map || !mapLoaded || !cachedMemberTracks.length || !isVisible) return;

    const streamSource = map.getSource('streamlines-source') as maplibregl.GeoJSONSource | undefined;
    const headsSource = map.getSource('particle-heads-source') as maplibregl.GeoJSONSource | undefined;
    if (!streamSource || !headsSource) return;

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

    const detMs = detection?.detected_at ? new Date(detection.detected_at).getTime() : NaN;
    const rawTargetMs = !isNaN(detMs) ? detMs + playbackTimeHours * 3600 * 1000 : null;
    const targetTimeMs = rawTargetMs !== null ? Math.max(detMs - onsetHours * 3600 * 1000, rawTargetMs) : null;

    const streamFeatures: any[] = [];
    const headFeatures: any[] = [];

    cachedMemberTracks.forEach((m, idx) => {
      const fullCoords = m.fullCoords;
      const timestamps = m.timestamps;
      const nPts = fullCoords.length;

      const tau = Math.max(0.0, Math.min(1.0, (playbackTimeHours + onsetHours) / onsetHours));
      const exactIndex = (nPts - 1) * tau;
      const timeFraction = tau;

      // Publication-grade Catmull-Rom cubic spline interpolation for C1-continuous advection
      const i1 = Math.floor(exactIndex);
      const i2 = Math.min(nPts - 1, i1 + 1);
      const i0 = Math.max(0, i1 - 1);
      const i3 = Math.min(nPts - 1, i2 + 1);
      const t = exactIndex - i1;
      const t2 = t * t;
      const t3 = t2 * t;

      const p0 = fullCoords[i0];
      const p1 = fullCoords[i1];
      const p2 = fullCoords[i2];
      const p3 = fullCoords[i3];

      const currentLon = 0.5 * (
        (2 * p1[0]) +
        (-p0[0] + p2[0]) * t +
        (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * t2 +
        (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * t3
      );
      const currentLat = 0.5 * (
        (2 * p1[1]) +
        (-p0[1] + p2[1]) * t +
        (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * t2 +
        (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * t3
      );

      // Dynamic chemical phase coloring:
      // Fresh release: Cyan/Sky Blue (#38BDF8) -> Emulsifying: Teal (#2DD4BF) -> Mousse: Amber/Ochre (#F59E0B)
      const headColor = timeFraction < 0.25 ? '#38BDF8' : (timeFraction < 0.65 ? '#2DD4BF' : '#F59E0B');
      const strokeColor = timeFraction < 0.25 ? '#0284C7' : (timeFraction < 0.65 ? '#0F766E' : '#B45309');

      // Particle leading droplet head
      headFeatures.push({
        type: 'Feature',
        properties: { id: idx, isCore: true, color: headColor, strokeColor: strokeColor },
        geometry: { type: 'Point', coordinates: [currentLon, currentLat] },
      });

      // Spatio-temporal turbulent plume dispersion expanding from release point toward detection horizon
      if (timeFraction > 0.04) {
        const dispersionRadius = 0.0085 * Math.sqrt(timeFraction);
        const angle1 = (idx * 1.37) % (Math.PI * 2);
        const angle2 = (idx * 2.89 + 1.2) % (Math.PI * 2);
        headFeatures.push({
          type: 'Feature',
          properties: { id: `${idx}-disp1`, isCore: false },
          geometry: {
            type: 'Point',
            coordinates: [
              currentLon + Math.cos(angle1) * dispersionRadius,
              currentLat + Math.sin(angle1) * dispersionRadius,
            ],
          },
        });
        headFeatures.push({
          type: 'Feature',
          properties: { id: `${idx}-disp2`, isCore: false },
          geometry: {
            type: 'Point',
            coordinates: [
              currentLon + Math.cos(angle2) * dispersionRadius * 0.75,
              currentLat + Math.sin(angle2) * dispersionRadius * 0.75,
            ],
          },
        });
      }

      // Advection trail from origin up to current scrubbed position
      const originPath = fullCoords.slice(0, i1 + 1);
      const trail = [...originPath, [currentLon, currentLat]];

      streamFeatures.push({
        type: 'Feature',
        properties: { member_id: m.member_id, windage: m.windage_coefficient },
        geometry: { type: 'LineString', coordinates: trail.length >= 2 ? trail : [trail[0], trail[0]] },
      });
    });

    const animId = requestAnimationFrame(() => {
      streamSource.setData({
        type: 'FeatureCollection',
        features: streamFeatures,
      });

      headsSource.setData({
        type: 'FeatureCollection',
        features: headFeatures,
      });

      // Pulse the discharge origin beacon when near onset window
      if (map.getLayer('discharge-beacon-ping')) {
        const nearOnset = Math.abs(playbackTimeHours - (-onsetHours)) <= 2.5;
        const onsetProximity = Math.max(0.1, 1.0 - Math.abs(playbackTimeHours - (-onsetHours)) / 5.0);
        map.setPaintProperty('discharge-beacon-ping', 'circle-radius', nearOnset ? 14 + onsetProximity * 12 : 10);
        map.setPaintProperty('discharge-beacon-ping', 'circle-opacity', nearOnset ? 0.2 + onsetProximity * 0.35 : 0.1);
      }
    });

    return () => {
      cancelAnimationFrame(animId);
    };
  }, [map, mapLoaded, cachedMemberTracks, playbackTimeHours, isVisible, driftRun, detection]);
}
