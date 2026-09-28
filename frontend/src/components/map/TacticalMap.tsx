import React, { useState, useCallback, useEffect } from 'react';
import { useOilTraceStore } from '../../store/useOilTraceStore';
import { useMapLibreInstance } from './useMapLibreInstance';
import { useMaritimeBoundariesLayer } from './layers/useMaritimeBoundariesLayer';
import { useSlickLayer } from './layers/useSlickLayer';
import { useOriginConeLayer } from './layers/useOriginConeLayer';
import { useStreamlinesLayer } from './layers/useStreamlinesLayer';
import { useVesselTracksLayer } from './layers/useVesselTracksLayer';
import { useLiveFleetLayer } from './layers/useLiveFleetLayer';
import { useMetoceanVectorsLayer } from './layers/useMetoceanVectorsLayer';
import { usePhysicsProbeLayer } from './layers/usePhysicsProbeLayer';
import { MetoceanVectorHUD } from './controls/MetoceanVectorHUD';
import { MapControls } from './controls/MapControls';
import { MapboxKeyModal } from './controls/MapboxKeyModal';
import { ActiveLayersState } from './types';

export const TacticalMap: React.FC = () => {
  const detection = useOilTraceStore((s) => s.detection);
  const driftRun = useOilTraceStore((s) => s.driftRun);
  const attribution = useOilTraceStore((s) => s.attribution);
  const selectedCandidateId = useOilTraceStore((s) => s.selectedCandidateId);
  const selectCandidate = useOilTraceStore((s) => s.selectCandidate);
  const fetchPhysics = useOilTraceStore((s) => s.fetchPhysics);
  const togglePhysicsInspector = useOilTraceStore((s) => s.togglePhysicsInspector);
  const activeMapTab = useOilTraceStore((s) => s.activeMapTab);
  const activeScenarioId = useOilTraceStore((s) => s.activeScenarioId);
  const availableScenarios = useOilTraceStore((s) => s.availableScenarios);
  const liveFleet = useOilTraceStore((s) => s.liveFleet);

  const tacticalMode = useOilTraceStore((s) => s.tacticalMode);
  const setTacticalMode = useOilTraceStore((s) => s.setTacticalMode);

  const {
    mapContainer,
    mapRef,
    mapLoaded,
    currentBasemap,
    switchBasemap,
    cursorCoords,
    mapboxToken,
    setMapboxToken,
  } = useMapLibreInstance();

  const [showKeyModal, setShowKeyModal] = useState<boolean>(false);
  const [showMetocean, setShowMetocean] = useState<boolean>(false);
  // Default to clean, decluttered Detection Mode (only slick + boundary, no layer collision)
  const [activeLayers, setActiveLayers] = useState<ActiveLayersState>({
    slick: true,
    cones: false,
    streamlines: false,
    vessels: false,
    routes: false,
    wind: false,
    eez: true,
  });

  const activeScenario = availableScenarios.find((s) => s.scenario_id === activeScenarioId);
  const activeRegionLabel = activeScenario?.region ? activeScenario.region.toUpperCase() : 'MARITIME AOI';

  // Synchronize Tactical Mode Presets with Map Layers
  useEffect(() => {
    if (tacticalMode === 'detection') {
      setActiveLayers({
        slick: true,
        cones: false,
        streamlines: false,
        vessels: false,
        routes: false,
        wind: false,
        eez: true,
      });
    } else if (tacticalMode === 'drift') {
      setActiveLayers({
        slick: true,
        cones: true,
        streamlines: true,
        vessels: false,
        routes: false,
        wind: false,
        eez: true,
      });
    } else if (tacticalMode === 'attribution') {
      setActiveLayers({
        slick: true,
        cones: true,
        streamlines: false,
        vessels: true,
        routes: true,
        wind: false,
        eez: true,
      });
    }
  }, [tacticalMode]);

  // Toggle active layer state and transition to custom mode if manually changed
  const handleToggleLayer = useCallback((key: keyof ActiveLayersState) => {
    setActiveLayers((prev) => {
      const next = { ...prev, [key]: !prev[key] };
      return next;
    });
    setTacticalMode('custom');
  }, [setTacticalMode]);

  // Synchronize Tab selection with layers
  useEffect(() => {
    if (activeMapTab === 'Ocean Currents' && !activeLayers.streamlines) {
      setActiveLayers((prev) => ({ ...prev, streamlines: true }));
    } else if (activeMapTab === 'Wind' && !activeLayers.wind) {
      setActiveLayers((prev) => ({ ...prev, wind: true }));
    } else if (activeMapTab === 'Vessel Traffic') {
      setActiveLayers((prev) => ({ ...prev, vessels: true, routes: true }));
    }
  }, [activeMapTab]);

  // Layer Controllers
  const map = mapRef.current;
  useMaritimeBoundariesLayer(map, mapLoaded, activeLayers.eez);
  useSlickLayer(map, mapLoaded, detection, driftRun, activeLayers.slick);
  useOriginConeLayer(map, mapLoaded, driftRun, detection, activeLayers.cones);
  useStreamlinesLayer(map, mapLoaded, driftRun, activeLayers.streamlines);
  useVesselTracksLayer(
    map,
    mapLoaded,
    attribution,
    detection,
    selectedCandidateId,
    selectCandidate,
    activeLayers.vessels,
    activeLayers.routes
  );
  useLiveFleetLayer(
    map,
    mapLoaded,
    liveFleet,
    attribution?.candidates || [],
    activeLayers.vessels
  );
  useMetoceanVectorsLayer(map, mapLoaded, detection, activeLayers.streamlines, activeLayers.wind);
  usePhysicsProbeLayer(map, mapLoaded, detection, fetchPhysics, togglePhysicsInspector);

  // Mapbox Key Save Handler
  const handleSaveMapboxKey = (token: string) => {
    setMapboxToken(token);
    localStorage.setItem('oiltrace_mapbox_token', token);
    setShowKeyModal(false);
    if (token && map) {
      switchBasemap('mapbox');
    }
  };

  return (
    <div className="relative w-full h-full bg-[#060B11] overflow-hidden select-none">
      {/* MapLibre WebGL Canvas */}
      <div ref={mapContainer} className="w-full h-full" />

      {/* Floating Tactical Metocean Vector Telemetry HUD */}
      <MetoceanVectorHUD
        centroid={detection?.centroid ?? [72.42, 18.82]}
        detectedAt={detection?.detected_at}
        activeLayers={{
          streamlines: activeLayers.streamlines,
          wind: activeLayers.wind,
        }}
        onToggleLayer={(key) => handleToggleLayer(key)}
        isOpen={showMetocean}
        onClose={() => setShowMetocean(false)}
      />

      {/* Modular HUD Controls & Overlays */}
      <MapControls
        map={map}
        currentBasemap={currentBasemap}
        switchBasemap={(style) => switchBasemap(style, () => setShowKeyModal(true))}
        mapboxToken={mapboxToken}
        onOpenKeyModal={() => setShowKeyModal(true)}
        activeLayers={activeLayers}
        onToggleLayer={handleToggleLayer}
        cursorCoords={cursorCoords}
        centroid={detection?.centroid ?? [72.42, 18.82]}
        regionLabel={activeRegionLabel}
        isMetoceanOpen={showMetocean}
        onToggleMetocean={() => setShowMetocean((v) => !v)}
      />

      {/* Mapbox Token Configuration Modal */}
      <MapboxKeyModal
        isOpen={showKeyModal}
        onClose={() => setShowKeyModal(false)}
        currentKey={mapboxToken}
        onSave={handleSaveMapboxKey}
      />
    </div>
  );
};
