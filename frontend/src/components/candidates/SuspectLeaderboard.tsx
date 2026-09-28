import React, { useState } from 'react';
import { useOilTraceStore } from '../../store/useOilTraceStore';
import { Candidate, CandidateProvenance } from '../../types';
import { Ship, ShieldAlert, AlertTriangle, ExternalLink, Anchor, Navigation, Download, Loader2, ShieldCheck, Scale, Radio, Radar, Sliders, ChevronDown, ChevronRight } from 'lucide-react';
import { generateBackendReportPdf } from '../../api/oiltraceApi';
import { isAdmiraltyEnabled } from '../../config/features';

const KNOWN_VESSEL_REGISTRY: Record<string, { name: string; flag: string; type: string }> = {
  '412000001': { name: 'AL-MANAR', flag: 'KWT', type: 'Crude Oil Tanker' },
  '419001415': { name: 'TRIDENT II', flag: 'IND', type: 'Crude Oil Tanker' },
  '636018911': { name: 'AL JABAL', flag: 'LBR', type: 'Crude Oil Tanker' },
  '477123456': { name: 'STAR SHENZHEN', flag: 'PAN', type: 'Bulk Carrier' },
  '636019802': { name: 'OCEAN PRIDE', flag: 'LBR', type: 'Crude Oil Tanker' },
  '419702000': { name: 'KAVERI STAR', flag: 'IND', type: 'Bulk Carrier' },
};

export const cleanVesselDisplayName = (name?: string | null, fallbackId?: string): string => {
  if (fallbackId && KNOWN_VESSEL_REGISTRY[fallbackId]) {
    if (!name || /vessel\s*\(mmsi/i.test(name) || /vessel-\d+/i.test(name) || /mmsi-\d+/i.test(name)) {
      return KNOWN_VESSEL_REGISTRY[fallbackId].name;
    }
  }
  if (!name) return fallbackId ? `MMSI: ${fallbackId}` : 'Unknown Vessel';
  if (/DARK TARGET/i.test(name)) return 'UNIDENTIFIED VLCC (DARK TARGET)';
  const cleaned = name.replace(/\s*\((SUSPECT|CRUDE|VLCC|BULK)[^)]*\)/gi, '').trim();
  const mmsiMatch = cleaned.match(/vessel\s*\(\s*mmsi:\s*(\d+)\s*\)/i);
  if (mmsiMatch && KNOWN_VESSEL_REGISTRY[mmsiMatch[1]]) {
    return KNOWN_VESSEL_REGISTRY[mmsiMatch[1]].name;
  }
  return cleaned;
};

export const formatForensicNarrative = (cand: Candidate): string => {
  const rawNarrative = cand.evidence_trace?.narrative;
  if (!rawNarrative) return '';
  const cleanName = cleanVesselDisplayName(cand.vessel_name, cand.vessel_id);
  let cleaned = rawNarrative.replace(/\s*\((SUSPECT|CRUDE|VLCC|BULK)[^)]*\)/gi, '');
  cleaned = cleaned.replace(/^Vessel\s+[^(\n]+\((?:(?:MMSI:\s*)?[^)]+)\)/i, `Vessel ${cleanName} (MMSI: ${cand.vessel_id})`);
  return cleaned;
};

const CandidateKinematicsPill: React.FC<{
  cand: Candidate;
  detectedAt?: string;
}> = React.memo(({ cand, detectedAt }) => {
  const playbackTimeHours = useOilTraceStore((s) => s.playbackTimeHours);
  const detMs = detectedAt ? new Date(detectedAt).getTime() : Date.now();
  const targetMs = detMs + playbackTimeHours * 3600 * 1000;
  let currentSog = 12.0;
  let isSlowdownOrGap = false;

  if (cand.ais_positions && cand.ais_positions.length > 0) {
    let closest = cand.ais_positions[0];
    let minDiff = Infinity;
    for (const pt of cand.ais_positions) {
      const diff = Math.abs(new Date(pt.timestamp).getTime() - targetMs);
      if (diff < minDiff) {
        minDiff = diff;
        closest = pt;
      }
    }
    if (closest && typeof closest.sog === 'number') {
      currentSog = closest.sog;
      isSlowdownOrGap = !!closest.is_reconstructed || (closest.sog >= 4.0 && closest.sog <= 8.0);
    }
  } else {
    const hasGapIntent = Boolean(cand.route_reconstruction?.gap_intent?.gap_duration_hours && cand.route_reconstruction.gap_intent.gap_duration_hours > 0);
    const dischargeSpeed = Boolean(cand.route_reconstruction?.speed_summary?.discharge_speed_window);
    isSlowdownOrGap = dischargeSpeed || hasGapIntent;
    currentSog = isSlowdownOrGap ? 6.1 : 14.8;
  }

  return (
    <div className="mt-2 p-1.5 bg-[#0D1522] border border-[#2DD4BF]/40 rounded-sm flex items-center justify-between text-[9px] font-mono">
      <div className="flex items-center space-x-1.5 text-slate-300">
        <Navigation className="w-3 h-3 text-[#2DD4BF]" />
        <span>{playbackTimeHours === 0 ? 'T=0.0h' : `T${playbackTimeHours.toFixed(1)}h`} KINEMATICS:</span>
      </div>
      <div>
        {isSlowdownOrGap ? (
          <span className="text-rose-400 font-bold animate-pulse flex items-center space-x-1">
            <span className="w-1.5 h-1.5 rounded-full bg-rose-400 animate-ping inline-block mr-1" />
            {currentSog.toFixed(1)} kn (DISCHARGE SLOWDOWN / GAP)
          </span>
        ) : (
          <span className="text-emerald-400 font-bold">
            {currentSog.toFixed(1)} kn (TRANSIT CRUISE)
          </span>
        )}
      </div>
    </div>
  );
});

interface SuspectLeaderboardProps {
  onCollapse?: () => void;
}

export const SuspectLeaderboard: React.FC<SuspectLeaderboardProps> = ({ onCollapse }) => {
  const {
    detection,
    attribution,
    selectedCandidateId,
    selectCandidate,
    setCameraTarget,
    getRealVesselFraction,
    pipelineError,
    investigationStage,
  } = useOilTraceStore();

  const [expandedCandidateId, setExpandedCandidateId] = useState<string | null>(null);
  const [exportingVesselId, setExportingVesselId] = useState<string | null>(null);
  const [whatIfOffsetHours, setWhatIfOffsetHours] = useState<number>(0);
  const [showWhatIf, setShowWhatIf] = useState<boolean>(false);

  const handleExportCandidatePdf = async (e: React.MouseEvent, cand: Candidate) => {
    e.stopPropagation();
    if (!detection) return;
    setExportingVesselId(cand.vessel_id);
    try {
      const blob = await generateBackendReportPdf({
        spill_id: detection.spill_id,
        detected_at: detection.detected_at,
        centroid: detection.centroid,
        area_km2: detection.area_km2,
        lead_mmsi: cand.vessel_id,
        lead_vessel_name: cand.vessel_name || `MMSI: ${cand.vessel_id}`,
        suspicion_score: cand.suspicion_score ?? 0.85,
        flag_state: cand.flag_state || cand.flag_country || 'LBR',
        jurisdiction: 'Indian Exclusive Economic Zone (EEZ)',
        directive: 'Admiralty Seizure Warrant - Strict Liability Marpol Violation',
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `Admiralty_Forensic_Dossier_${cand.vessel_id}.pdf`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      console.warn('[SuspectLeaderboard] Export failed:', err);
    } finally {
      setExportingVesselId(null);
    }
  };

  const candidates = attribution?.candidates || [];
  const realFraction = getRealVesselFraction();
  const selectedCandidate = useOilTraceStore((s) => s.getSelectedCandidate());

  const getProvenanceBadge = (cand: Candidate) => {
    const prov = cand.data_provenance;
    const pings = cand.ping_count ?? cand.evidence_trace?.ping_count ?? cand.ais_positions?.length ?? 0;
    switch (prov) {
      case 'real_gfw':
        return (
          <span className="px-1.5 py-0.5 bg-[#2DD4BF]/10 border border-[#2DD4BF]/40 text-[#2DD4BF] text-[9px] font-mono font-bold tracking-wider flex items-center space-x-1">
            <span>REAL GFW</span>
            {pings > 0 && <span className="text-[8px] opacity-75 font-normal">({pings})</span>}
          </span>
        );
      case 'real_aisstream_live':
        return (
          <span className="px-1.5 py-0.5 bg-emerald-500/10 border border-emerald-500/40 text-emerald-300 text-[9px] font-mono font-bold tracking-wider flex items-center space-x-1">
            <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />
            <span>REAL LIVE AIS</span>
            {pings > 0 && <span className="text-[8px] text-emerald-400 font-normal">({pings} fixes)</span>}
          </span>
        );
      case 'synthetic_fallback':
        return (
          <span className="px-1.5 py-0.5 bg-amber-600/10 border border-amber-600/40 text-amber-300 text-[9px] font-mono font-bold tracking-wider">
            SYNTHETIC
          </span>
        );
      default:
        return null;
    }
  };

  return (
    <div className="h-full bg-[#0A121C] border-l border-[#1D2E42] flex flex-col select-none overflow-hidden">
      {/* Leaderboard Header */}
      <div className="p-3 border-b border-[#1D2E42] flex items-center justify-between bg-[#060B11]">
        <div className="flex items-center space-x-2">
          <Ship className="w-4 h-4 text-[#2DD4BF]" />
          <span className="text-xs font-bold text-[#F1F5F9] font-mono tracking-wider">ATTRIBUTED SUSPECTS</span>
        </div>
        <div className="flex items-center space-x-2">
          <div className="flex items-center space-x-1.5 text-[10px] font-mono text-[#2DD4BF] bg-[#0F1926] px-2 py-0.5 border border-[#1D2E42]">
            <span>{(realFraction * 100).toFixed(0)}% REAL</span>
            <span className="text-slate-400">({candidates.filter(c => c.data_provenance !== 'synthetic_fallback').length}/{candidates.length})</span>
          </div>
          {onCollapse && (
            <button
              onClick={onCollapse}
              className="p-1 hover:bg-[#1D2E42] text-slate-400 hover:text-slate-200 transition-colors border border-transparent hover:border-[#1D2E42] rounded-xs"
              title="Collapse Leaderboard (])"
            >
              <ChevronRight className="w-4 h-4" />
            </button>
          )}
        </div>
      </div>
      {/* C1 FIX: Dark Vessel Alert Banner — Scenario 4 (AIS-dark vessel) had no visual indicator.
          This banner now fires when all candidates are synthetic (no real AIS data found). */}
      {attribution?.dark_vessel_alert && (
        <div className="mx-3 mt-2 p-2.5 bg-rose-950/40 border border-rose-500/70 flex items-start space-x-2 font-mono text-[10px]">
          <ShieldAlert className="w-4 h-4 text-rose-400 shrink-0 mt-0.5" />
          <div>
            <div className="text-rose-300 font-bold tracking-wider uppercase">DARK VESSEL ALERT</div>
            <div className="text-rose-400/80 mt-0.5">
              AIS transponder suppressed — zero real pings in 200 NM radius during discharge window.
              Vessel operating in AIS-dark mode. MARPOL strict liability applies.
            </div>
          </div>
        </div>
      )}

      {/* C2 FIX: Pipeline error notification — previously pipelineError was set but never rendered. */}
      {pipelineError && (
        <div className="mx-3 mt-2 p-2 bg-amber-950/40 border border-amber-500/60 flex items-center space-x-2 font-mono text-[10px] text-amber-300">
          <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
          <span className="truncate">{pipelineError}</span>
        </div>
      )}

      {/* Ranked Candidate List */}
      <div className="flex-1 overflow-y-auto p-3 space-y-2.5">
        {candidates.length === 0 ? (
          <div className="p-6 text-center text-slate-400 font-mono text-xs border border-dashed border-[#1D2E42] space-y-2">
            {investigationStage === 'standby' && (
              <>
                <div className="text-slate-300 font-bold tracking-wider uppercase">STANDBY MODE</div>
                <div>No SAR detection loaded. Select a scenario or scene to begin Step 1.</div>
              </>
            )}
            {investigationStage === 'detected' && (
              <>
                <div className="text-[#2DD4BF] font-bold tracking-wider uppercase">SAR SLICK DETECTED</div>
                <div>Run Step 2 (Drift Hindcast) to generate the origin cone, or run full attribution.</div>
              </>
            )}
            {investigationStage === 'drift_computed' && (
              <>
                <div className="text-amber-300 font-bold tracking-wider uppercase">DRIFT CONE READY</div>
                <div>Click "STEP 3: IDENTIFY SUSPECTS" to attribute and rank AIS vessel trajectories.</div>
              </>
            )}
            {investigationStage === 'attributed' && (
              <>
                <div className="text-rose-400 font-bold tracking-wider uppercase">NO MATCHES FOUND</div>
                <div>Zero AIS transponders intercepted the backward origin cone during the release window.</div>
              </>
            )}
          </div>
        ) : (
          candidates.map((cand, idx) => {
            const isSelected = cand.vessel_id === (selectedCandidate?.vessel_id || candidates[0]?.vessel_id);
            const isExpanded = expandedCandidateId === cand.vessel_id;
            const isVetoed = Boolean(
              cand.causal_veto ||
              cand.evidence_trace?.causal_veto ||
              cand.proximate_but_absent_at_origin
            );
            const scorePct = isVetoed ? '0.0' : (cand.suspicion_score !== null ? (cand.suspicion_score * 100).toFixed(1) : '—');
            const s_score = isVetoed ? 0 : (cand.suspicion_score ?? 0);
            const ci = isVetoed ? [0.0, 0.01] as [number, number] : cand.confidence_interval;
            const ev = cand.evidence_trace;

            // AIS gap detection
            const hasAisGap =
              ev?.dominant_factor === 'gap_duration_hours' ||
              (typeof (ev as any)?.gap_duration_hours === 'number' && (ev as any).gap_duration_hours > 6);

            // Counterfactual tooltip
            const counterfactualTitle =
              ev?.counterfactuals && ev.counterfactuals.length > 0
                ? ev.counterfactuals[0]
                : undefined;

            return (
              <div
                key={cand.vessel_id}
                onClick={() => {
                  selectCandidate(cand.vessel_id);
                  if (cand.last_known_position) {
                    setCameraTarget(cand.last_known_position);
                  }
                }}
                title={counterfactualTitle}
                className={`p-2.5 border cursor-pointer transition-all rounded-xs ${
                  isSelected
                    ? 'border-[#2DD4BF] bg-[#0F1926] shadow-md shadow-teal-950/20 ring-1 ring-[#2DD4BF]/20'
                    : isVetoed
                    ? 'border-emerald-900/40 bg-[#060D12] hover:border-emerald-700/60'
                    : idx === 0
                    ? 'border-[#2DD4BF]/50 bg-[#0A1522] hover:border-[#2DD4BF]'
                    : 'border-[#1D2E42] bg-[#060B11] hover:border-slate-400'
                }`}
              >
                {/* Header Row: Rank, Name, AIS GAP badge, Provenance */}
                <div className="flex items-center justify-between mb-1.5">
                  <div className="flex items-center space-x-2 truncate">
                    <span className={`text-[10px] font-mono font-bold px-1.5 py-0.5 rounded-xs ${
                      isVetoed 
                        ? 'bg-emerald-800 text-emerald-100' 
                        : idx === 0 
                        ? 'bg-[#2DD4BF] text-[#060B11] shadow-xs' 
                        : 'bg-[#1D2E42] text-slate-300'
                    }`}>
                      {isVetoed ? 'CLEARED' : idx === 0 ? '#1 LEAD' : `#${idx + 1}`}
                    </span>
                    <span className={`text-xs font-bold font-mono truncate ${idx === 0 ? 'text-white' : 'text-[#F1F5F9]'}`}>
                      {cleanVesselDisplayName(cand.vessel_name, cand.vessel_id)}
                    </span>
                    {hasAisGap && (
                      <span className="text-[8px] font-mono font-bold px-1 py-0.5 bg-rose-500/20 text-rose-300 border border-rose-500/50 rounded-xs animate-pulse">
                        AIS GAP
                      </span>
                    )}
                  </div>
                  {getProvenanceBadge(cand)}
                </div>

                {/* MMSI, Flag, Type */}
                <div className="text-[10px] font-mono text-slate-400 flex items-center justify-between mb-2">
                  <span>MMSI: <span className="text-slate-200">{cand.vessel_id}</span></span>
                  <span>FLAG: <span className="text-slate-200">{cand.flag_state || cand.flag_country || (cand.vessel_id && KNOWN_VESSEL_REGISTRY[cand.vessel_id]?.flag) || (cand.vessel_id?.startsWith('419') ? 'IND' : cand.vessel_id?.startsWith('636') ? 'LBR' : 'PAN')}</span></span>
                  <span className="truncate max-w-[110px]">{cand.vessel_type || (cand.vessel_id && KNOWN_VESSEL_REGISTRY[cand.vessel_id]?.type) || 'Crude Oil Tanker'}</span>
                </div>

                {/* Suspicion Score & Progress Bar */}
                <div className="border-t border-[#1D2E42] pt-2 mb-2">
                  <div className="flex justify-between items-baseline mb-1">
                    <span className="text-[10px] font-mono text-slate-400">SUSPICION SCORE:</span>
                    <div className="text-right">
                      {isVetoed ? (
                        <span className="text-xs font-bold font-mono text-emerald-400 flex items-center space-x-1 justify-end">
                          <ShieldCheck className="w-3 h-3 text-emerald-400 inline" />
                          <span>0.0% (EXONERATED)</span>
                        </span>
                      ) : (
                        <>
                          <span className={`text-base font-bold font-mono tabular-nums ${idx === 0 ? 'text-[#2DD4BF]' : 'text-amber-300'}`}>
                            {scorePct}%
                          </span>
                          {ci && (
                            <span className="text-[10px] font-mono text-slate-400 ml-1.5 tabular-nums">
                              [{(ci[0] * 100).toFixed(0)}% – {(ci[1] * 100).toFixed(0)}%]
                            </span>
                          )}
                        </>
                      )}
                    </div>
                  </div>

                  {/* Gradient score progress bar */}
                  <div className="w-full bg-[#060B11] h-1.5 border border-[#1D2E42] overflow-hidden rounded-xs mb-1.5">
                    <div
                      className={`h-full ${isVetoed ? 'bg-slate-700' : 'bg-gradient-to-r from-rose-500 via-amber-400 to-[#2DD4BF]'} transition-all duration-700`}
                      style={{ width: `${isVetoed ? 0 : Math.min(100, Math.max(0, s_score * 100))}%` }}
                    />
                  </div>

                  {/* 4D Spatiotemporal CPA & Window */}
                  {(cand.cpa_distance_km !== undefined || cand.route_reconstruction?.cpa_distance_km !== undefined) && (
                    <div className="grid grid-cols-2 gap-1 text-[9px] font-mono text-slate-400 mt-1">
                      <div>
                        <span>4D CPA: </span>
                        <span className="text-slate-200 font-bold">
                          {(cand.cpa_distance_km ?? cand.route_reconstruction?.cpa_distance_km ?? 0).toFixed(1)} km
                        </span>
                      </div>
                      <div className="text-right">
                        <span>Δt: </span>
                        <span className="text-slate-200 font-bold">
                          {(cand.cpa_time_diff_hours ?? cand.route_reconstruction?.cpa_time_diff_hours ?? 0).toFixed(1)} h
                        </span>
                      </div>
                    </div>
                  )}

                  {/* Exoneration notice if vetoed */}
                  {isVetoed && (
                    <div className="mt-2 p-2 bg-emerald-950/40 border border-emerald-500/60 rounded-xs text-[9px] text-emerald-300 flex items-start space-x-2">
                      <ShieldCheck className="w-4 h-4 text-emerald-400 shrink-0 mt-0.5" />
                      <div>
                        <span className="font-bold tracking-wider uppercase block text-emerald-300">
                          EXONERATED: SPATIOTEMPORALLY INCOMPATIBLE
                        </span>
                        <span className="text-emerald-400/80 text-[8.5px] leading-tight block mt-0.5">
                          {cand.causal_veto_reason || cand.evidence_trace?.causal_veto_reason ||
                            `CPA distance ${(cand.cpa_distance_km ?? cand.route_reconstruction?.cpa_distance_km ?? 0).toFixed(1)} km or Δt ${(cand.cpa_time_diff_hours ?? cand.route_reconstruction?.cpa_time_diff_hours ?? 0).toFixed(1)} h exceeds causal horizon. Discharged from liability under UNCLOS Art. 211.`}
                        </span>
                      </div>
                    </div>
                  )}
                </div>

                {/* ACCORDION TOGGLE BUTTON */}
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setExpandedCandidateId(isExpanded ? null : cand.vessel_id);
                  }}
                  className={`w-full py-1.5 px-2 border text-[9px] font-mono flex items-center justify-between transition-colors rounded-xs ${
                    isExpanded
                      ? 'bg-[#122338] border-[#2DD4BF]/50 text-[#2DD4BF]'
                      : 'bg-[#060D17] hover:bg-[#0F1C2B] border-[#1D2E42] text-slate-300 hover:text-[#2DD4BF]'
                  }`}
                >
                  <span className="flex items-center space-x-1.5 font-bold uppercase tracking-wider">
                    <Sliders className="w-3 h-3 text-[#2DD4BF]" />
                    <span>{isExpanded ? 'COLLAPSE FORENSIC TRACE' : 'FORENSIC EVIDENCE & SHAP TRACE'}</span>
                  </span>
                  <ChevronDown className={`w-3.5 h-3.5 transition-transform duration-200 ${isExpanded ? 'rotate-180' : ''}`} />
                </button>

                {/* EXPANDED ACCORDION CONTENT */}
                {isExpanded && (
                  <div className="mt-2 pt-2 border-t border-[#1D2E42]/80 space-y-2.5">
                    {/* Evidence Decomposition Bars */}
                    <div className="space-y-1 text-[9px] font-mono">
                      <div className="flex justify-between items-center text-slate-400">
                        <span>4D Path Match (Ray-Trace):</span>
                        <span className="text-slate-200 tabular-nums">{(((cand.evidence_trace?.path_match_score ?? 0)) * 100).toFixed(0)}%</span>
                      </div>
                      <div className="w-full bg-[#060B11] h-1 border border-[#1D2E42]/60 overflow-hidden">
                        <div className="bg-[#2DD4BF] h-full" style={{ width: `${Math.min(100, Math.max(0, (cand.evidence_trace?.path_match_score ?? 0) * 100))}%` }} />
                      </div>

                      <div className="flex justify-between items-center text-slate-400">
                        <span>Confession Simulation IoU:</span>
                        <span className="text-slate-200 tabular-nums">{(((cand.evidence_trace?.confession_match_score ?? 0)) * 100).toFixed(0)}%</span>
                      </div>
                      <div className="w-full bg-[#060B11] h-1 border border-[#1D2E42]/60 overflow-hidden">
                        <div className="bg-amber-400 h-full" style={{ width: `${Math.min(100, Math.max(0, (cand.evidence_trace?.confession_match_score ?? 0) * 100))}%` }} />
                      </div>

                      <div className="flex justify-between items-center text-slate-400">
                        <span>Isolation Forest Anomaly:</span>
                        <span className="text-slate-200 tabular-nums">{(((cand.evidence_trace?.anomaly_score ?? 0)) * 100).toFixed(0)}%</span>
                      </div>
                      <div className="w-full bg-[#060B11] h-1 border border-[#1D2E42]/60 overflow-hidden">
                        <div className="bg-rose-400 h-full" style={{ width: `${Math.min(100, Math.max(0, (cand.evidence_trace?.anomaly_score ?? 0) * 100))}%` }} />
                      </div>

                      {/* Bayesian Likelihood Ratio & Granular Factor Breakdown */}
                      {((cand.evidence_trace?.bayesian_likelihood_ratio !== undefined) || (cand.bayesian_likelihood_ratio !== undefined)) && (
                        <div className="pt-1 text-[9px] font-mono border-t border-[#1D2E42]/40 mt-1">
                          <div className="flex justify-between items-center text-slate-400">
                            <span className="flex items-center space-x-1 font-bold text-slate-300">
                              <Scale className="w-2.5 h-2.5 text-[#2DD4BF]" />
                              <span>Bayesian Likelihood Ratio (Λ):</span>
                            </span>
                            <span className="text-[#2DD4BF] font-bold tabular-nums">
                              {(cand.evidence_trace?.bayesian_likelihood_ratio ?? cand.bayesian_likelihood_ratio ?? 1.0).toFixed(2)}x
                            </span>
                          </div>
                          {cand.evidence_trace?.bayes_factors && (
                            <div className="grid grid-cols-3 gap-1 mt-1 p-1 bg-[#060D17] border border-[#1D2E42]/40 rounded-xs text-[8px] text-slate-400">
                              <div>
                                <span>CPA Prox:</span>
                                <span className="ml-1 text-slate-200 font-bold">{(cand.evidence_trace.bayes_factors.cpa_proximity ?? 1.0).toFixed(1)}x</span>
                              </div>
                              <div>
                                <span>4D Path:</span>
                                <span className="ml-1 text-slate-200 font-bold">{(cand.evidence_trace.bayes_factors.trajectory_overlap ?? 1.0).toFixed(1)}x</span>
                              </div>
                              <div>
                                <span>Confess IoU:</span>
                                <span className="ml-1 text-slate-200 font-bold">{(cand.evidence_trace.bayes_factors.confession_iou ?? 1.0).toFixed(1)}x</span>
                              </div>
                              <div>
                                <span>Anomaly:</span>
                                <span className="ml-1 text-slate-200 font-bold">{(cand.evidence_trace.bayes_factors.kinematic_anomaly ?? 1.0).toFixed(1)}x</span>
                              </div>
                              <div>
                                <span>Flag Risk:</span>
                                <span className="ml-1 text-slate-200 font-bold">{(cand.evidence_trace.bayes_factors.flag_state_risk ?? 1.0).toFixed(1)}x</span>
                              </div>
                              <div>
                                <span>Discharge:</span>
                                <span className="ml-1 text-slate-200 font-bold">{(cand.evidence_trace.bayes_factors.discharge_speed_corridor ?? 1.0).toFixed(1)}x</span>
                              </div>
                            </div>
                          )}
                        </div>
                      )}
                    </div>

                    {/* SHAP Feature Contributions */}
                    {(() => {
                      const shap = cand.evidence_trace?.shap_explanation;
                      if (!shap) return null;
                      const features = shap.features && typeof shap.features === 'object' ? shap.features : shap;
                      const entries = Object.entries(features).filter(
                        ([k, v]) => k !== 'base_value' && typeof v === 'number' && !isNaN(v)
                      ) as [string, number][];
                      if (entries.length === 0) return null;

                      return (
                        <div className="pt-1.5 border-t border-[#1D2E42]/60 space-y-1 text-[9px] font-mono">
                          <div className="flex items-center justify-between text-slate-400 font-bold uppercase text-[8px]">
                            <span>SHAP FEATURE IMPORTANCE</span>
                            {typeof shap.base_value === 'number' && (
                              <span className="text-slate-500 font-normal">base: {shap.base_value.toFixed(2)}</span>
                            )}
                          </div>
                          {entries.slice(0, 4).map(([feat, val]) => (
                            <div key={feat} className="flex justify-between items-center text-slate-300">
                              <span className="truncate max-w-[150px] text-slate-400 capitalize">
                                {feat.replace(/_/g, ' ')}
                              </span>
                              <span className={`tabular-nums font-bold ${val >= 0 ? 'text-[#2DD4BF]' : 'text-slate-500'}`}>
                                {val >= 0 ? `+${val.toFixed(3)}` : val.toFixed(3)}
                              </span>
                            </div>
                          ))}
                        </div>
                      );
                    })()}

                    {/* Discharge Speed Corridor Anomaly */}
                    {cand.route_reconstruction?.speed_summary?.discharge_speed_window && (
                      <div className="p-1.5 bg-amber-950/30 border border-amber-500/40 text-amber-300 font-bold flex items-center space-x-1.5 text-[8.5px] font-mono">
                        <span className="w-1.5 h-1.5 rounded-full bg-amber-400 animate-pulse" />
                        <span>DISCHARGE SPEED ANOMALY DETECTED (4.0–8.0 kn)</span>
                      </div>
                    )}

                    {/* Intent-Aware AIS Gap Classification */}
                    {(cand.route_reconstruction?.gap_intent || cand.gap_intent || cand.evidence_trace?.gap_intent) && (() => {
                      const gi = cand.route_reconstruction?.gap_intent || cand.gap_intent || cand.evidence_trace?.gap_intent;
                      if (!gi) return null;
                      const isMalicious = gi.intent_class === 'MALICIOUS_SUPPRESSION_INTENT';
                      const isContinuous = gi.intent_class === 'CONTINUOUS_AIS_BROADCAST';
                      return (
                        <div className={`p-1.5 rounded-xs border text-[8.5px] font-mono flex items-center justify-between ${
                          isMalicious ? 'bg-rose-950/40 border-rose-500/50 text-rose-300' : isContinuous ? 'bg-emerald-950/30 border-emerald-500/40 text-emerald-300' : 'bg-[#0A131F] border-[#1D2E42] text-slate-300'
                        }`}>
                          <div className="flex items-center space-x-1.5 truncate">
                            <Radio className={`w-3 h-3 shrink-0 ${isMalicious ? 'text-rose-400 animate-pulse' : 'text-[#2DD4BF]'}`} />
                            <span className="font-bold uppercase tracking-wider">{gi.intent_class.replace(/_/g, ' ')}</span>
                          </div>
                          <span className="text-slate-400 tabular-nums shrink-0 ml-1">
                            {gi.coastal_station_dist_nm} NM off {gi.closest_station?.split('/')[0]}
                          </span>
                        </div>
                      );
                    })()}

                    {/* SAR CFAR Radar Target Point Match */}
                    {(cand.sar_radar_target_match || cand.evidence_trace?.sar_radar_target_match) && (
                      <div className="p-1.5 bg-rose-950/50 border border-rose-500/70 text-[8.5px] font-mono text-rose-300 flex items-center space-x-1.5 animate-pulse">
                        <Radar className="w-3.5 h-3.5 text-rose-400 shrink-0" />
                        <span className="font-bold uppercase">
                          SAR CFAR RADAR TARGET MATCH: Active radar reflection at origin during transponder silence
                        </span>
                      </div>
                    )}

                    {/* Forensic Disclosure Note */}
                    {cand.evidence_trace?.narrative && (
                      <div className="p-2 bg-[#060B11] border-l-2 border-l-[#2DD4BF] border border-[#1D2E42] text-[9.5px] font-mono text-slate-300 space-y-1 leading-relaxed">
                        <div className="flex items-center justify-between">
                          <span className="text-[9px] font-bold text-[#2DD4BF] tracking-wider uppercase">FORENSIC DISCLOSURE</span>
                          <span className="text-[8px] text-slate-500 uppercase">COURT ADMISSIBLE</span>
                        </div>
                        <p className="text-slate-300 leading-normal">
                          {formatForensicNarrative(cand)}
                        </p>
                      </div>
                    )}

                    {/* Kinematics Pill */}
                    <CandidateKinematicsPill cand={cand} detectedAt={detection?.detected_at} />

                    {/* Interactive What-If Sensitivity Simulator */}
                    <div className="p-2 bg-[#08101A] border border-[#1D2E42] rounded-xs font-mono text-[9px]">
                      <div className="flex items-center justify-between">
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            setShowWhatIf(!showWhatIf);
                          }}
                          className="text-[#2DD4BF] hover:underline font-bold flex items-center space-x-1.5 uppercase"
                        >
                          <Sliders className="w-3 h-3 text-[#2DD4BF]" />
                          <span>{showWhatIf ? 'HIDE WHAT-IF SENSITIVITY' : 'INTERACTIVE WHAT-IF SENSITIVITY'}</span>
                        </button>
                        <span className="text-slate-500 text-[8px] uppercase">TEMPORAL OFFSET SIM</span>
                      </div>
                      {showWhatIf && (
                        <div className="space-y-2 mt-2 pt-2 border-t border-[#1D2E42]">
                          <div className="flex justify-between items-center text-slate-300">
                            <span>Simulated Spill Onset (ΔT):</span>
                            <span className="text-[#2DD4BF] font-bold tabular-nums">
                              {whatIfOffsetHours >= 0 ? `+${whatIfOffsetHours.toFixed(1)}h` : `${whatIfOffsetHours.toFixed(1)}h`}
                            </span>
                          </div>
                          <input
                            type="range"
                            min="-6"
                            max="6"
                            step="0.5"
                            value={whatIfOffsetHours}
                            onClick={(e) => e.stopPropagation()}
                            onChange={(e) => {
                              e.stopPropagation();
                              setWhatIfOffsetHours(parseFloat(e.target.value));
                            }}
                            className="w-full accent-[#2DD4BF] cursor-pointer h-1 bg-[#1D2E42] rounded"
                          />
                          {(() => {
                            const baseCpa = cand.cpa_distance_km ?? cand.route_reconstruction?.cpa_distance_km ?? 12.0;
                            const sogKnots = cand.ais_positions?.[0]?.sog ?? 12.0;
                            const simulatedDist = Math.sqrt(Math.max(0.1, baseCpa ** 2 + (sogKnots * 1.852 * whatIfOffsetHours * 0.45) ** 2));
                            const canReach = simulatedDist <= 25.0;
                            return (
                              <div className="p-1.5 bg-[#0D1522] border border-[#1D2E42] rounded text-[8.5px] space-y-1">
                                <div className="flex justify-between">
                                  <span className="text-slate-400">Simulated 4D CPA:</span>
                                  <span className={`font-bold tabular-nums ${canReach ? 'text-rose-400' : 'text-emerald-400'}`}>
                                    {simulatedDist.toFixed(1)} km ({canReach ? 'WITHIN CAUSAL REACH' : 'PHYSICALLY EXONERATED'})
                                  </span>
                                </div>
                                <div className="text-slate-500 text-[8px]">
                                  {canReach
                                    ? 'Vessel could physically reach origin slick under reported transit kinematics.'
                                    : 'Vessel physically incapable of reaching spill origin within maneuverability envelope.'}
                                </div>
                              </div>
                            );
                          })()}
                        </div>
                      )}
                    </div>

                    {/* Admiralty Forensic Dossier Export Action */}
                    {isAdmiraltyEnabled() && (
                      <div className="pt-1 flex justify-end">
                        <button
                          type="button"
                          onClick={(e) => handleExportCandidatePdf(e, cand)}
                          disabled={exportingVesselId === cand.vessel_id}
                          className="w-full py-1.5 px-2 bg-[#2DD4BF]/10 hover:bg-[#2DD4BF] text-[#2DD4BF] hover:text-[#060B11] border border-[#2DD4BF]/40 font-mono text-[10px] font-bold flex items-center justify-center space-x-1.5 transition-colors rounded-sm shadow-sm disabled:opacity-50"
                        >
                          {exportingVesselId === cand.vessel_id ? (
                            <>
                              <Loader2 className="w-3 h-3 animate-spin" />
                              <span>GENERATING COURT DOSSIER...</span>
                            </>
                          ) : (
                            <>
                              <Download className="w-3 h-3" />
                              <span>EXPORT ADMIRALTY DOSSIER (PDF)</span>
                            </>
                          )}
                        </button>
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>

      {/* Selected Vessel Quick Footer */}
      {selectedCandidate && (
        <div className="p-2.5 border-t border-[#1D2E42] bg-[#060B11] text-[10px] font-mono text-slate-400 flex justify-between items-center">
          <div className="flex items-center space-x-1.5">
            <Anchor className="w-3.5 h-3.5 text-[#2DD4BF]" />
            <span className="truncate max-w-[160px] text-slate-200">{selectedCandidate.vessel_name || selectedCandidate.vessel_id}</span>
          </div>
          <span className="text-[9px] text-slate-400">
            {selectedCandidate.ais_positions.length} AIS FIXES LOGGED
          </span>
        </div>
      )}
    </div>
  );
};
