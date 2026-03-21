/**
 * useAssistant.js
 *
 * React hook for interacting with the Secretary assistant over the
 * Electron IPC bridge.  Exposes `ask`, `interrupt`, and `reset`
 * methods plus reactive `loading`, `response`, and `error` state.
 *
 * Usage:
 *   const { ask, interrupt, reset, response, loading, error } = useAssistant();
 */

import { useState, useCallback, useRef } from 'react';

// ---------------------------------------------------------------------------
// Bridge helper — replace with your actual ipcRenderer / bridge adapter
// ---------------------------------------------------------------------------

/** Send a request to the Python bridge and await the response. */
async function bridgeCall(method, params = {}) {
  if (typeof window !== 'undefined' && window.electronBridge) {
    return window.electronBridge.call(method, params);
  }
  // Fallback: direct HTTP if running outside Electron (dev mode)
  const res = await fetch('/bridge', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ method, params }),
  });
  if (!res.ok) throw new Error(`Bridge HTTP error ${res.status}`);
  return res.json();
}

// ---------------------------------------------------------------------------
// Hook
// ---------------------------------------------------------------------------

/**
 * @returns {{
 *   ask: (prompt: string, options?: object) => Promise<void>,
 *   interrupt: () => Promise<void>,
 *   reset: () => Promise<void>,
 *   response: string | null,
 *   loading: boolean,
 *   error: string | null,
 *   clearError: () => void,
 * }}
 */
export function useAssistant() {
  const [response, setResponse] = useState(null);
  const [loading, setLoading]   = useState(false);
  const [error, setError]       = useState(null);
  const abortRef = useRef(false);

  /**
   * Send a prompt to the assistant.
   *
   * @param {string} prompt — Natural-language request.
   * @param {object} [options]
   * @param {boolean} [options.usePersona]
   * @param {string}  [options.personaMode]
   * @param {string}  [options.source='gui']
   */
  const ask = useCallback(async (prompt, options = {}) => {
    setLoading(true);
    setError(null);
    abortRef.current = false;

    try {
      const result = await bridgeCall('ask_secretary', {
        prompt,
        use_persona:  options.usePersona  ?? true,
        persona_mode: options.personaMode ?? null,
        source:        options.source      ?? 'gui',
      });

      if (!abortRef.current) {
        setResponse(result?.reply ?? result?.response ?? JSON.stringify(result));
      }
    } catch (err) {
      if (!abortRef.current) {
        setError(err?.message ?? String(err));
      }
    } finally {
      if (!abortRef.current) {
        setLoading(false);
      }
    }
  }, []);

  /** Interrupt the current assistant generation. */
  const interrupt = useCallback(async () => {
    abortRef.current = true;
    setLoading(false);
    try {
      await bridgeCall('assistant_interrupt');
    } catch (_) {
      // Interrupt failures are silently ignored
    }
  }, []);

  /** Reset the assistant session (clears context + in-memory history). */
  const reset = useCallback(async () => {
    setResponse(null);
    setError(null);
    try {
      await bridgeCall('assistant_reset_session');
    } catch (err) {
      setError(err?.message ?? String(err));
    }
  }, []);

  const clearError = useCallback(() => setError(null), []);

  return { ask, interrupt, reset, response, loading, error, clearError };
}

export default useAssistant;
