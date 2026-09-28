import { useEffect, useRef } from 'react';
import maplibregl from 'maplibre-gl';
import { LiveFleetVessel, Candidate } from '../../../types';

export function useLiveFleetLayer(
  map: maplibregl.Map | null,
  mapLoaded: boolean,
  liveFleet: LiveFleetVessel[],
  candidates: Candidate[],
  isVisible: boolean
) {
  const popupRef = useRef<maplibregl.Popup | null>(null);

  useEffect(() => {
    if (!map || !mapLoaded) return;

    const sourceId = 'live-fleet-source';
    const headingSourceId = 'live-fleet-heading-source';

    // Filter out vessels that are already rendered as attributed suspect candidates
    const suspectMmsis = new Set(candidates.map((c) => String(c.vessel_id)));
    const ambientFleet = liveFleet.filter((v) => !suspectMmsis.has(String(v.mmsi)));

    // Point features
    const pointFeatures = ambientFleet.map((v) => {
      const vType = (v.vessel_type || '').toLowerCase();
      let color = '#38BDF8'; // cyan default
      if (vType.includes('tanker') || vType === '80' || vType === '89') {
        color = '#F43F5E'; // rose for commercial tankers
      } else if (vType.includes('cargo') || vType === '70' || vType === '79') {
        color = '#60A5FA'; // blue for bulk / cargo
      } else if (vType.includes('tug') || vType.includes('pilot') || vType === '52') {
        color = '#34D399'; // emerald for port authority / tugs
      } else if (vType.includes('fish') || vType === '30') {
        color = '#FBBF24'; // amber for fishing vessels
      }

      return {
        type: 'Feature' as const,
        properties: {
          mmsi: v.mmsi,
          ship_name: v.ship_name || `MMSI ${v.mmsi}`,
          sog: v.sog,
          cog: v.cog,
          vessel_type: v.vessel_type || 'Commercial Vessel',
          color,
          timestamp: v.timestamp,
        },
        geometry: {
          type: 'Point' as const,
          coordinates: [v.lon, v.lat],
        },
      };
    });

    // Heading vector features (0.04 deg length along COG)
    const headingFeatures = ambientFleet
      .filter((v) => v.sog > 0.5)
      .map((v) => {
        const rad = ((v.cog || 0) * Math.PI) / 180;
        const len = 0.035;
        const endLon = v.lon + len * Math.sin(rad);
        const endLat = v.lat + len * Math.cos(rad);
        return {
          type: 'Feature' as const,
          properties: { mmsi: v.mmsi },
          geometry: {
            type: 'LineString' as const,
            coordinates: [
              [v.lon, v.lat],
              [endLon, endLat],
            ],
          },
        };
      });

    const fleetGeoJson: any = { type: 'FeatureCollection', features: pointFeatures };
    const headingGeoJson: any = { type: 'FeatureCollection', features: headingFeatures };

    // 1. Manage Fleet Points Source & Layers
    if (map.getSource(sourceId)) {
      (map.getSource(sourceId) as maplibregl.GeoJSONSource).setData(fleetGeoJson);
    } else {
      map.addSource(sourceId, { type: 'geojson', data: fleetGeoJson });

      // Outer radar pulse glow
      map.addLayer({
        id: 'live-fleet-radar-glow',
        type: 'circle',
        source: sourceId,
        paint: {
          'circle-radius': 8,
          'circle-color': ['get', 'color'],
          'circle-opacity': 0.18,
        },
      });

      // Core vessel blip
      map.addLayer({
        id: 'live-fleet-points',
        type: 'circle',
        source: sourceId,
        paint: {
          'circle-radius': 4.5,
          'circle-color': ['get', 'color'],
          'circle-stroke-width': 1.2,
          'circle-stroke-color': '#060B11',
        },
      });

      // Vessel label (visible when zoomed in >= 8)
      map.addLayer({
        id: 'live-fleet-labels',
        type: 'symbol',
        source: sourceId,
        minzoom: 8.5,
        layout: {
          'text-field': ['get', 'ship_name'],
          'text-font': ['Open Sans Semibold', 'Arial Unicode MS Bold'],
          'text-size': 9,
          'text-offset': [0, 1.2],
          'text-anchor': 'top',
        },
        paint: {
          'text-color': '#94A3B8',
          'text-halo-color': '#060B11',
          'text-halo-width': 1.2,
        },
      });
    }

    // 2. Manage Heading Vectors Source & Layer
    if (map.getSource(headingSourceId)) {
      (map.getSource(headingSourceId) as maplibregl.GeoJSONSource).setData(headingGeoJson);
    } else {
      map.addSource(headingSourceId, { type: 'geojson', data: headingGeoJson });

      map.addLayer({
        id: 'live-fleet-heading-vectors',
        type: 'line',
        source: headingSourceId,
        paint: {
          'line-color': '#38BDF8',
          'line-width': 1.2,
          'line-opacity': 0.65,
        },
      });
    }

    // 3. Hover Interactions
    const handleMouseMove = (e: any) => {
      if (!e.features || e.features.length === 0) return;
      map.getCanvas().style.cursor = 'pointer';
      const props = e.features[0].properties || {};
      const coords = (e.features[0].geometry as any).coordinates;

      if (!popupRef.current) {
        popupRef.current = new maplibregl.Popup({
          closeButton: false,
          closeOnClick: false,
          offset: 10,
        });
      }

      const html = `
        <div style="background:#09121D; border:1px solid #1E2E42; color:#E2E8F0; padding:8px 10px; font-family:monospace; font-size:10px; border-radius:3px; box-shadow:0 6px 18px rgba(0,0,0,0.8); min-width:170px;">
          <div style="font-weight:bold; color:#38BDF8; font-size:11px; margin-bottom:3px; display:flex; justify-content:space-between; align-items:center;">
            <span>${props.ship_name}</span>
            <span style="font-size:8px; padding:1px 4px; background:rgba(45,212,191,0.15); border:1px solid rgba(45,212,191,0.4); color:#2DD4BF;">LIVE AIS</span>
          </div>
          <div style="display:flex; justify-content:space-between; margin-bottom:1.5px;"><span style="color:#64748B;">MMSI:</span><span>${props.mmsi}</span></div>
          <div style="display:flex; justify-content:space-between; margin-bottom:1.5px;"><span style="color:#64748B;">TYPE:</span><span>${props.vessel_type}</span></div>
          <div style="display:flex; justify-content:space-between; margin-bottom:1.5px;"><span style="color:#64748B;">SOG / COG:</span><span>${props.sog} kn / ${props.cog}°</span></div>
          <div style="display:flex; justify-content:space-between; margin-top:3px; padding-top:3px; border-top:1px solid #1E2E42; font-size:8.5px; color:#94A3B8;">
            <span>LAST SEEN:</span>
            <span>${(props.timestamp || '').replace('T', ' ').substring(0, 19)} UTC</span>
          </div>
        </div>
      `;

      popupRef.current.setLngLat(coords).setHTML(html).addTo(map);
    };

    const handleMouseLeave = () => {
      map.getCanvas().style.cursor = '';
      if (popupRef.current) {
        popupRef.current.remove();
        popupRef.current = null;
      }
    };

    map.on('mousemove', 'live-fleet-points', handleMouseMove);
    map.on('mouseleave', 'live-fleet-points', handleMouseLeave);

    // Toggle layer visibility
    [
      'live-fleet-radar-glow',
      'live-fleet-points',
      'live-fleet-labels',
      'live-fleet-heading-vectors',
    ].forEach((layerId) => {
      if (map.getLayer(layerId)) {
        map.setLayoutProperty(layerId, 'visibility', isVisible ? 'visible' : 'none');
      }
    });

    return () => {
      map.off('mousemove', 'live-fleet-points', handleMouseMove);
      map.off('mouseleave', 'live-fleet-points', handleMouseLeave);
      if (popupRef.current) {
        popupRef.current.remove();
        popupRef.current = null;
      }
    };
  }, [map, mapLoaded, liveFleet, candidates, isVisible]);
}
