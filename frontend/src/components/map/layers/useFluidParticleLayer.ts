/**
 * useFluidParticleLayer.ts — Retired / Disabled
 * Replaced by high-precision Tactical Metocean Vectors & MetoceanVectorHUD
 * to eliminate canvas visual clutter across the map.
 */
import maplibregl from 'maplibre-gl';
import { SlickDetection } from '../../../types';

export function useFluidParticleLayer(
  _map: maplibregl.Map | null,
  _mapLoaded: boolean,
  _detection: SlickDetection | null,
  _isVisible: boolean,
  _fieldMode: 'current' | 'wind' = 'current'
) {
  // No-op: Full-screen fluid canvas particle overlays retired for crisp tactical vector arrows.
}
