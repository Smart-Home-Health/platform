/*
 * Smart Home Health
 * Copyright (C) 2026 John Carty
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU Affero General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU Affero General Public License for more details.
 *
 * You should have received a copy of the GNU Affero General Public License
 * along with this program.  If not, see <https://www.gnu.org/licenses/>.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import config, { apiFetch } from '../../../config';

export function useReportRequest(endpoint, params, debounceMs = 0) {
  const url = params?.patient_id == null ? null
    : `${config.apiUrl}/api/reports/${endpoint}?${new URLSearchParams(params)}`;
  // Gate the entire result during render, before effect cleanup. Object identity
  // distinguishes a return to A from the original A request (A → B → A).
  const request = useMemo(() => url && { url, debounceMs }, [url, debounceMs]);
  const [result, setResult] = useState(null);
  const current = result?.request === request ? result : null;

  useEffect(() => {
    setResult(null);
    if (!request) return;
    const controller = new AbortController();
    const { signal } = controller;
    async function load() {
      try {
        const res = await apiFetch(request.url, { signal });
        if (!res.ok) {
          const body = await res.json().catch(() => ({}));
          throw new Error(body.detail || `Server error ${res.status}`);
        }
        const data = await res.json();
        if (!signal.aborted) setResult({ request, data, signal });
      } catch (err) {
        if (!signal.aborted) setResult({ request, error: err?.message || 'Could not load report' });
      }
    }
    let timer;
    if (request.debounceMs) timer = setTimeout(load, request.debounceMs);
    else load();
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [request]);

  // The browser may finish a share after the user has moved to another report.
  const setShared = useCallback(shared => {
    if (!current?.data || current.signal.aborted) return;
    setResult(prev => prev === current ? { ...prev, shared } : prev);
  }, [current]);

  return {
    data: current?.data,
    error: current?.error,
    loading: !!request && !current,
    shared: current?.shared,
    setShared,
  };
}