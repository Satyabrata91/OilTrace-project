/**
 * OilTrace Tactical Feature Configuration & Modularity Flags
 *
 * Use this file to enable or disable features for tactical demonstrations,
 * operational evaluation, or high-throughput surveillance modes.
 */

// ============================================================================
// SATELLITE TASKING & SQUADRON INTERCEPT MODULE
// ============================================================================
// Set to `true` to enable the "Tasking" sidebar button and drawer screen.
// Set to `false` (default for streamlined evaluation) to keep focus on
// the core detection + drift + attribution flow without extra complexity.
export const ENABLE_TASKING: boolean = false;

/**
 * Returns whether the Satellite Tasking module is currently active.
 *
 * Supports dynamic runtime overrides:
 * 1. URL parameter: `http://localhost:3000/?tasking=true` or `?tasking=false`
 * 2. LocalStorage override: `localStorage.setItem('oiltrace_enable_tasking', 'true')`
 * 3. Default constant: `ENABLE_TASKING`
 */
export const isTaskingEnabled = (): boolean => {
  if (typeof window !== 'undefined') {
    // 1. Check URL query parameters (e.g. ?tasking=true)
    const params = new URLSearchParams(window.location.search);
    if (params.get('tasking') === 'true') return true;
    if (params.get('tasking') === 'false') return false;

    // 2. Check localStorage
    const stored = localStorage.getItem('oiltrace_enable_tasking');
    if (stored === 'true') return true;
    if (stored === 'false') return false;
  }

  // 3. Fallback to default setting
  return ENABLE_TASKING;
};

// ============================================================================
// ADMIRALTY COURT ARCHIVE & STATUTORY AUDIT LEDGER MODULE
// ============================================================================
// Set to `true` to enable the "Admiralty" sidebar button, dossier drawer, and export buttons.
// Set to `false` (default for streamlined evaluation) to keep focus
// on detection, drift physics, and attribution results.
export const ENABLE_ADMIRALTY: boolean = false;

/**
 * Returns whether the Admiralty Court Archive module is currently active.
 *
 * Supports dynamic runtime overrides:
 * 1. URL parameter: `http://localhost:3000/?admiralty=true` or `?admiralty=false`
 * 2. LocalStorage override: `localStorage.setItem('oiltrace_enable_admiralty', 'true')`
 * 3. Default constant: `ENABLE_ADMIRALTY`
 */
export const isAdmiraltyEnabled = (): boolean => {
  if (typeof window !== 'undefined') {
    // 1. Check URL query parameters (e.g. ?admiralty=true)
    const params = new URLSearchParams(window.location.search);
    if (params.get('admiralty') === 'true') return true;
    if (params.get('admiralty') === 'false') return false;

    // 2. Check localStorage
    const stored = localStorage.getItem('oiltrace_enable_admiralty');
    if (stored === 'true') return true;
    if (stored === 'false') return false;
  }

  // 3. Fallback to default setting
  return ENABLE_ADMIRALTY;
};
