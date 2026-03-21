/**
 * useAutomation.js
 *
 * React hook for running automation tasks through the Secretary bridge.
 * Exposes `runPrompt`, `runAction`, and `generateCommand` methods.
 *
 * Usage:
 *   const { runPrompt, runAction, generateCommand, result, loading, error } = useAutomation();
 */

import { useState, useCallback } from 'react';

// ---------------------------------------------------------------------------
// Bridge helper (shared with useAssistant)
// ---------------------------------------------------------------------------

async function bridgeCall(method, params = {}) {
  if (typeof window !== 'undefined' && window.electronBridge) {
    return window.electronBridge.call(method, params);
  }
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
 *   runPrompt:       (prompt: string, options?: object) => Promise<void>,
 *   runAction:       (command: object) => Promise<void>,
 *   generateCommand: (prompt: string) => Promise<string | null>,
 *   result:          object | null,
 *   loading:         boolean,
 *   error:           string | null,
 *   clearResult:     () => void,
 * }}
 */
export function useAutomation() {
  const [result, setResult]   = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError]     = useState(null);

  /**
   * Run an automation task described in natural language.
   *
   * @param {string} prompt — Natural language automation request.
   * @param {object} [options]
   * @param {'auto'|'agent'|'direct'} [options.mode='auto']
   *   Force a specific execution path.
   */
  const runPrompt = useCallback(async (prompt, options = {}) => {
    setLoading(true);
    setError(null);
    setResult(null);
    try {
      const res = await bridgeCall('automation_run_prompt', {
        prompt,
        mode: options.mode ?? 'auto',
      });
      setResult(res);
    } catch (err) {
      setError(err?.message ?? String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  /**
   * Run a single, pre-built automation command object.
   *
   * @param {object} command — A command dict as produced by `generateCommand`.
   *   Example: { action: 'open_app', app_name: 'Safari' }
   */
  const runAction = useCallback(async (command) => {
    setLoading(true);
    setError(null);
    setResult(null);
    try {
      const res = await bridgeCall('automation_run', { command });
      setResult(res);
    } catch (err) {
      setError(err?.message ?? String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  /**
   * Ask the LLM to generate a command dict from a natural-language description.
   * Does NOT execute the command — useful for confirming before running.
   *
   * @param {string} prompt
   * @returns {Promise<string | null>} JSON string of the generated command.
   */
  const generateCommand = useCallback(async (prompt) => {
    setLoading(true);
    setError(null);
    try {
      const res = await bridgeCall('automation_generate', { prompt });
      return res?.command ?? res?.result ?? null;
    } catch (err) {
      setError(err?.message ?? String(err));
      return null;
    } finally {
      setLoading(false);
    }
  }, []);

  const clearResult = useCallback(() => {
    setResult(null);
    setError(null);
  }, []);

  return { runPrompt, runAction, generateCommand, result, loading, error, clearResult };
}

export default useAutomation;
