import React, { useEffect, useState, Suspense, lazy } from 'react';
import { useOilTraceStore } from '../../store/useOilTraceStore';
import { TopBar } from '../layout/TopBar';
import { LeftSidebar } from '../layout/LeftSidebar';
import { ChevronRight, ChevronLeft } from 'lucide-react';

// Core Cockpit Components
import { SarTelemetryPanel } from '../telemetry/SarTelemetryPanel';
import { TacticalMap } from '../map/TacticalMap';
import { SuspectLeaderboard } from '../candidates/SuspectLeaderboard';
import { TemporalScrubber } from '../dock/TemporalScrubber';
import { PhysicsInspector } from '../physics/PhysicsInspector';
import { DossierModal } from '../export/DossierModal';
import { LookalikeDiagnosticModal } from '../analytics/LookalikeDiagnosticModal';

// Lazy-Loaded Tactical Drawer Screens
import { isTaskingEnabled, isAdmiraltyEnabled } from '../../config/features';

const ScenarioPickerScreen = lazy(() =>
  import('../scenarios/ScenarioPickerScreen').then((m) => ({ default: m.ScenarioPickerScreen }))
);
const ReportsScreen = lazy(() =>
  import('../reports/ReportsScreen').then((m) => ({ default: m.ReportsScreen }))
);
const ModelGovernanceScreen = lazy(() =>
  import('../settings/ModelGovernanceScreen').then((m) => ({ default: m.ModelGovernanceScreen }))
);
const LiveSurveillanceScreen = lazy(() =>
  import('../surveillance/LiveSurveillanceScreen').then((m) => ({ default: m.LiveSurveillanceScreen }))
);
const VesselsScreen = lazy(() =>
  import('../vessels/VesselsScreen').then((m) => ({ default: m.VesselsScreen }))
);

export const AppShell: React.FC = () => {
  const init = useOilTraceStore((s) => s.init);
  const activeScreen = useOilTraceStore((s) => s.activeScreen);
  const setActiveScreen = useOilTraceStore((s) => s.setActiveScreen);
  const togglePlayback = useOilTraceStore((s) => s.togglePlayback);
  const setPlaybackTime = useOilTraceStore((s) => s.setPlaybackTime);
  const isLeftPanelOpen = useOilTraceStore((s) => s.isLeftPanelOpen);
  const isRightPanelOpen = useOilTraceStore((s) => s.isRightPanelOpen);
  const toggleLeftPanel = useOilTraceStore((s) => s.toggleLeftPanel);
  const toggleRightPanel = useOilTraceStore((s) => s.toggleRightPanel);

  const [isDossierOpen, setIsDossierOpen] = useState(false);
  const [isDiagnosticOpen, setIsDiagnosticOpen] = useState(false);

  useEffect(() => {
    init();
  }, [init]);

  useEffect(() => {
    if (activeScreen === 'surveillance' && !isTaskingEnabled()) {
      setActiveScreen('overview');
    }
    if (activeScreen === 'reports' && !isAdmiraltyEnabled()) {
      setActiveScreen('overview');
    }
  }, [activeScreen, setActiveScreen]);

  // Global Tactical Keyboard Navigation Shortcuts
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      // Ignore keystrokes when typing into an input or textarea
      if (['INPUT', 'TEXTAREA'].includes((e.target as HTMLElement)?.tagName)) {
        return;
      }

      const curTime = useOilTraceStore.getState().playbackTimeHours;
      if (e.code === 'Space') {
        e.preventDefault();
        togglePlayback();
      } else if (e.code === 'ArrowLeft') {
        e.preventDefault();
        setPlaybackTime(Math.max(-48.0, curTime - 1.0));
      } else if (e.code === 'ArrowRight') {
        e.preventDefault();
        setPlaybackTime(Math.min(0.0, curTime + 1.0));
      } else if (e.code === 'BracketLeft' || e.key === '[') {
        e.preventDefault();
        toggleLeftPanel();
        setTimeout(() => window.dispatchEvent(new Event('resize')), 250);
      } else if (e.code === 'BracketRight' || e.key === ']') {
        e.preventDefault();
        toggleRightPanel();
        setTimeout(() => window.dispatchEvent(new Event('resize')), 250);
      } else if (e.code === 'Home') {
        e.preventDefault();
        setPlaybackTime(0.0);
      } else if (e.code === 'End') {
        e.preventDefault();
        setPlaybackTime(-48.0);
      } else if (e.code === 'Escape') {
        e.preventDefault();
        if (useOilTraceStore.getState().isPhysicsInspectorOpen) {
          useOilTraceStore.getState().togglePhysicsInspector(false);
        } else if (activeScreen !== 'overview') {
          setActiveScreen('overview');
        }
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [togglePlayback, setPlaybackTime, activeScreen, setActiveScreen, toggleLeftPanel, toggleRightPanel]);

  return (
    <div className="flex flex-col h-screen w-screen bg-[#060B11] text-[#F1F5F9] overflow-hidden select-none">
      {/* Top Bar — B3 FIX: Pass onDossierOpen so the Dossier button in TopBar can trigger the modal */}
      <TopBar onDossierOpen={() => setIsDossierOpen(true)} />

      {/* Body: Sidebar + Main Stage */}
      <div className="flex flex-1 overflow-hidden relative">
        {/* Left Sidebar */}
        <LeftSidebar />

        {/* ── RESPONSIVE FULL-BLEED MAP COCKPIT WITH DOCKABLE HUD PANELS ── */}
        <div className="flex-1 flex flex-col overflow-hidden min-w-0 relative">
          <div className="flex-1 flex overflow-hidden relative">
            {/* Left Telemetry HUD Panel (Collapsible, Smooth slide) */}
            <div
              className={`transition-all duration-300 ease-in-out h-full shrink-0 relative z-10 flex ${
                isLeftPanelOpen ? 'w-[280px] lg:w-[310px] xl:w-[330px]' : 'w-0'
              }`}
            >
              <div className="w-[280px] lg:w-[310px] xl:w-[330px] h-full overflow-hidden">
                <SarTelemetryPanel
                  onDiagnosticOpen={() => setIsDiagnosticOpen(true)}
                  onCollapse={() => {
                    toggleLeftPanel(false);
                    setTimeout(() => window.dispatchEvent(new Event('resize')), 250);
                  }}
                />
              </div>
            </div>

            {/* Collapsed Left Floating Quick-Expand Pill */}
            {!isLeftPanelOpen && (
              <button
                onClick={() => {
                  toggleLeftPanel(true);
                  setTimeout(() => window.dispatchEvent(new Event('resize')), 250);
                }}
                className="absolute top-3 left-3 z-30 px-2.5 py-1.5 bg-[#0D1522]/95 hover:bg-[#1E2C3F] border border-[#1E2C3F] hover:border-[#2DD4BF] text-slate-200 text-xs font-mono font-bold flex items-center space-x-1.5 backdrop-blur-md shadow-xl rounded-sm transition-all cursor-pointer group"
                title="Expand SAR Telemetry Panel (Hotkey: [ )"
              >
                <ChevronRight className="w-3.5 h-3.5 text-[#2DD4BF] group-hover:translate-x-0.5 transition-transform" />
                <span>SAR TELEMETRY</span>
                <span className="text-[9px] text-slate-500 font-mono ml-1">[</span>
              </button>
            )}

            {/* Center Hero Column: MapLibre Tactical Canvas */}
            <div className="flex-1 h-full relative min-w-0">
              <TacticalMap />
              <PhysicsInspector />
            </div>

            {/* Collapsed Right Floating Quick-Expand Pill */}
            {!isRightPanelOpen && (
              <button
                onClick={() => {
                  toggleRightPanel(true);
                  setTimeout(() => window.dispatchEvent(new Event('resize')), 250);
                }}
                className="absolute top-3 right-3 z-30 px-2.5 py-1.5 bg-[#0D1522]/95 hover:bg-[#1E2C3F] border border-[#1E2C3F] hover:border-[#2DD4BF] text-slate-200 text-xs font-mono font-bold flex items-center space-x-1.5 backdrop-blur-md shadow-xl rounded-sm transition-all cursor-pointer group"
                title="Expand Attributed Suspects Panel (Hotkey: ] )"
              >
                <span className="text-[9px] text-slate-500 font-mono mr-1">]</span>
                <span>ATTRIBUTED SUSPECTS</span>
                <ChevronLeft className="w-3.5 h-3.5 text-[#2DD4BF] group-hover:-translate-x-0.5 transition-transform" />
              </button>
            )}

            {/* Right Suspect Leaderboard HUD Panel (Collapsible, Smooth slide) */}
            <div
              className={`transition-all duration-300 ease-in-out h-full shrink-0 relative z-10 flex ${
                isRightPanelOpen ? 'w-[320px] lg:w-[360px] xl:w-[390px]' : 'w-0'
              }`}
            >
              <div className="w-[320px] lg:w-[360px] xl:w-[390px] h-full overflow-hidden">
                <SuspectLeaderboard
                  onCollapse={() => {
                    toggleRightPanel(false);
                    setTimeout(() => window.dispatchEvent(new Event('resize')), 250);
                  }}
                />
              </div>
            </div>
          </div>

          {/* Bottom Temporal Scrubber Dock */}
          <TemporalScrubber />
        </div>

        {/* ── SECONDARY SLIDE-OVER TACTICAL DRAWERS (Preserves Map Context) ── */}
        {activeScreen !== 'overview' && (
          <>
            {/* Backdrop click to dismiss */}
            <div
              onClick={() => setActiveScreen('overview')}
              className="absolute inset-0 z-30 bg-black/50 backdrop-blur-[2px] transition-opacity duration-200"
            />

            {/* Slide-over Drawer Pane */}
            <div className="absolute inset-y-0 right-0 w-full max-w-5xl z-40 bg-[#060B11]/98 border-l border-[#1E2C3F] backdrop-blur-2xl shadow-2xl flex flex-col animate-in slide-in-from-right duration-200">
              {/* Drawer Header with Breadcrumb and Tactical Close */}
              <div className="p-3 bg-[#0A121C] border-b border-[#1E2C3F] flex justify-between items-center px-6 shrink-0">
                <div className="flex items-center space-x-2.5">
                  <span className="w-2 h-2 rounded-full bg-[#2DD4BF] animate-pulse" />
                  <span className="font-mono text-xs font-bold text-[#2DD4BF] tracking-wider uppercase">
                    {activeScreen === 'scenarios' && 'Incident Scenario Archive'}
                    {activeScreen === 'reports' && isAdmiraltyEnabled() && 'Admiralty Court Evidence Archive & Audit Ledger'}
                    {activeScreen === 'governance' && 'Model Governance & Checkpoint Benchmarks'}
                    {activeScreen === 'surveillance' && isTaskingEnabled() && 'Satellite Tasking & Intercept Radar'}
                    {activeScreen === 'vessels' && 'Vessel Registry & 4D Trajectories'}
                  </span>
                </div>
                <button
                  onClick={() => setActiveScreen('overview')}
                  className="px-3 py-1 bg-[#1E2C3F] hover:bg-[#2DD4BF] hover:text-[#060B11] text-slate-200 font-mono text-xs font-bold transition-colors rounded-sm flex items-center space-x-1.5"
                >
                  <span>✕ Return to Cockpit (ESC)</span>
                </button>
              </div>

              {/* Drawer Body Screen */}
              <div className="flex-1 overflow-hidden">
                <Suspense
                  fallback={
                    <div className="h-full w-full flex items-center justify-center p-8 bg-[#060B11] font-mono text-xs text-slate-400 space-x-2">
                      <div className="w-4 h-4 border-2 border-[#2DD4BF] border-t-transparent rounded-full animate-spin" />
                      <span>INITIALIZING TACTICAL MODULE...</span>
                    </div>
                  }
                >
                  {activeScreen === 'scenarios' && <ScenarioPickerScreen />}
                  {activeScreen === 'reports' && isAdmiraltyEnabled() && <ReportsScreen />}
                  {activeScreen === 'governance' && <ModelGovernanceScreen />}
                  {activeScreen === 'surveillance' && isTaskingEnabled() && <LiveSurveillanceScreen />}
                  {activeScreen === 'vessels' && <VesselsScreen />}
                </Suspense>
              </div>
            </div>
          </>
        )}
      </div>

      {/* Dossier Modal */}
      <DossierModal isOpen={isDossierOpen} onClose={() => setIsDossierOpen(false)} />

      {/* Lookalike Radar Diagnostic Modal */}
      <LookalikeDiagnosticModal isOpen={isDiagnosticOpen} onClose={() => setIsDiagnosticOpen(false)} />
    </div>
  );
};
