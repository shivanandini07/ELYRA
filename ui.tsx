import { ReactNode, useEffect, useState } from "react";
import { api } from "./api";

export const Card = ({
  title,
  children,
  action,
  interactive,
  className = "",
}: {
  title?: string;
  children: ReactNode;
  action?: ReactNode;
  interactive?: boolean;
  className?: string;
}) => (
  <div className={`card${interactive ? " interactive" : ""}${className ? " " + className : ""}`}>
    {(title || action) && (
      <div className="card-head">
        {title && <h3>{title}</h3>}
        {action}
      </div>
    )}
    {children}
  </div>
);

export const Stat = ({
  label,
  value,
  hint,
  onClick,
}: {
  label: string;
  value: ReactNode;
  hint?: string;
  onClick?: () => void;
}) => (
  <div
    className={`card stat${onClick ? " interactive" : ""}`}
    onClick={onClick}
    style={onClick ? { cursor: "pointer" } : undefined}
  >
    <div className="l">{label}</div>
    <div className="v">{value}</div>
    {hint && <div className="hint">{hint}</div>}
  </div>
);

export const Badge = ({
  children,
  fill,
  alt,
  soft,
}: {
  children: ReactNode;
  fill?: boolean;
  alt?: boolean;
  soft?: boolean;
}) => (
  <span className={"badge" + (fill ? " fill" : "") + (alt ? " alt" : "") + (soft ? " soft" : "")}>
    {children}
  </span>
);

export const Bar = ({
  value,
  max,
  blue,
  limitPct,
}: {
  value: number;
  max: number;
  blue?: boolean;
  limitPct?: number;
}) => (
  <div className="bar-wrap">
    <div className={"bar" + (blue ? " blue" : "")}>
      <i style={{ width: `${max ? Math.min(100, Math.max(0, (100 * value) / max)) : 0}%` }} />
    </div>
    {limitPct !== undefined && max > 0 && (
      <div
        className="bar-limit"
        title={`Limit: ${limitPct}%`}
        style={{ left: `${Math.min(100, Math.max(0, (100 * limitPct) / max))}%` }}
      />
    )}
  </div>
);

export const Head = ({ title, sub, children }: { title: string; sub?: string; children?: ReactNode }) => (
  <div className="head">
    <div>
      <h1>{title}</h1>
      {sub && <div className="sub">{sub}</div>}
    </div>
    <div className="row">{children}</div>
  </div>
);

export function useApi<T>(path: string | null, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [nonce, setNonce] = useState(0);

  useEffect(() => {
    if (!path) {
      setData(null);
      setError(null);
      setLoading(false);
      return;
    }
    let live = true;
    setLoading(true);
    api<T>(path)
      .then((d) => live && (setData(d), setError(null)))
      .catch((e) => live && setError(String(e)))
      .finally(() => live && setLoading(false));
    return () => {
      live = false;
    };
  }, [path, nonce, ...deps]); // eslint-disable-line react-hooks/exhaustive-deps

  return { data, error, loading, refetch: () => setNonce((n) => n + 1) };
}

export function Loading({ error, loading }: { error: string | null; loading: boolean }) {
  if (error) {
    return (
      <div className="note" style={{ marginBottom: 14 }}>
        Could not reach the ELYRA API: {error}. Start it with <span className="mono">python main.py --serve</span>.
      </div>
    );
  }
  return loading ? (
    <div className="muted" style={{ marginBottom: 12 }}>
      Loading live records from ELYRA…
    </div>
  ) : null;
}

export function CaseSelect({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const { data } = useApi<{ items: any[] }>("/requests?limit=500");
  return (
    <select aria-label="Select case" value={value} onChange={(e) => onChange(e.target.value)} style={{ maxWidth: 380 }}>
      {(data?.items ?? []).map((r) => (
        <option key={r.case_id} value={r.case_id}>
          {r.case_id} · {r.client ?? r.campaign_id} · {r.objective}
        </option>
      ))}
    </select>
  );
}

export function Mini({
  rows,
  cols,
  onRowClick,
  selectedKey,
  rowKey,
  empty = "No records.",
}: {
  rows: any[];
  cols: { k: string; h: string; f?: (r: any) => ReactNode }[];
  onRowClick?: (r: any) => void;
  selectedKey?: string;
  rowKey?: (r: any) => string;
  empty?: string;
}) {
  if (!rows.length) return <div className="muted">{empty}</div>;
  return (
    <div className="scroll">
      <table>
        <thead>
          <tr>
            {cols.map((c) => (
              <th key={c.k}>{c.h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => {
            const k = rowKey ? rowKey(r) : String(i);
            const sel = selectedKey !== undefined && k === selectedKey;
            return (
              <tr
                key={k}
                className={(onRowClick ? "click" : "") + (sel ? " selected" : "")}
                onClick={onRowClick ? () => onRowClick(r) : undefined}
              >
                {cols.map((c) => (
                  <td key={c.k}>{c.f ? c.f(r) : String(r[c.k] ?? "n/a")}</td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function DonutChart({
  segments,
  centerLabel,
  centerSub,
}: {
  segments: { label: string; value: number; color: string; sub?: string }[];
  centerLabel: string;
  centerSub?: string;
}) {
  const total = segments.reduce((s, x) => s + Math.max(0, x.value), 0);
  const r = 64;
  const c = 2 * Math.PI * r;
  let offset = 0;

  return (
    <div className="row" style={{ gap: 24, alignItems: "center" }}>
      <svg width="168" height="168" viewBox="0 0 168 168" style={{ flexShrink: 0 }}>
        <circle cx="84" cy="84" r={r} fill="none" stroke="var(--line)" strokeWidth="18" />
        {total > 0 &&
          segments.map((seg) => {
            const frac = Math.max(0, seg.value) / total;
            const dash = frac * c;
            const curOffset = offset;
            offset += dash;
            return (
              <circle
                key={seg.label}
                cx="84"
                cy="84"
                r={r}
                fill="none"
                stroke={seg.color}
                strokeWidth="18"
                strokeDasharray={`${dash} ${c - dash}`}
                strokeDashoffset={-curOffset}
                transform="rotate(-90 84 84)"
                style={{ transition: "stroke-dasharray .5s ease, stroke-dashoffset .5s ease" }}
              >
                <title>{`${seg.label}: ${seg.value}`}</title>
              </circle>
            );
          })}
        <text x="84" y="80" textAnchor="middle" fill="var(--fg)" style={{ fontFamily: "Cormorant Garamond, serif", fontSize: 26, fontWeight: 600 }}>
          {centerLabel}
        </text>
        {centerSub && (
          <text x="84" y="100" textAnchor="middle" fill="var(--muted)" style={{ fontSize: 11 }}>
            {centerSub}
          </text>
        )}
      </svg>
      <div style={{ flex: 1, minWidth: 160 }}>
        {segments.map((seg) => (
          <div key={seg.label} className="between" style={{ marginBottom: 8 }}>
            <span className="row" style={{ gap: 8 }}>
              <span className="legend-dot" style={{ background: seg.color }} />
              <span>{seg.label}</span>
            </span>
            <span className="num" style={{ fontWeight: 600 }}>
              {seg.sub ?? seg.value}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}
