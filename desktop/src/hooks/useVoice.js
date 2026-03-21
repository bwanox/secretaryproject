/**
 * useVoice.js
 *
 * React hook for controlling the voice input/output subsystem through
 * the Secretary bridge.  Exposes `start`, `stop`, `listDevices`, and
 * reactive `listening`, `transcript`, and `error` state.
 *
 * Usage:
 *   const { start, stop, listDevices, listening, transcript, error } = useVoice();
 */

import { useState, useCallback, useEffect, useRef } from 'react';

// ---------------------------------------------------------------------------
// Bridge helper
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
 *   start:       (options?: object) => Promise<void>,
 *   stop:        () => Promise<void>,
 *   listDevices: () => Promise<Array<object>>,
 *   listening:   boolean,
 *   transcript:  string,
 *   devices:     Array<object>,
 *   error:       string | null,
 * }}
 */
export function useVoice() {
  const [listening, setListening] = useState(false);
  const [transcript, setTranscript] = useState('');
  const [devices, setDevices]     = useState([]);
  const [error, setError]         = useState(null);

  // Clean up if the component unmounts while listening
  const listeningRef = useRef(false);

  useEffect(() => {
    listeningRef.current = listening;
  }, [listening]);

  useEffect(() => {
    // Subscribe to bridge voice events if available
    let unsub;
    if (typeof window !== 'undefined' && window.electronBridge?.on) {
      unsub = window.electronBridge.on('voice_transcript', (data) => {
        setTranscript((prev) => prev + (data?.text ?? ''));
      });
    }
    return () => {
      if (typeof unsub === 'function') unsub();
      // Ensure voice is stopped on unmount
      if (listeningRef.current) {
        bridgeCall('voice_stop').catch(() => {});
      }
    };
  }, []);

  /**
   * Start voice listening.
   *
   * @param {object} [options]
   * @param {string} [options.deviceId] — Specific audio device ID.
   * @param {number} [options.wakeSensitivity=0.5] — Wake-word detection threshold.
   * @param {boolean} [options.continuous=false] — Keep listening between utterances.
   */
  const start = useCallback(async (options = {}) => {
    setError(null);
    setTranscript('');
    try {
      await bridgeCall('voice_start', {
        device_id:        options.deviceId       ?? null,
        wake_sensitivity: options.wakeSensitivity ?? 0.5,
        continuous:       options.continuous       ?? false,
      });
      setListening(true);
    } catch (err) {
      setError(err?.message ?? String(err));
    }
  }, []);

  /** Stop voice listening. */
  const stop = useCallback(async () => {
    try {
      await bridgeCall('voice_stop');
    } catch (err) {
      setError(err?.message ?? String(err));
    } finally {
      setListening(false);
    }
  }, []);

  /**
   * Fetch available audio input devices.
   *
   * @returns {Promise<Array<{id: string, name: string}>>}
   */
  const listDevices = useCallback(async () => {
    try {
      const res = await bridgeCall('voice_list_devices');
      const list = res?.devices ?? res?.result ?? [];
      setDevices(list);
      return list;
    } catch (err) {
      setError(err?.message ?? String(err));
      return [];
    }
  }, []);

  return { start, stop, listDevices, listening, transcript, devices, error };
}

export default useVoice;
