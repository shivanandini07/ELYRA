import { useEffect, useState } from "react";
import { Bar } from "./ui";
import { api } from "./api";
import logoUrl from "./elyra-logo.png";
import Dashboard from "./pages/Dashboard";
import Clients from "./pages/Clients";
import Explorer from "./pages/Explorer";
import Performance from "./pages/Performance";
import Creative from "./pages/Creative";
import Decision from "./pages/Decision";
import Budget from "./pages/Budget";
import Evidence from "./pages/Evidence";
import Evaluation from "./pages/Evaluation";
import Settings from "./pages/Settings";

const PAGES = [
  { id: "dashboard", label: "Executive Dashboard", group: "Overview", icon: "grid" },
  { id: "clients", label: "Client Intelligence", group: "Overview", icon: "briefcase" },
  { id: "explorer", label: "Campaign & Ad Explorer", group: "Overview", icon: "search" },
  { id: "performance", label: "Performance Analytics", group: "Intelligence", icon: "chart" },
  { id: "creative", label: "Creative Studio", group: "Intelligence", icon: "film" },
  { id: "decision", label: "Agent Decision Center", group: "Optimization", icon: "cpu" },
  { id: "budget", label: "Budget Optimization", group: "Optimization", icon: "sliders" },
  { id: "evidence", label: "Evidence & Recommendations", group: "Optimization", icon: "shield" },
  { id: "evaluation", label: "Evaluation & Testing", group: "Assurance", icon: "check" },
  { id: "settings", label: "Settings & Models", group: "Assurance", icon: "cog" },
] as const;

export type PageId = (typeof PAGES)[number]["id"];
export type HealthState = { ok: boolean; ready: boolean; loaded: number; total: number; dataset?: string } | null;

export type NavFilters = {
  campaign?: string;
  objective?: string;
};

export type PageProps = {
  caseId: string;
  setCaseId: (v: string) => void;
  open: (id: string, to?: PageId, filters?: NavFilters) => void;
  health: HealthState;
  navFilters: NavFilters;
  setNavFilters: (f: NavFilters) => void;
};

function Icon({ name }: { name: string }) {
  const p = { fill: "none", stroke: "currentColor", strokeWidth: 1.75, strokeLinecap: "round" as const, strokeLinejoin: "round" as const };
  switch (name) {
    case "grid":
      return <svg viewBox="0 0 24 24" {...p}><rect x="3" y="3" width="7" height="7" rx="1.5" /><rect x="14" y="3" width="7" height="7" rx="1.5" /><rect x="3" y="14" width="7" height="7" rx="1.5" /><rect x="14" y="14" width="7" height="7" rx="1.5" /></svg>;
    case "briefcase":
      return <svg viewBox="0 0 24 24" {...p}><rect x="2" y="7" width="20" height="14" rx="2" /><path d="M16 7V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v2" /></svg>;
    case "search":
      return <svg viewBox="0 0 24 24" {...p}><circle cx="11" cy="11" r="7" /><path d="m21 21-4.3-4.3" /></svg>;
    case "chart":
      return <svg viewBox="0 0 24 24" {...p}><path d="M3 3v18h18" /><path d="m7 15 4-4 4 3 5-6" /></svg>;
    case "film":
      return <svg viewBox="0 0 24 24" {...p}><rect x="3" y="4" width="18" height="16" rx="2" /><path d="M7 4v16M17 4v16M3 12h18" /></svg>;
    case "cpu":
      return <svg viewBox="0 0 24 24" {...p}><rect x="5" y="5" width="14" height="14" rx="2" /><rect x="9" y="9" width="6" height="6" /><path d="M9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3" /></svg>;
    case "sliders":
      return <svg viewBox="0 0 24 24" {...p}><path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6" /></svg>;
    case "shield":
      return <svg viewBox="0 0 24 24" {...p}><path d="M12 2 4 5v6c0 5.5 3.4 9.7 8 11 4.6-1.3 8-5.5 8-11V5l-8-3z" /><path d="m9 12 2 2 4-4" /></svg>;
    case "check":
      return <svg viewBox="0 0 24 24" {...p}><path d="M9 11l3 3L22 4" /><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11" /></svg>;
    default:
      return <svg viewBox="0 0 24 24" {...p}><circle cx="12" cy="12" r="3" /><path d="M19.4 15a1.6 1.6 0 0 0 .3 1.7l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.6 1.6 0 0 0-1.7-.3 1.6 1.6 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.2a1.6 1.6 0 0 0-1-1.5 1.6 1.6 0 0 0-1.7.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.6 1.6 0 0 0 .3-1.7 1.6 1.6 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.2a1.6 1.6 0 0 0 1.5-1 1.6 1.6 0 0 0-.3-1.7l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.6 1.6 0 0 0 1.7.3h.1a1.6 1.6 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.2a1.6 1.6 0 0 0 1 1.5 1.6 1.6 0 0 0 1.7-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.6 1.6 0 0 0-.3 1.7v.1a1.6 1.6 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.2a1.6 1.6 0 0 0-1.5 1z" /></svg>;
  }
}

export default function App() {
  const [page, setPage] = useState<PageId>("dashboard");
  const [caseId, setCaseId] = useState("");
  const [navFilters, setNavFilters] = useState<NavFilters>({});
  const [menuOpen, setMenuOpen] = useState(false);
  const [theme, setTheme] = useState<"light" | "dark">(
    () => (localStorage.getItem("elyra-theme") as "light" | "dark") || "light"
  );
  const [health, setHealth] = useState<HealthState>(null);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("elyra-theme", theme);
  }, [theme]);

  useEffect(() => {
    let t: number;
    const poll = () =>
      api<NonNullable<HealthState>>("/health")
        .then((h) => {
          setHealth(h);
          if (!h.ready) t = window.setTimeout(poll, 1200);
        })
        .catch(() => {
          t = window.setTimeout(poll, 2500);
        });
    poll();
    return () => clearTimeout(t);
  }, []);

  useEffect(() => {
    api<{ items: any[] }>("/requests?limit=1")
      .then((r) => !caseId && r.items[0] && setCaseId(r.items[0].case_id))
      .catch(() => {});
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const open = (id: string, to: PageId = "decision", filters?: NavFilters) => {
    if (id) setCaseId(id);
    if (filters) setNavFilters(filters);
    setPage(to);
    setMenuOpen(false);
  };

  const go = (p: PageId) => {
    setPage(p);
    setMenuOpen(false);
  };

  const props: PageProps = { caseId, setCaseId, open, health, navFilters, setNavFilters };
  const groups = ["Overview", "Intelligence", "Optimization", "Assurance"] as const;

  return (
    <div className="app">
      <div className="mobile-bar">
        <div className="row" style={{ gap: 10 }}>
          <img src={logoUrl} alt="ELYRA" style={{ height: 28, width: "auto", borderRadius: 6, background: "var(--cream)", padding: "2px 6px" }} />
          <span className="serif" style={{ fontSize: 18, fontWeight: 600 }}>ELYRA</span>
        </div>
        <div className="row">
          <button className="btn ghost sm" onClick={() => setTheme(theme === "light" ? "dark" : "light")}>
            {theme === "light" ? "Dark" : "Light"}
          </button>
          <button className="btn sm" onClick={() => setMenuOpen((v) => !v)}>
            {menuOpen ? "Close" : "Menu"}
          </button>
        </div>
      </div>

      <aside className={"side" + (menuOpen ? " open" : "")}>
        <div className="logo-plate">
          <img src={logoUrl} alt="ELYRA" />
        </div>
        <p className="tag">Clarity in every decision. Intelligence in every investment.</p>

        {groups.map((grp) => (
          <div key={grp} style={{ display: "flex", flexDirection: "column", gap: 3 }}>
            <div className="nav-section">{grp}</div>
            {PAGES.filter((p) => p.group === grp).map((p) => (
              <button key={p.id} className={"nav" + (page === p.id ? " on" : "")} onClick={() => go(p.id)}>
                <Icon name={p.icon} />
                <span>{p.label}</span>
              </button>
            ))}
          </div>
        ))}

        <div className="side-footer">
          {caseId && (
            <button className="active-case-pill" onClick={() => go("decision")} title="Open active case in Decision Center">
              <div className="muted" style={{ fontSize: 10, textTransform: "uppercase", letterSpacing: ".08em" }}>Active Case</div>
              <div className="mono" style={{ fontWeight: 600 }}>{caseId}</div>
            </button>
          )}
          {health && (
            <div className="muted" style={{ fontSize: 12, padding: "2px 4px" }}>
              <span className={"status-dot" + (health.ready ? "" : " pulse")} />
              {health.ready
                ? `Engine ready (${health.total}/${health.total})`
                : `Planning ${health.loaded}/${health.total}…`}
              {!health.ready && (
                <div style={{ marginTop: 4 }}>
                  <Bar value={health.loaded} max={health.total || 1} />
                </div>
              )}
            </div>
          )}
          <button className="btn ghost" onClick={() => setTheme(theme === "light" ? "dark" : "light")}>
            {theme === "light" ? "Switch to Dark Mode" : "Switch to Light Mode"}
          </button>
        </div>
      </aside>

      <main className="main">
        <div key={page} className="page-enter">
          {page === "dashboard" && <Dashboard {...props} />}
          {page === "clients" && <Clients {...props} />}
          {page === "explorer" && <Explorer {...props} />}
          {page === "performance" && <Performance {...props} />}
          {page === "creative" && <Creative {...props} />}
          {page === "decision" && <Decision {...props} />}
          {page === "budget" && <Budget {...props} />}
          {page === "evidence" && <Evidence {...props} />}
          {page === "evaluation" && <Evaluation {...props} />}
          {page === "settings" && <Settings />}
        </div>
      </main>
    </div>
  );
}
