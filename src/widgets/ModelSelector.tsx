import * as React from 'react';
import { useState, useEffect, useCallback } from 'react';
import { listModels, ModelInfo } from '../services/api';

interface ModelSelectorProps {
  value: string;
  effort: string | null;
  onChange: (modelId: string, effort: string | null) => void;
}

/** Shown only if the very first fetch fails (e.g. server briefly down). */
const FALLBACK_EFFORTS = ['low', 'medium', 'high', 'xhigh', 'max'];
const OFFLINE_FALLBACK: ModelInfo[] = [
  { id: 'claude-opus-5-5', name: 'Claude Opus 5.5', tier: 'opus', efforts: FALLBACK_EFFORTS },
  { id: 'claude-sonnet-5-5', name: 'Claude Sonnet 5.5', tier: 'sonnet', efforts: FALLBACK_EFFORTS },
  { id: 'claude-haiku-5-5', name: 'Claude Haiku 5.5', tier: 'haiku', efforts: FALLBACK_EFFORTS },
];

// Preferred default reasoning level. Falls back to the strongest level a model
// supports below this if it doesn't offer "high".
const PREFERRED_EFFORT = 'high';

const EFFORT_LABELS: Record<string, string> = {
  low: 'Low',
  medium: 'Medium',
  high: 'High',
  xhigh: 'Extra High',
  max: 'Max',
  ultra: 'Ultra',
};

const effortLabel = (e: string): string => EFFORT_LABELS[e] || e;

/** Pick the default effort for a model: "high" when offered, else the last. */
export function defaultEffortFor(m: ModelInfo | undefined): string | null {
  if (!m || !m.efforts || m.efforts.length === 0) return null;
  return m.efforts.includes(PREFERRED_EFFORT)
    ? PREFERRED_EFFORT
    : m.efforts[m.efforts.length - 1];
}

// Re-fetch cadence for a long-lived panel. The backend caches discovery for
// 30 min, so polling every 15 min means new model releases appear in the
// dropdown within ~45 min of release — no tab reload.
const REFRESH_INTERVAL_MS = 15 * 60 * 1000;

export function ModelSelector({
  value,
  effort,
  onChange,
}: ModelSelectorProps): React.ReactElement {
  const [models, setModels] = useState<ModelInfo[]>([]);

  const reconcile = useCallback(
    (list: ModelInfo[]) => {
      setModels(list);
      if (list.length === 0) return;
      // If the selected model is gone (renamed/retired/stale default), or no
      // effort is chosen yet, snap to a sensible selection.
      const current = list.find(m => m.id === value);
      if (!current) {
        onChange(list[0].id, defaultEffortFor(list[0]));
        return;
      }
      const supported = current.efforts || [];
      if (supported.length > 0 && (!effort || !supported.includes(effort))) {
        onChange(current.id, defaultEffortFor(current));
      }
    },
    [value, effort, onChange]
  );

  const refresh = useCallback(() => {
    listModels()
      .then(ms => {
        if (ms && ms.length > 0) reconcile(ms);
      })
      .catch(() => {
        // Never clobber a previously fetched live list with the fallback —
        // only seed it when we have nothing at all.
        setModels(prev => (prev.length > 0 ? prev : OFFLINE_FALLBACK));
      });
  }, [reconcile]);

  useEffect(() => {
    refresh();
    const id = setInterval(refresh, REFRESH_INTERVAL_MS);
    const onVisible = () => {
      if (document.visibilityState === 'visible') refresh();
    };
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      clearInterval(id);
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, [refresh]);

  const handleChange = useCallback(
    (e: React.ChangeEvent<HTMLSelectElement>) => {
      // Option values are "<modelId>|<effort>"; effort may be empty.
      const [modelId, eff] = e.target.value.split('|');
      onChange(modelId, eff || null);
    },
    [onChange]
  );

  return (
    <div className="pr-model-selector">
      <label className="pr-label">Model &amp; reasoning</label>
      <select
        className="pr-select"
        value={`${value}|${effort || ''}`}
        onChange={handleChange}
      >
        {models.map(m =>
          m.efforts && m.efforts.length > 0 ? (
            <optgroup key={m.id} label={m.name}>
              {m.efforts.map(e => (
                <option key={`${m.id}|${e}`} value={`${m.id}|${e}`}>
                  {m.name} · {effortLabel(e)}
                </option>
              ))}
            </optgroup>
          ) : (
            <option key={m.id} value={`${m.id}|`}>
              {m.name}
            </option>
          )
        )}
      </select>
    </div>
  );
}
