import React, { useState, useEffect, useRef } from 'react';
import { useOilTraceStore } from '../../../store/useOilTraceStore';
import { fetchPhysicsAtPoint } from '../../../api/oiltraceApi';
import { PhysicsAtPoint } from '../../../types';
import { Waves, Wind, Navigation, ChevronDown, ChevronUp, Eye, EyeOff, X } from 'lucide-react';

interface MetoceanVectorHUDProps {
  centroid: [number, number];
  detectedAt?: string;
  activeLayers: {
    streamlines: boolean;
    wind: boolean;
  };
  onToggleLayer: (key: 'streamlines' | 'wind') => void;
  isOpen?: boolean;
  onClose?: () => void;
}

function getCompassCardinal(deg: number): string {
  const normalized = ((deg % 360) + 360) % 360;
  const directions = ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE', 'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW'];
  const index = Math.round(normalized / 22.5) % 16;
  return directions[index];
}

export const MetoceanVectorHUD: React.FC<MetoceanVectorHUDProps> = ({
  centroid,
  detectedAt,
  activeLayers,
  onToggleLayer,
  isOpen = true,
  onClose,
}) => {
  const playbackTimeHours = useOilTraceStore((s) => s.playbackTimeHours);
  const activeScenarioId = useOilTraceStore((s) => s.activeScenarioId);

  const [physics, setPhysics] = useState<PhysicsAtPoint | null>(null);
  const [isExpanded, setIsExpanded] = useState<boolean>(true);
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const cacheRef = useRef<Map<string, PhysicsAtPoint>>(new Map());

  // Clear cache on scenario or centroid change
  useEffect(() => {
    cacheRef.current.clear();
  }, [centroid[0], centroid[1], activeScenarioId, detectedAt]);

  // Quantize time to 0.5h for fast, silky caching
  const quantizedHours = Math.round(playbackTimeHours * 2) / 2;

  // Calculate simulated target time
  const baseTimeMs = detectedAt ? new Date(detectedAt).getTime() : Date.now();
  const targetTimeMs = baseTimeMs + quantizedHours * 3600 * 1000;
  const targetIso = new Date(targetTimeMs).toISOString();
  const formattedTimeStr = new Date(targetTimeMs).toUTCString().replace('GMT', 'UTC').slice(5, 22);

  // Fetch physics vectors for active location & time
  useEffect(() => {
    const cacheKey = `${centroid[0].toFixed(3)}_${centroid[1].toFixed(3)}_${quantizedHours.toFixed(1)}`;
    if (cacheRef.current.has(cacheKey)) {
      setPhysics(cacheRef.current.get(cacheKey)!);
      return;
    }

    let isMounted = true;
    setIsLoading(true);

    const timer = setTimeout(() => {
      fetchPhysicsAtPoint(centroid[0], centroid[1], targetIso)
        .then((data) => {
          if (!isMounted) return;
          cacheRef.current.set(cacheKey, data);
          setPhysics(data);
          setIsLoading(false);
        })
        .catch(() => {
          if (!isMounted) return;
          setIsLoading(false);
        });
    }, 40);

    return () => {
      isMounted = false;
      clearTimeout(timer);
    };
  }, [centroid[0], centroid[1], quantizedHours, targetIso]);

  // Derived telemetry metrics
  const currSpeed = physics?.current?.speed_knots ?? (physics?.current?.speed_ms ? physics.current.speed_ms * 1.94384 : 0.8);
  const currBearing = physics?.current?.bearing_deg ?? physics?.current?.direction_deg ?? 45.0;
  const currMs = (currSpeed * 0.514444).toFixed(2);

  const windSpeed = physics?.wind?.speed_knots ?? (physics?.wind?.speed_ms ? physics.wind.speed_ms * 1.94384 : 12.0);
  const windFlowBearing = physics?.wind?.flow_bearing_deg ?? physics?.wind?.bearing_toward_deg ?? (((physics?.wind?.direction_deg ?? 45) + 180) % 360);
  const windMeteoBearing = physics?.wind?.from_meteo_deg ?? physics?.wind?.direction_deg ?? ((windFlowBearing + 180) % 360);
  const windMs = (windSpeed * 0.514444).toFixed(1);
  const leewaySpeed = (windSpeed * 0.03).toFixed(2);

  const netSpeed = physics?.particle_velocity?.speed_knots ?? (physics?.particle_velocity?.speed_ms ? physics.particle_velocity.speed_ms * 1.94384 : currSpeed + Number(leewaySpeed));
  const netBearing = physics?.particle_velocity?.bearing_deg ?? currBearing;
  const coriolisDeg = physics?.particle_velocity?.coriolis_deflection_deg ?? 15.2;

  if (!isOpen) return null;

  return (
    <div className="absolute top-14 right-4 z-30 font-mono select-none pointer-events-auto animate-in fade-in slide-in-from-top-2 duration-150">
      <div className="bg-[#0D1522]/98 border border-[#1E2C3F] hover:border-[#2DD4BF]/60 text-slate-200 backdrop-blur-md shadow-2xl rounded-sm transition-all duration-200 w-72">
        {/* Header Bar */}
        <div className="flex items-center justify-between px-3 py-2 border-b border-[#1E2C3F]/80">
          <div
            onClick={() => setIsExpanded((prev) => !prev)}
            className="flex items-center space-x-2 cursor-pointer select-none"
          >
            <span className={`w-2 h-2 rounded-full ${isLoading ? 'bg-amber-400 animate-pulse' : 'bg-[#2DD4BF]'}`} />
            <span className="text-[10px] font-bold tracking-wider text-slate-100 uppercase">
              Metocean Forcing Field
            </span>
          </div>

          <div className="flex items-center space-x-1.5">
            <span className="text-[9px] px-1.5 py-0.5 bg-[#2DD4BF]/10 text-[#2DD4BF] border border-[#2DD4BF]/30 font-bold rounded-sm">
              {playbackTimeHours === 0 ? 'T=0.0h' : `T ${playbackTimeHours >= 0 ? '+' : ''}${playbackTimeHours.toFixed(1)}h`}
            </span>
            <button
              onClick={() => setIsExpanded((prev) => !prev)}
              className="p-0.5 text-slate-400 hover:text-white"
              title={isExpanded ? 'Collapse telemetry' : 'Expand telemetry'}
            >
              {isExpanded ? (
                <ChevronUp className="w-3.5 h-3.5" />
              ) : (
                <ChevronDown className="w-3.5 h-3.5" />
              )}
            </button>
            {onClose && (
              <button
                onClick={onClose}
                className="p-0.5 text-slate-400 hover:text-rose-400 ml-1 border-l border-[#1E2C3F] pl-1.5"
                title="Close Metocean HUD"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            )}
          </div>
        </div>

        {/* Collapsible Content */}
        {isExpanded && (
          <div className="p-3 space-y-2.5 text-[10px]">
            {/* Timestamp & Provenance Bar */}
            <div className="flex items-center justify-between text-[9px] text-slate-400 pb-1.5 border-b border-[#1E2C3F]/60">
              <span className="text-slate-300 font-semibold">{formattedTimeStr}</span>
              <span className="text-[8.5px] text-[#2DD4BF]/80 uppercase">GLORYS + ERA5 4D</span>
            </div>

            {/* 3 Live Vector Instrument Gauges */}
            <div className="space-y-2">
              {/* Instrument 1: Ocean Current (Teal) */}
              <div className="bg-[#060B11]/70 border border-[#1E2C3F] p-2 rounded-sm flex items-center justify-between">
                <div className="flex items-center space-x-2.5">
                  {/* Rotating Dial Needle */}
                  <div
                    className="relative w-7 h-7 rounded-full border border-[#2DD4BF]/40 bg-[#2DD4BF]/5 flex items-center justify-center transition-transform duration-300 ease-out"
                    style={{ transform: `rotate(${currBearing}deg)` }}
                    title={`Current flowing toward ${currBearing.toFixed(0)}°`}
                  >
                    <div className="w-0.5 h-3.5 bg-[#2DD4BF] rounded-full origin-bottom transform -translate-y-1.5 shadow-[0_0_6px_#2DD4BF]" />
                    <div className="absolute w-1.5 h-1.5 rounded-full bg-white" />
                  </div>

                  <div>
                    <div className="flex items-center space-x-1.5">
                      <Waves className="w-3 h-3 text-[#2DD4BF]" />
                      <span className="font-bold text-slate-200">OCEAN CURRENT</span>
                    </div>
                    <div className="text-[9px] text-slate-400">
                      Flow: <span className="text-white font-bold">{currBearing.toFixed(0)}° {getCompassCardinal(currBearing)}</span> (100% Advection)
                    </div>
                  </div>
                </div>

                <div className="text-right">
                  <div className="font-bold text-[#2DD4BF] text-xs leading-none">
                    {currSpeed.toFixed(1)} <span className="text-[9px] text-slate-400 font-normal">kn</span>
                  </div>
                  <div className="text-[8.5px] text-slate-500 mt-0.5">{currMs} m/s</div>
                </div>
              </div>

              {/* Instrument 2: Surface Wind & Leeway (Amber) */}
              <div className="bg-[#060B11]/70 border border-[#1E2C3F] p-2 rounded-sm flex items-center justify-between">
                <div className="flex items-center space-x-2.5">
                  {/* Rotating Dial Needle */}
                  <div
                    className="relative w-7 h-7 rounded-full border border-[#F59E0B]/40 bg-[#F59E0B]/5 flex items-center justify-center transition-transform duration-300 ease-out"
                    style={{ transform: `rotate(${windFlowBearing}deg)` }}
                    title={`Wind blowing toward ${windFlowBearing.toFixed(0)}° (From ${windMeteoBearing.toFixed(0)}°)`}
                  >
                    <div className="w-0.5 h-3.5 bg-[#F59E0B] rounded-full origin-bottom transform -translate-y-1.5 shadow-[0_0_6px_#F59E0B]" />
                    <div className="absolute w-1.5 h-1.5 rounded-full bg-white" />
                  </div>

                  <div>
                    <div className="flex items-center space-x-1.5">
                      <Wind className="w-3 h-3 text-[#F59E0B]" />
                      <span className="font-bold text-slate-200">SURFACE WIND (10m)</span>
                    </div>
                    <div className="text-[9px] text-slate-400">
                      From: <span className="text-white font-bold">{windMeteoBearing.toFixed(0)}°</span> | 3% Leeway: <span className="text-amber-400 font-semibold">{leewaySpeed} kn</span>
                    </div>
                  </div>
                </div>

                <div className="text-right">
                  <div className="font-bold text-[#F59E0B] text-xs leading-none">
                    {windSpeed.toFixed(1)} <span className="text-[9px] text-slate-400 font-normal">kn</span>
                  </div>
                  <div className="text-[8.5px] text-slate-500 mt-0.5">{windMs} m/s</div>
                </div>
              </div>

              {/* Instrument 3: Resultant Net Drift (Purple) */}
              <div className="bg-[#060B11]/70 border border-[#A855F7]/40 p-2 rounded-sm flex items-center justify-between bg-gradient-to-r from-[#A855F7]/10 to-transparent">
                <div className="flex items-center space-x-2.5">
                  {/* Rotating Dial Needle */}
                  <div
                    className="relative w-7 h-7 rounded-full border border-[#A855F7] bg-[#A855F7]/15 flex items-center justify-center transition-transform duration-300 ease-out"
                    style={{ transform: `rotate(${netBearing}deg)` }}
                    title={`Net oil drift trajectory toward ${netBearing.toFixed(0)}°`}
                  >
                    <div className="w-0.5 h-3.5 bg-[#A855F7] rounded-full origin-bottom transform -translate-y-1.5 shadow-[0_0_8px_#A855F7]" />
                    <div className="absolute w-1.5 h-1.5 rounded-full bg-white" />
                  </div>

                  <div>
                    <div className="flex items-center space-x-1.5">
                      <Navigation className="w-3 h-3 text-[#A855F7]" />
                      <span className="font-bold text-purple-300">NET OIL TRANSPORT</span>
                    </div>
                    <div className="text-[9px] text-slate-400">
                      Heading: <span className="text-purple-200 font-bold">{netBearing.toFixed(0)}° {getCompassCardinal(netBearing)}</span>
                      <span className="text-[8px] text-emerald-400 ml-1">+{coriolisDeg}° Ekman</span>
                    </div>
                  </div>
                </div>

                <div className="text-right">
                  <div className="font-bold text-purple-300 text-xs leading-none">
                    {Number(netSpeed).toFixed(1)} <span className="text-[9px] text-slate-400 font-normal">kn</span>
                  </div>
                  <div className="text-[8px] text-purple-400/80 mt-0.5 font-bold">TOTAL DRIFT</div>
                </div>
              </div>
            </div>

            {/* Quick-Toggle Layer Pills */}
            <div className="pt-2 border-t border-[#1E2C3F]/80 flex items-center justify-between text-[9px]">
              <span className="text-slate-400 font-semibold uppercase text-[8.5px]">Map Vector Display:</span>
              <div className="flex items-center space-x-1.5">
                <button
                  onClick={() => onToggleLayer('streamlines')}
                  className={`px-2 py-0.5 border rounded-sm flex items-center space-x-1 transition-all ${
                    activeLayers.streamlines
                      ? 'bg-[#2DD4BF]/20 border-[#2DD4BF] text-[#2DD4BF] font-bold'
                      : 'border-[#1E2C3F] text-slate-500 hover:text-slate-300'
                  }`}
                  title="Toggle Ocean Current Streamlines & Vectors"
                >
                  <span>CURRENTS</span>
                  {activeLayers.streamlines ? <Eye className="w-2.5 h-2.5" /> : <EyeOff className="w-2.5 h-2.5" />}
                </button>

                <button
                  onClick={() => onToggleLayer('wind')}
                  className={`px-2 py-0.5 border rounded-sm flex items-center space-x-1 transition-all ${
                    activeLayers.wind
                      ? 'bg-[#F59E0B]/20 border-[#F59E0B] text-amber-300 font-bold'
                      : 'border-[#1E2C3F] text-slate-500 hover:text-slate-300'
                  }`}
                  title="Toggle Surface Wind & Net Drift Vectors"
                >
                  <span>WINDS/DRIFT</span>
                  {activeLayers.wind ? <Eye className="w-2.5 h-2.5" /> : <EyeOff className="w-2.5 h-2.5" />}
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
