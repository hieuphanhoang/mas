import { useEffect, useState } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Link, NavLink, Navigate, Route, Routes } from "react-router-dom";
import { useTheme } from "./theme";
import { useInbox } from "../api/queries";
import type { Inbox } from "../api/types";
import { ProjectsPage } from "../pages/ProjectsPage";
import { QuickTaskPage } from "../pages/QuickTaskPage";
import { AgentsPage } from "../pages/AgentsPage";
import { ThreadsPage } from "../pages/ThreadsPage";
import { InboxPage } from "../pages/InboxPage";
import { CapabilitiesPage } from "../pages/CapabilitiesPage";
import { Glyph, Icon } from "../components/icons";

const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false, staleTime: 5_000 } },
});

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Shell />
      </BrowserRouter>
    </QueryClientProvider>
  );
}

function Clock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const t = setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(t);
  }, []);
  return <time className="mono" dateTime={now.toISOString()}>{now.toLocaleTimeString(undefined, { hour12: false })}</time>;
}

/** The top bar's count of open ASKs. It is only a total when the inbox read every log and its last
 *  page; otherwise it is shown as a lower bound and says why (AGENT-010 #4). */
export function ownerCount(inbox: Inbox | undefined, failed: boolean): { value: string; label: string; title: string; partial: boolean } {
  if (!inbox) return failed
    ? { value: "?", label: "inbox unavailable", title: "The inbox could not be read", partial: true }
    : { value: "-", label: "for the owner", title: "Reading the inbox", partial: false };
  const n = inbox.items.length;
  const unread = inbox.sources.filter((s) => s.freshness.state !== "current").length;
  const more = inbox.next_cursor != null;
  const why = [
    more && `more than ${n} are waiting; the Inbox lists the first ${n}`,
    unread && `${unread} ${unread === 1 ? "log" : "logs"} could not be read, so questions there are not counted`,
  ].filter(Boolean);
  return {
    value: more || unread ? `${n}+` : String(n),
    label: unread ? "for the owner - logs unread" : "for the owner",
    title: why.length ? `Open ASK threads waiting for you, all projects: ${why.join("; ")}` : "Open ASK threads waiting for you, all projects",
    partial: why.length > 0,
  };
}

/** Sticky top bar: brand, the Owner's open ASKs across all projects, the local clock. */
function TopBar() {
  const inbox = useInbox();
  const c = ownerCount(inbox.data, inbox.isError);
  return (
    <header className="top">
      <div className="top__brand">
        <span className="top__title">MAS</span>
        <span className="top__sub">multi-agent system</span>
      </div>
      <div className="stats">
        <Link to="/inbox" className={`stat stat--ask stat--link ${c.partial ? "stat--partial" : ""}`} title={c.title}>
          <b>{c.value}</b><span>{c.label}</span>
        </Link>
        <div className="stat stat--clock"><b><Clock /></b><span>local time</span></div>
      </div>
    </header>
  );
}

function Shell() {
  const { theme, toggle } = useTheme();
  return (
    <div className="shell">
      <aside className="rail">
        <div className="brand" aria-hidden="true">
          <span className="brand__logo"><Glyph harness="owner" size={22} /></span>
        </div>
        <nav className="nav" aria-label="Main">
          <NavLink to="/projects"><Icon name="projects" />Projects</NavLink>
          <NavLink to="/agents"><Icon name="agents" />Agents</NavLink>
          <NavLink to="/threads"><Icon name="threads" />Threads</NavLink>
          <NavLink to="/inbox"><Icon name="inbox" />Inbox</NavLink>
          <NavLink to="/capabilities"><Icon name="harness" />Harnesses</NavLink>
        </nav>
        <div className="rail__foot">
          <button className="btn btn--ghost btn--icon" onClick={toggle} aria-label="Toggle theme" title={theme === "dark" ? "Light theme" : "Dark theme"}>
            <Icon name={theme === "dark" ? "sun" : "moon"} />
          </button>
        </div>
      </aside>
      <div className="shell__main">
      <TopBar />
      <main className="shell__body">
        <Routes>
          <Route path="/" element={<Navigate to="/projects" replace />} />
          <Route path="/projects" element={<ProjectsPage />} />
          <Route path="/projects/quick" element={<QuickTaskPage />} />
          <Route path="/projects/:projectId" element={<ProjectsPage />} />
          <Route path="/agents" element={<AgentsPage />} />
          <Route path="/agents/:projectId" element={<AgentsPage />} />
          <Route path="/threads" element={<ThreadsPage />} />
          <Route path="/threads/:projectId" element={<ThreadsPage />} />
          <Route path="/threads/:projectId/:logId/:threadId" element={<ThreadsPage />} />
          <Route path="/inbox" element={<InboxPage />} />
          <Route path="/capabilities" element={<CapabilitiesPage />} />
        </Routes>
      </main>
      </div>
    </div>
  );
}
