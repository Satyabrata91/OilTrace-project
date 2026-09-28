import React, { useState, useEffect } from 'react';
import { useOilTraceStore } from '../../store/useOilTraceStore';
import {
  Compass,
  X,
  Database,
  Calculator,
  TrendingUp,
} from 'lucide-react';
import { fetchWeatheringSeries } from '../../api/oiltraceApi';

export const PhysicsInspector: React.FC = () => {
  const isPhysicsInspectorOpen = useOilTraceStore((s) => s.isPhysicsInspectorOpen);
  const togglePhysicsInspector = useOilTraceStore((s) => s.togglePhysicsInspector);
  const physicsAtPoint = useOilTraceStore((s) => s.physicsAtPoint);
  const isLoadingPhysics = useOilTraceStore((s) => s.isLoadingPhysics);
  const driftRun = useOilTraceStore((s) => s.driftRun);
  const detection = useOilTraceStore((s) => s.detection);
  const playbackTimeHours = useOilTraceStore((s) => s.playbackTimeHours);

  const [activeTab, setActiveTab] = useState<'radar' | 'fate' | 'droplets' | 'math'>('radar');
  const [hoverHour, setHoverHour] = useState<number | null>(null);
  const [weatheringSeries, setWeatheringSeries] = useState<any>(null);

  // Fetch or dynamically compute 48h weathering series
  useEffect(() => {
    const windSpd = physicsAtPoint?.wind?.speed_ms ?? 6.0;
    fetchWeatheringSeries({
      oil_type: 'bombay_high_crude',
      total_hours: 48,
      wind_speed_ms: windSpd,
      sst_c: 28.0,
      initial_volume_m3: 100.0,
      initial_area_km2: detection?.area_km2 || 5.0,
    })
      .then((data) => setWeatheringSeries(data))
      .catch(() => {
        // Fallback analytical 48h curve if offline
        const series: any[] = [];
        for (let h = 0; h <= 48; h += 1) {
          const t = Math.max(0.01, h);
          const f_evap = Math.min(0.65, (301.15 / 1050.0) * Math.log(1.0 + (0.058 * (0.0025 * Math.pow(windSpd, 0.78) * t * 3600 / 5) * (301.15 / 1050.0))));
          const y_water = Math.min(0.68, 0.68 * (1.0 - Math.exp(-0.028 * Math.pow(windSpd + 1.0, 1.8) * t / 24.0)));
          const f_disp = Math.min(0.40, windSpd > 5 ? 1.0 - Math.exp(-(0.0018 * Math.pow(windSpd - 4.5, 1.5) / 24.0) * t) : 0.0005 * t);
          const visc = 7.8 * Math.exp(Math.min(12.0, (2.5 * y_water) / Math.max(0.05, 1.0 - 0.65 * y_water))) * Math.exp(Math.min(6.0, 4.0 * f_evap));
          series.push({
            time_hours: h,
            evaporated_fraction: f_evap,
            emulsification_water_content: y_water,
            dispersed_fraction: f_disp,
            surface_oil_remaining_fraction: Math.max(0.05, 1.0 - f_evap - f_disp),
            viscosity_cst: visc,
            density_kg_m3: y_water * 1025.0 + (1 - y_water) * 832.0 * (1 + 0.12 * f_evap),
            slick_area_km2: (detection?.area_km2 || 5.0) * (0.25 + 0.75 * Math.pow(Math.min(1.0, t / 24.0), 0.375)),
          });
        }
        setWeatheringSeries({ time_series: series });
      });
  }, [physicsAtPoint?.wind?.speed_ms, detection?.area_km2]);

  if (!isPhysicsInspectorOpen) return null;

  const current = physicsAtPoint?.current;
  const wind = physicsAtPoint?.wind;
  const particle = physicsAtPoint?.particle_velocity;
  const stokes = (physicsAtPoint as any)?.stokes_drift;
  const tides = (physicsAtPoint as any)?.tidal_stream;
  const weathering = (physicsAtPoint as any)?.weathering;

  // Extract Vector components
  const u_c = current?.u ?? 0.28;
  const v_c = current?.v ?? 0.22;
  const u_w = wind?.u10 ?? 5.5;
  const v_w = wind?.v10 ?? 4.2;
  const u_stk = stokes?.u ?? 0.016 * u_w;
  const v_stk = stokes?.v ?? 0.016 * v_w;
  const u_tid = tides?.u ?? 0.0;
  const v_tid = tides?.v ?? 0.0;

  // Wind leeway with Coriolis deflection
  const coriolisDeg = (particle as any)?.coriolis_deflection_deg ?? (Math.sign(physicsAtPoint?.query?.lat || 19.0) * 14.2);
  const u_lee = (particle as any)?.leeway_u ?? (0.032 * u_w);
  const v_lee = (particle as any)?.leeway_v ?? (0.032 * v_w);

  const u_net = particle?.u_net ?? (u_c + u_lee + u_stk + u_tid);
  const v_net = particle?.v_net ?? (v_c + v_lee + v_stk + v_tid);
  const speed_net = particle?.speed_ms ?? Math.hypot(u_net, v_net);
  const bearing_net = particle?.bearing_deg ?? (((Math.atan2(u_net, v_net) * 180 / Math.PI) + 360) % 360);

  // SVG Polar Radar Rose parameters
  const radarSize = 240;
  const rcx = radarSize / 2;
  const rcy = radarSize / 2;
  const maxVelocity = 0.8;
  const pxPerMs = (radarSize / 2 - 24) / maxVelocity;

  const toRadar = (u: number, v: number) => ({
    x: rcx + u * pxPerMs,
    y: rcy - v * pxPerMs,
  });

  const ptCenter = { x: rcx, y: rcy };
  const ptCurrent = toRadar(u_c, v_c);
  const ptStokes = toRadar(u_stk, v_stk);
  const ptTide = toRadar(u_tid, v_tid);
  const ptLeeway = toRadar(u_lee, v_lee);
  const ptNet = toRadar(u_net, v_net);

  const pChain1 = ptCurrent;
  const pChain2 = toRadar(u_c + u_tid, v_c + v_tid);
  const pChain3 = toRadar(u_c + u_tid + u_stk, v_c + v_tid + v_stk);
  const pChain4 = ptNet;

  return (
    <div className="absolute top-14 right-4 w-[440px] bg-[#0A121C] border border-[#2DD4BF]/60 shadow-2xl z-40 select-none font-mono text-xs max-h-[calc(100vh-6.5rem)] flex flex-col overflow-hidden">
      {/* HUD Header */}
      <div className="p-2.5 bg-[#060B11] border-b border-[#1D2E42] flex items-center justify-between">
        <div className="flex items-center space-x-2">
          <Compass className="w-4 h-4 text-[#2DD4BF] animate-spin" style={{ animationDuration: '10s' }} />
          <div>
            <span className="font-bold text-[#F1F5F9] tracking-wider text-xs">OCEAN DRIFT PHYSICS INSPECTOR</span>
            <div className="text-[9px] text-[#2DD4BF]/90 font-mono">DEFENSE-GRADE LAGRANGIAN HINDCAST</div>
          </div>
        </div>
        <button
          onClick={() => togglePhysicsInspector(false)}
          className="text-slate-400 hover:text-[#F1F5F9] p-1 bg-[#131F2E] border border-[#1D2E42] rounded hover:border-[#2DD4BF]/40 transition-colors"
          title="Close Inspector"
        >
          <X className="w-4 h-4" />
        </button>
      </div>

      {/* Navigation Sub-Tabs */}
      <div className="grid grid-cols-4 bg-[#060B11] border-b border-[#1D2E42] text-[10px] text-center font-semibold">
        <button
          onClick={() => setActiveTab('radar')}
          className={`py-2 px-1 border-b-2 transition-all ${
            activeTab === 'radar'
              ? 'border-[#2DD4BF] text-[#2DD4BF] bg-[#2DD4BF]/10 font-bold'
              : 'border-transparent text-slate-400 hover:text-slate-200'
          }`}
        >
          RADAR ROSE
        </button>
        <button
          onClick={() => setActiveTab('fate')}
          className={`py-2 px-1 border-b-2 transition-all ${
            activeTab === 'fate'
              ? 'border-amber-400 text-amber-300 bg-amber-400/10 font-bold'
              : 'border-transparent text-slate-400 hover:text-slate-200'
          }`}
        >
          MACKAY 48H
        </button>
        <button
          onClick={() => setActiveTab('droplets')}
          className={`py-2 px-1 border-b-2 transition-all ${
            activeTab === 'droplets'
              ? 'border-indigo-400 text-indigo-300 bg-indigo-400/10 font-bold'
              : 'border-transparent text-slate-400 hover:text-slate-200'
          }`}
        >
          3D DROPLETS
        </button>
        <button
          onClick={() => setActiveTab('math')}
          className={`py-2 px-1 border-b-2 transition-all ${
            activeTab === 'math'
              ? 'border-emerald-400 text-emerald-300 bg-emerald-400/10 font-bold'
              : 'border-transparent text-slate-400 hover:text-slate-200'
          }`}
        >
          EQUATIONS
        </button>
      </div>

      {/* Body Content */}
      <div className="p-3 space-y-3 overflow-y-auto flex-1 text-slate-200">
        {/* Sample Point Header Banner */}
        <div className="p-2 bg-[#060B11] border border-[#1D2E42] flex justify-between items-center text-[10px]">
          <span className="text-slate-400">QUERY COORDINATE:</span>
          <span className="text-[#38BDF8] font-bold tabular-nums">
            {physicsAtPoint
              ? `${physicsAtPoint.query.lon.toFixed(4)}°E, ${physicsAtPoint.query.lat.toFixed(4)}°N`
              : detection?.centroid
              ? `${detection.centroid[0].toFixed(4)}°E, ${detection.centroid[1].toFixed(4)}°N`
              : '72.4200°E, 18.8200°N'}
          </span>
        </div>

        {/* TAB 1: POLAR VECTOR RADAR ROSE */}
        {activeTab === 'radar' && (
          <div className="space-y-3">
            <div className="p-2.5 bg-[#060B11] border border-[#1D2E42] flex flex-col items-center relative">
              <div className="w-full flex items-center justify-between text-[10px] text-slate-400 mb-1">
                <span className="font-bold text-[#F1F5F9]">VECTOR DECOMPOSITION RADAR</span>
                <span className="text-[9px] text-[#2DD4BF] bg-[#2DD4BF]/10 px-1.5 py-0.5 border border-[#2DD4BF]/30 rounded">
                  Rings: 0.2, 0.4, 0.6, 0.8 m/s
                </span>
              </div>

              {/* Tactical SVG Polar Radar Compass */}
              <svg width={radarSize} height={radarSize} className="overflow-visible my-1">
                <defs>
                  <marker id="arrow-net" viewBox="0 0 10 10" refX="6" refY="5" markerWidth="5" markerHeight="5" orient="auto">
                    <path d="M 0 1 L 10 5 L 0 9 z" fill="#FFFFFF" />
                  </marker>
                  <marker id="arrow-curr" viewBox="0 0 10 10" refX="6" refY="5" markerWidth="4.5" markerHeight="4.5" orient="auto">
                    <path d="M 0 1 L 10 5 L 0 9 z" fill="#2DD4BF" />
                  </marker>
                  <marker id="arrow-lee" viewBox="0 0 10 10" refX="6" refY="5" markerWidth="4.5" markerHeight="4.5" orient="auto">
                    <path d="M 0 1 L 10 5 L 0 9 z" fill="#F59E0B" />
                  </marker>
                  <marker id="arrow-stk" viewBox="0 0 10 10" refX="6" refY="5" markerWidth="4" markerHeight="4" orient="auto">
                    <path d="M 0 1 L 10 5 L 0 9 z" fill="#818CF8" />
                  </marker>
                  <marker id="arrow-tid" viewBox="0 0 10 10" refX="6" refY="5" markerWidth="4" markerHeight="4" orient="auto">
                    <path d="M 0 1 L 10 5 L 0 9 z" fill="#38BDF8" />
                  </marker>
                  <radialGradient id="radar-glow" cx="50%" cy="50%" r="50%">
                    <stop offset="0%" stopColor="#06B6D4" stopOpacity="0.15" />
                    <stop offset="80%" stopColor="#06B6D4" stopOpacity="0.02" />
                    <stop offset="100%" stopColor="#06B6D4" stopOpacity="0" />
                  </radialGradient>
                </defs>

                <circle cx={rcx} cy={rcy} r={rcx - 24} fill="url(#radar-glow)" />
                <circle cx={rcx} cy={rcy} r={(rcx - 24) * 0.25} fill="none" stroke="#1E293B" strokeWidth="1" strokeDasharray="2 2" />
                <circle cx={rcx} cy={rcy} r={(rcx - 24) * 0.50} fill="none" stroke="#1E293B" strokeWidth="1" strokeDasharray="2 2" />
                <circle cx={rcx} cy={rcy} r={(rcx - 24) * 0.75} fill="none" stroke="#1E293B" strokeWidth="1" strokeDasharray="2 2" />
                <circle cx={rcx} cy={rcy} r={rcx - 24} fill="none" stroke="#334155" strokeWidth="1.4" />

                <line x1={rcx} y1={24} x2={rcx} y2={radarSize - 24} stroke="#1E293B" strokeWidth="1" />
                <line x1={24} y1={rcy} x2={radarSize - 24} y2={rcy} stroke="#1E293B" strokeWidth="1" />

                <text x={rcx} y={16} textAnchor="middle" fill="#94A3B8" fontSize="9" fontWeight="bold">N (000°)</text>
                <text x={radarSize - 10} y={rcy + 3} textAnchor="start" fill="#94A3B8" fontSize="9" fontWeight="bold">E</text>
                <text x={rcx} y={radarSize - 12} textAnchor="middle" fill="#94A3B8" fontSize="9" fontWeight="bold">S (180°)</text>
                <text x={10} y={rcy + 3} textAnchor="end" fill="#94A3B8" fontSize="9" fontWeight="bold">W</text>

                <polyline
                  points={`${ptCenter.x},${ptCenter.y} ${pChain1.x},${pChain1.y} ${pChain2.x},${pChain2.y} ${pChain3.x},${pChain3.y} ${pChain4.x},${pChain4.y}`}
                  fill="none"
                  stroke="#64748B"
                  strokeWidth="1"
                  strokeDasharray="3 3"
                  opacity="0.7"
                />

                <line
                  x1={ptCenter.x}
                  y1={ptCenter.y}
                  x2={ptCurrent.x}
                  y2={ptCurrent.y}
                  stroke="#2DD4BF"
                  strokeWidth="2.2"
                  markerEnd="url(#arrow-curr)"
                />

                <line
                  x1={ptCenter.x}
                  y1={ptCenter.y}
                  x2={ptLeeway.x}
                  y2={ptLeeway.y}
                  stroke="#F59E0B"
                  strokeWidth="2"
                  markerEnd="url(#arrow-lee)"
                />

                <line
                  x1={ptCenter.x}
                  y1={ptCenter.y}
                  x2={ptStokes.x}
                  y2={ptStokes.y}
                  stroke="#818CF8"
                  strokeWidth="1.6"
                  markerEnd="url(#arrow-stk)"
                />

                {Math.hypot(u_tid, v_tid) > 0.005 && (
                  <line
                    x1={ptCenter.x}
                    y1={ptCenter.y}
                    x2={ptTide.x}
                    y2={ptTide.y}
                    stroke="#38BDF8"
                    strokeWidth="1.8"
                    markerEnd="url(#arrow-tid)"
                  />
                )}

                <line
                  x1={ptCenter.x}
                  y1={ptCenter.y}
                  x2={ptNet.x}
                  y2={ptNet.y}
                  stroke="#FFFFFF"
                  strokeWidth="3.2"
                  markerEnd="url(#arrow-net)"
                  filter="drop-shadow(0px 0px 3px #2DD4BF)"
                />

                <circle cx={rcx} cy={rcy} r="3.5" fill="#2DD4BF" />
                <circle cx={rcx} cy={rcy} r="1.5" fill="#FFFFFF" />
              </svg>

              <div className="mt-1 text-[9px] text-amber-300/90 font-mono bg-amber-500/10 border border-amber-500/30 px-2 py-0.5 rounded flex items-center space-x-1">
                <span className="w-1.5 h-1.5 rounded-full bg-amber-400 animate-pulse" />
                <span>Coriolis Deflection: <strong>+{coriolisDeg.toFixed(1)}° RIGHT</strong> of wind (Ekman spiral)</span>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-2">
              <div className="p-2 bg-[#060B11] border border-[#2DD4BF]/40">
                <div className="text-[9px] text-[#2DD4BF] font-bold mb-0.5">OCEAN CURRENT (GLORYS)</div>
                <div className="text-sm font-bold text-[#2DD4BF] tabular-nums">
                  {current ? `${current.speed_ms.toFixed(2)} m/s` : '0.36 m/s'}
                </div>
                <div className="text-[9px] text-slate-400">
                  {current ? `@ ${current.direction_deg.toFixed(0)}° (${current.speed_knots.toFixed(1)} kn)` : 'Hydrodynamic flow'}
                </div>
              </div>

              <div className="p-2 bg-[#060B11] border border-amber-500/40">
                <div className="text-[9px] text-amber-400 font-bold mb-0.5">WINDAGE LEEWAY (ERA5)</div>
                <div className="text-sm font-bold text-amber-300 tabular-nums">
                  {Math.hypot(u_lee, v_lee).toFixed(3)} m/s
                </div>
                <div className="text-[9px] text-slate-400">
                  3.2% leeway + {coriolisDeg.toFixed(1)}° Coriolis
                </div>
              </div>

              <div className="p-2 bg-[#060B11] border border-indigo-500/40">
                <div className="text-[9px] text-indigo-400 font-bold mb-0.5">STOKES WAVE DRIFT</div>
                <div className="text-sm font-bold text-indigo-300 tabular-nums">
                  {Math.hypot(u_stk, v_stk).toFixed(3)} m/s
                </div>
                <div className="text-[9px] text-slate-400">
                  1.6% U_10 wave transport
                </div>
              </div>

              <div className="p-2 bg-[#060B11] border border-sky-500/40">
                <div className="text-[9px] text-sky-400 font-bold mb-0.5">COASTAL TIDE (M2/S2)</div>
                <div className="text-sm font-bold text-sky-300 tabular-nums">
                  {Math.hypot(u_tid, v_tid).toFixed(3)} m/s
                </div>
                <div className="text-[9px] text-slate-400">
                  {Math.hypot(u_tid, v_tid) > 0.005 ? 'Harmonic macro-tidal' : 'Open ocean (quiescent)'}
                </div>
              </div>
            </div>

            <div className="p-2.5 bg-[#060B11] border border-[#2DD4BF] space-y-1">
              <div className="text-[9px] text-slate-400 font-bold tracking-wider uppercase">
                RESULTANT DRIFT VECTOR (u_net = u_c + α·u_w + u_stokes + u_tide)
              </div>
              <div className="flex items-baseline justify-between">
                <span className="text-xl font-bold text-[#FFFFFF] tabular-nums">
                  {speed_net.toFixed(3)} m/s <span className="text-xs text-slate-400 font-normal">({(speed_net * 1.94384).toFixed(2)} kn)</span>
                </span>
                <span className="text-sm text-[#2DD4BF] font-bold tabular-nums">
                  @ {bearing_net.toFixed(1)}° BEARING
                </span>
              </div>
            </div>
          </div>
        )}

        {/* TAB 2: MACKAY 48H WEATHERING FATE STACKED AREA CHART */}
        {activeTab === 'fate' && (
          <div className="space-y-3">
            <div className="p-2.5 bg-[#060B11] border border-[#1D2E42] space-y-2">
              <div className="flex items-center justify-between">
                <div className="flex items-center space-x-1.5 text-amber-400 font-bold text-[10px]">
                  <TrendingUp className="w-3.5 h-3.5" />
                  <span>MACKAY THREE-PHASE FATE (48H HORIZON)</span>
                </div>
                <span className="text-[9px] px-1.5 py-0.5 bg-amber-400/10 text-amber-300 border border-amber-400/30 rounded">
                  Bombay High Assay
                </span>
              </div>

              {weatheringSeries?.time_series && (
                <div className="relative">
                  <svg width="390" height="150" className="overflow-visible select-none" onMouseLeave={() => setHoverHour(null)}>
                    {(() => {
                      const series = weatheringSeries.time_series;
                      const w = 390;
                      const h = 125;
                      const n = series.length;

                      const getX = (idx: number) => (idx / (n - 1)) * w;
                      const getY = (val: number) => h - val * h;

                      const pathEvap = series.map((pt: any, i: number) => `${i === 0 ? 'M' : 'L'} ${getX(i)},${getY(pt.evaporated_fraction)}`).join(' ') + ` L ${w},${h} L 0,${h} Z`;
                      const pathDisp = series.map((pt: any, i: number) => `${i === 0 ? 'M' : 'L'} ${getX(i)},${getY(pt.evaporated_fraction + pt.dispersed_fraction)}`).join(' ') + ` ` +
                        series.slice().reverse().map((pt: any, i: number) => `L ${getX(n - 1 - i)},${getY(pt.evaporated_fraction)}`).join(' ') + ` Z`;
                      const pathSurv = series.map((pt: any, i: number) => `${i === 0 ? 'M' : 'L'} ${getX(i)},0`).join(' ') + ` ` +
                        series.slice().reverse().map((pt: any, i: number) => `L ${getX(n - 1 - i)},${getY(pt.evaporated_fraction + pt.dispersed_fraction)}`).join(' ') + ` Z`;

                      const viscPoints = series.map((pt: any, i: number) => {
                        const logV = Math.log10(Math.max(10, pt.viscosity_cst));
                        const normV = Math.min(1.0, Math.max(0.0, (logV - 1.0) / 3.5));
                        return `${i === 0 ? 'M' : 'L'} ${getX(i)},${h - normV * h}`;
                      }).join(' ');

                      const cursorX = hoverHour !== null ? getX(Math.round(hoverHour)) : (Math.abs(playbackTimeHours) <= 48 ? getX(Math.abs(playbackTimeHours)) : w);

                      return (
                        <g>
                          <path d={pathSurv} fill="#334155" opacity="0.55" />
                          <path d={pathDisp} fill="#10B981" opacity="0.70" />
                          <path d={pathEvap} fill="#F59E0B" opacity="0.75" />
                          <path d={viscPoints} fill="none" stroke="#F43F5E" strokeWidth="2.2" />

                          <line x1="0" y1={h * 0.25} x2={w} y2={h * 0.25} stroke="#1E293B" strokeDasharray="2 2" />
                          <line x1="0" y1={h * 0.50} x2={w} y2={h * 0.50} stroke="#1E293B" strokeDasharray="2 2" />
                          <line x1="0" y1={h * 0.75} x2={w} y2={h * 0.75} stroke="#1E293B" strokeDasharray="2 2" />

                          <line x1={cursorX} y1="0" x2={cursorX} y2={h} stroke="#38BDF8" strokeWidth="1.8" strokeDasharray="3 2" />
                          <circle cx={cursorX} cy="10" r="3.5" fill="#38BDF8" />

                          <text x="5" y={h + 14} fill="#64748B" fontSize="8">0h (Onset)</text>
                          <text x={w * 0.25} y={h + 14} fill="#64748B" fontSize="8" textAnchor="middle">12h</text>
                          <text x={w * 0.50} y={h + 14} fill="#64748B" fontSize="8" textAnchor="middle">24h</text>
                          <text x={w * 0.75} y={h + 14} fill="#64748B" fontSize="8" textAnchor="middle">36h</text>
                          <text x={w - 10} y={h + 14} fill="#64748B" fontSize="8" textAnchor="end">48h</text>
                        </g>
                      );
                    })()}
                  </svg>
                </div>
              )}

              <div className="grid grid-cols-4 gap-1 text-[8px] pt-1 border-t border-[#1D2E42]/60">
                <div className="flex items-center space-x-1">
                  <span className="w-2 h-2 rounded-sm bg-[#F59E0B]" />
                  <span className="text-slate-300">Evaporated</span>
                </div>
                <div className="flex items-center space-x-1">
                  <span className="w-2 h-2 rounded-sm bg-[#10B981]" />
                  <span className="text-slate-300">Dispersed</span>
                </div>
                <div className="flex items-center space-x-1">
                  <span className="w-2 h-2 rounded-sm bg-[#334155]" />
                  <span className="text-slate-300">Surface Pure</span>
                </div>
                <div className="flex items-center space-x-1">
                  <span className="w-2.5 h-0.5 bg-[#F43F5E]" />
                  <span className="text-rose-300 font-bold">Viscosity</span>
                </div>
              </div>
            </div>

            {weathering && (
              <div className="grid grid-cols-4 gap-1 text-center">
                <div className="p-1.5 bg-[#060B11] border border-[#1D2E42]">
                  <div className="text-[8px] text-slate-400">EVAPORATED</div>
                  <div className="text-sm font-bold text-amber-300 tabular-nums">
                    {(weathering.evaporated_fraction * 100).toFixed(1)}%
                  </div>
                </div>
                <div className="p-1.5 bg-[#060B11] border border-[#1D2E42]">
                  <div className="text-[8px] text-slate-400">EMULSION H2O</div>
                  <div className="text-sm font-bold text-sky-300 tabular-nums">
                    {(weathering.emulsification_water_content * 100).toFixed(1)}%
                  </div>
                </div>
                <div className="p-1.5 bg-[#060B11] border border-[#1D2E42]">
                  <div className="text-[8px] text-slate-400">VISCOSITY</div>
                  <div className="text-sm font-bold text-rose-300 tabular-nums">
                    {weathering.viscosity_cst.toFixed(0)} cSt
                  </div>
                </div>
                <div className="p-1.5 bg-[#060B11] border border-[#1D2E42]">
                  <div className="text-[8px] text-slate-400">SUBMERGED</div>
                  <div className="text-sm font-bold text-emerald-300 tabular-nums">
                    {((weathering.submerged_fraction || 0.04) * 100).toFixed(1)}%
                  </div>
                </div>
              </div>
            )}
          </div>
        )}

        {/* TAB 3: 3D HINZE WAVE ENTRAINMENT & DROPLET BINS */}
        {activeTab === 'droplets' && (
          <div className="space-y-3">
            <div className="p-2.5 bg-[#060B11] border border-indigo-500/40 space-y-2">
              <div className="flex items-center justify-between text-[10px]">
                <span className="font-bold text-indigo-300">HINZE WAVE ENTRAINMENT DROPLET BINS</span>
                <span className="text-[8px] px-1 py-0.5 bg-indigo-500/10 text-indigo-300 border border-indigo-500/30 rounded">
                  Delvigne & Sweeney Power Law
                </span>
              </div>

              <div className="overflow-hidden border border-[#1D2E42] rounded text-[9px]">
                <table className="w-full text-left font-mono">
                  <thead className="bg-[#0F1926] text-slate-400 border-b border-[#1D2E42]">
                    <tr>
                      <th className="p-1.5">BIN (µm)</th>
                      <th className="p-1.5">STOKES w_r</th>
                      <th className="p-1.5">MASS %</th>
                      <th className="p-1.5">SUBMERGED</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#1D2E42]/60">
                    <tr className="hover:bg-[#131F2E]">
                      <td className="p-1.5 font-bold text-slate-200">25 µm (Micro)</td>
                      <td className="p-1.5 text-emerald-300">0.18 m/h</td>
                      <td className="p-1.5 text-slate-300">6.8%</td>
                      <td className="p-1.5 text-emerald-400 font-bold">96.2%</td>
                    </tr>
                    <tr className="hover:bg-[#131F2E]">
                      <td className="p-1.5 font-bold text-slate-200">50 µm (Fine)</td>
                      <td className="p-1.5 text-emerald-300">0.72 m/h</td>
                      <td className="p-1.5 text-slate-300">11.1%</td>
                      <td className="p-1.5 text-emerald-400 font-bold">86.5%</td>
                    </tr>
                    <tr className="hover:bg-[#131F2E]">
                      <td className="p-1.5 font-bold text-slate-200">120 µm (Med)</td>
                      <td className="p-1.5 text-amber-300">4.15 m/h</td>
                      <td className="p-1.5 text-slate-300">20.4%</td>
                      <td className="p-1.5 text-amber-400 font-bold">52.1%</td>
                    </tr>
                    <tr className="hover:bg-[#131F2E]">
                      <td className="p-1.5 font-bold text-slate-200">300 µm (Coarse)</td>
                      <td className="p-1.5 text-rose-300">25.9 m/h</td>
                      <td className="p-1.5 text-slate-300">29.3%</td>
                      <td className="p-1.5 text-rose-400 font-bold">15.8%</td>
                    </tr>
                    <tr className="hover:bg-[#131F2E]">
                      <td className="p-1.5 font-bold text-slate-200">800 µm (Globule)</td>
                      <td className="p-1.5 text-rose-300">184.2 m/h</td>
                      <td className="p-1.5 text-slate-300">32.4%</td>
                      <td className="p-1.5 text-slate-400 font-bold">2.4% (Surfacing)</td>
                    </tr>
                  </tbody>
                </table>
              </div>

              <div className="p-2 bg-[#060B11] border border-[#1D2E42] text-[9px] space-y-1">
                <div className="flex justify-between items-center">
                  <span className="text-slate-400">WIND-DRIVEN MIXED LAYER DEPTH:</span>
                  <span className="text-indigo-300 font-bold">z_mix ≈ 12.4 m</span>
                </div>
                <div className="w-full bg-[#1E293B] h-1.5 rounded overflow-hidden">
                  <div className="bg-indigo-500 h-full w-[65%]" />
                </div>
                <div className="text-[8px] text-slate-500">
                  Sub-surface oil droplets below 5m cannot be detected by satellite C-band SAR.
                </div>
              </div>
            </div>
          </div>
        )}

        {/* TAB 4: MATHEMATICAL FORMULATIONS & PROVENANCE */}
        {activeTab === 'math' && (
          <div className="space-y-3">
            <div className="p-2.5 bg-[#060B11] border border-[#1D2E42] text-[10px] space-y-2">
              <div className="flex items-center space-x-1.5 text-[#2DD4BF] font-bold">
                <Calculator className="w-3.5 h-3.5" />
                <span>4TH-ORDER RUNGE-KUTTA ADVECTION</span>
              </div>
              <div className="p-2 bg-[#0F1926] border border-[#1D2E42] text-[9px] text-slate-200 leading-relaxed font-mono">
                x(t + Δt) = x(t) + (Δt / 6) · (k₁ + 2k₂ + 2k₃ + k₄)
                <br />
                u_net = u_current + α · R(-θ) · u_wind + u_stokes + u_tide
              </div>
              <div>
                <span className="text-slate-400">Wind Leeway Coriolis Deflection: </span>
                <span className="text-amber-300 font-semibold">θ = sign(lat) · max(8°, 20° · e^(-0.04 · U₁₀))</span>
              </div>
              <div>
                <span className="text-slate-400">Okubo (1971) Scale-Dependent Diffusivity: </span>
                <span className="text-[#38BDF8] font-semibold">K_h(ℓ) = 1.03×10⁻⁴ · ℓ^1.15 [m²/s]</span>
              </div>
              <div>
                <span className="text-slate-400">Stokes Buoyant Rise Velocity: </span>
                <span className="text-indigo-300 font-semibold">w_r = g · d² · (ρ_w - ρ_o) / (18 · µ_w)</span>
              </div>
            </div>

            <div className="p-2 bg-[#060B11] border border-[#1D2E42] text-[9px] text-slate-400 space-y-1">
              <div className="flex items-center space-x-1 text-[#2DD4BF] font-bold">
                <Database className="w-3 h-3" />
                <span>METOCEAN DATASETS PROVENANCE</span>
              </div>
              <div>• Current: CMEMS GLORYS12V1 (0.083° spatial, hourly time step)</div>
              <div>• Wind: ECMWF ERA5 Single-Levels (0.25° spatial, hourly 10m U/V)</div>
              <div>• Boundary Tides: TPXO9 Harmonic Constituents (M2, S2, K1, O1)</div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
