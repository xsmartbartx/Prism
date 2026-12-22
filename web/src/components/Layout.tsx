import { useEffect, useRef, type ReactNode } from "react";
import { Link, NavLink, Outlet, useNavigate } from "react-router-dom";
import { BarChart3, Database, FileClock, KeyRound, LayoutDashboard, Menu, ScrollText, Settings, Users, X } from "lucide-react";
import { can, post } from "../api";
import { useApp } from "../app-state";
import { GlobalBar } from "./NexoraChrome";
import { Logo } from "./ui";

type NavigateHandler = { onNavigate?: () => void };

function Item({ to, icon, end, onNavigate, children }: Readonly<{ to: string; icon: ReactNode; end?: boolean; children: ReactNode } & NavigateHandler>) {
  return (
    <NavLink to={to} end={end} onClick={onNavigate}>
      {icon}
      {children}
    </NavLink>
  );
}

function MainNav({ onNavigate }: Readonly<NavigateHandler>) {
  const { me } = useApp();
  const role = me?.role;
  const go = { onNavigate };
  return (
    <nav className="nav" aria-label="Main">
      {can.read(role) && <Item {...go} to="/datasets" icon={<Database size={18} strokeWidth={1.6} />}>Datasets</Item>}
      {can.read(role) && <Item {...go} to="/charts" icon={<BarChart3 size={18} strokeWidth={1.6} />}>Charts</Item>}
      {can.read(role) && <Item {...go} to="/dashboards" icon={<LayoutDashboard size={18} strokeWidth={1.6} />}>Dashboards</Item>}
      {can.author(role) && <Item {...go} to="/imports" icon={<FileClock size={18} strokeWidth={1.6} />}>Imports</Item>}
      <div className="nav-section">Workspace</div>
      {can.admin(role) && <Item {...go} to="/settings/members" icon={<Users size={18} strokeWidth={1.6} />}>Members</Item>}
      {can.audit(role) && <Item {...go} to="/settings/audit" icon={<ScrollText size={18} strokeWidth={1.6} />}>Audit log</Item>}
      {can.explore(role) && <Item {...go} to="/settings/api-keys" icon={<KeyRound size={18} strokeWidth={1.6} />}>API keys</Item>}
      <Item {...go} to="/settings" end icon={<Settings size={18} strokeWidth={1.6} />}>Settings</Item>
    </nav>
  );
}

/** The nav on narrow screens. A native modal dialog: the browser keeps focus inside, closes it on Escape and returns focus. */
function NavMenu() {
  const dialog = useRef<HTMLDialogElement>(null);
  const close = () => dialog.current?.close();

  // Widening the window shows the sidebar; a menu left open would sit on top of it.
  useEffect(() => {
    const wide = window.matchMedia("(min-width: 1024px)");
    const onChange = () => {
      if (wide.matches) dialog.current?.close();
    };
    wide.addEventListener("change", onChange);
    return () => wide.removeEventListener("change", onChange);
  }, []);

  return (
    <>
      <button type="button" className="btn btn-icon menu-btn" aria-label="Open menu" aria-haspopup="dialog" onClick={() => dialog.current?.showModal()}>
        <Menu size={16} />
      </button>
      <dialog className="drawer" ref={dialog} aria-label="Menu">
        {/* Everything beside the panel closes the menu. Keyboards have Escape and the button below. */}
        <button type="button" className="drawer-back" tabIndex={-1} aria-hidden="true" onClick={close} />
        <div className="drawer-panel">
          <button type="button" className="btn btn-ghost btn-icon drawer-close" aria-label="Close menu" onClick={close}>
            <X size={16} />
          </button>
          <MainNav onNavigate={close} />
        </div>
      </dialog>
    </>
  );
}

function WorkspaceName() {
  const { me, switchWorkspace } = useApp();
  const nav = useNavigate();
  if (!me) return null;
  if (me.workspaces.length < 2) return <span className="truncate workspace">{me.workspace.name}</span>;
  return (
    <select
      className="input input-sm workspace-select"
      aria-label="Workspace"
      value={me.workspace.id}
      onChange={async (e) => {
        await switchWorkspace(e.target.value);
        nav("/datasets");
      }}
    >
      {me.workspaces.map((w) => (
        <option key={w.id} value={w.id}>{w.name}</option>
      ))}
    </select>
  );
}

export default function Layout() {
  const { me, refresh } = useApp();
  const nav = useNavigate();
  if (!me) return null;

  const signOut = async () => {
    await post("/api/v1/auth/logout");
    await refresh();
    nav("/login");
  };

  return (
    <div className="frame">
      <GlobalBar />
      <section className="topbar" aria-label="Prism">
        <NavMenu />
        <Link to="/" className="brand">
          <Logo size={22} /> Prism
        </Link>
        <WorkspaceName />
        <span className="truncate who">{me.user.name} · {me.role}</span>
        <button type="button" className="btn btn-sm" onClick={signOut}>Sign out</button>
      </section>
      <div className="shell">
        <aside className="sidebar" aria-label="Sidebar"><MainNav /></aside>
        <main className="main" id="main">
          <div className="content">
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  );
}
