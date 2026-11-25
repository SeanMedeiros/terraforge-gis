import { KeyRound, LogOut, Shield, UserCircle2, Users } from 'lucide-react';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { create } from 'zustand';
import { api, ApiError } from '../api/client';
import type { AuditRow, AuthStatus, AuthUser, MembersDoc, ProjectRole } from '../api/types';
import { useStore } from '../store/store';
import { Field, Modal, Tabs } from './ui';

// ------------------------------------------------------------------------------------------- auth state
interface AuthState {
  status: AuthStatus | null;
  error: string | null;
  refresh: () => Promise<void>;
  expire: () => void;
}

export const useAuth = create<AuthState>((set) => ({
  status: null,
  error: null,
  refresh: async () => {
    try {
      set({ status: await api.authStatus(), error: null });
    } catch (e) {
      set({ error: (e as Error).message });
    }
  },
  expire: () => set((s) => (s.status?.mode === 'local' ? { status: { ...s.status, authenticated: false, user: undefined } } : s)),
}));

/** Renders its children only once the caller is authenticated (always the case in single-user mode). */
export function AuthGate({ children }: { children: ReactNode }) {
  const { status, error, refresh, expire } = useAuth();
  useEffect(() => {
    void refresh();
    window.addEventListener('tf:unauthorized', expire);
    return () => window.removeEventListener('tf:unauthorized', expire);
  }, [refresh, expire]);
  if (error && !status) return <div className="start"><p className="error-text">Backend unreachable: {error}</p></div>;
  if (!status) return null;
  if (status.mode === 'local' && !status.authenticated) return <LoginScreen setupRequired={!!status.setup_required} />;
  return <>{children}</>;
}

function LoginScreen({ setupRequired }: { setupRequired: boolean }) {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const project = useStore((s) => s.project);
  const refresh = useAuth((s) => s.refresh);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setMsg(null);
    try {
      await api.login(email, password);
      await refresh();
    } catch (err) {
      setMsg(err instanceof ApiError && err.status === 429 ? 'Too many failed attempts. Wait a few minutes and try again.' : (err as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="login">
      <form className="card login-card" onSubmit={submit} data-testid="login-form">
        <div className="start-brand">
          <svg viewBox="0 0 32 32" width="36" height="36"><rect width="32" height="32" rx="6" fill="#1d2a33" /><path d="M4 24 L12 12 L17 19 L21 14 L28 24 Z" fill="#c9a227" /><path d="M4 27 H28" stroke="#6fa3b8" strokeWidth="2" /></svg>
          <div><h1>TerraForge GIS</h1><p className="muted">Sign in to this server</p></div>
        </div>
        {project && <p className="notice">Your session ended. Sign in again to continue with “{project.name}”; unsaved changes are kept.</p>}
        {setupRequired && <p className="notice">No account exists yet. An administrator must create one on the server: <code>python -m terraforge.cli create-user --admin --email you@example.org</code></p>}
        <Field label="E-mail"><input data-testid="login-email" type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} required autoFocus /></Field>
        <Field label="Password"><input data-testid="login-password" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required /></Field>
        {msg && <p className="error-text" data-testid="login-error">{msg}</p>}
        <button className="btn primary" type="submit" disabled={busy} data-testid="login-submit">{busy ? 'Signing in…' : 'Sign in'}</button>
      </form>
    </div>
  );
}

// ------------------------------------------------------------------------------------------- user menu
type Dlg = 'password' | 'members' | 'admin' | null;

/** Account menu for the menu bar / start screen. `projectId` enables "Sharing & members". */
export function UserMenu({ projectId, dark = true }: { projectId?: string; dark?: boolean }) {
  const status = useAuth((s) => s.status);
  const [open, setOpen] = useState(false);
  const [dlg, setDlg] = useState<Dlg>(null);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const h = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    window.addEventListener('mousedown', h);
    return () => window.removeEventListener('mousedown', h);
  }, []);
  if (!status?.user) return null;
  const local = status.mode === 'local';
  const u = status.user;
  const item = (label: string, icon: ReactNode, action: () => void, testId: string, disabled = false, reason?: string) => (
    <button className="menu-item" disabled={disabled} title={disabled ? reason : undefined} data-testid={testId}
      onClick={() => { setOpen(false); action(); }}><span className="row-gap">{icon}{label}</span></button>
  );
  const singleUser = 'Single-user mode: accounts and sharing are enabled with TERRAFORGE_AUTH_MODE=local';
  return (
    <div className="menu user-menu" ref={ref}>
      <button className={dark ? 'menu-btn' : 'btn'} onClick={() => setOpen(!open)} data-testid="user-menu"
        title={local ? u.email : 'Single-user workstation (no sign-in)'}>
        <span className="row-gap"><UserCircle2 size={15} />{local ? u.display_name : 'Local user'}</span>
      </button>
      {open && (
        <div className="menu-drop right">
          <div className="menu-head muted">{local ? <>{u.email}{u.is_admin && ' · administrator'}</> : 'Single-user mode (no sign-in)'}</div>
          {projectId && item('Sharing & members…', <Users size={14} />, () => setDlg('members'), 'menu-members', !local, singleUser)}
          {item('Change password…', <KeyRound size={14} />, () => setDlg('password'), 'menu-password', !local, singleUser)}
          {u.is_admin && item('Administration (accounts, audit log)…', <Shield size={14} />, () => setDlg('admin'), 'menu-admin', !local, singleUser)}
          {local && <div className="menu-sep" />}
          {local && item('Sign out', <LogOut size={14} />, async () => {
            const st = useStore.getState();
            if (st.dirty && !confirm('Sign out with unsaved changes? They remain recoverable from autosave.')) return;
            await api.logout().catch(() => undefined);
            // Switch to the sign-in screen first so nothing behind it keeps calling the API without a session.
            useAuth.getState().expire();
            st.closeProject();
          }, 'menu-logout')}
        </div>
      )}
      {dlg === 'password' && <PasswordDialog onClose={() => setDlg(null)} />}
      {dlg === 'members' && projectId && <MembersDialog projectId={projectId} onClose={() => setDlg(null)} />}
      {dlg === 'admin' && <AdminDialog onClose={() => setDlg(null)} me={u} />}
    </div>
  );
}

function PasswordDialog({ onClose }: { onClose: () => void }) {
  const [cur, setCur] = useState('');
  const [pw, setPw] = useState('');
  const [pw2, setPw2] = useState('');
  const [msg, setMsg] = useState<string | null>(null);
  const toast = useStore((s) => s.toast);
  const save = async () => {
    if (pw !== pw2) { setMsg('The new passwords differ'); return; }
    try {
      await api.changePassword(cur, pw);
      toast('success', 'Password changed; your other sessions were signed out.');
      onClose();
    } catch (e) { setMsg((e as Error).message); }
  };
  return (
    <Modal title="Change password" onClose={onClose} width={420} testId="password-dialog"
      footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" onClick={save} data-testid="password-save">Change password</button></>}>
      <Field label="Current password"><input type="password" autoComplete="current-password" value={cur} onChange={(e) => setCur(e.target.value)} /></Field>
      <Field label="New password" hint="At least 10 characters. A long passphrase is better than a short complex password.">
        <input type="password" autoComplete="new-password" value={pw} onChange={(e) => setPw(e.target.value)} data-testid="password-new" />
      </Field>
      <Field label="Repeat new password"><input type="password" autoComplete="new-password" value={pw2} onChange={(e) => setPw2(e.target.value)} data-testid="password-new2" /></Field>
      {msg && <p className="error-text">{msg}</p>}
    </Modal>
  );
}

const ROLE_HELP: Record<ProjectRole, string> = {
  viewer: 'read everything, run read-only tools, duplicate',
  editor: 'viewer + import, edit, process, save',
  owner: 'editor + manage members, delete the project',
};

export function MembersDialog({ projectId, onClose }: { projectId: string; onClose: () => void }) {
  const [doc, setDoc] = useState<MembersDoc | null>(null);
  const [email, setEmail] = useState('');
  const [role, setRole] = useState<ProjectRole>('viewer');
  const [msg, setMsg] = useState<string | null>(null);
  const load = () => api.members(projectId).then(setDoc).catch((e) => setMsg(e.message));
  useEffect(() => { void load(); }, [projectId]);
  const owner = doc?.your_role === 'owner';
  const run = async (f: () => Promise<unknown>) => {
    setMsg(null);
    try { await f(); await load(); } catch (e) { setMsg((e as Error).message); }
  };
  return (
    <Modal title="Sharing & members" onClose={onClose} width={620} testId="members-dialog">
      {!doc ? <p className="muted">Loading…</p> : (
        <>
          <p className="muted">Your role: <strong data-testid="members-your-role">{doc.your_role ?? '—'}</strong>. Projects are private to their members; administrators can reach every project.</p>
          <table className="grid-table" data-testid="members-table">
            <thead><tr><th>Account</th><th>Role</th><th /></tr></thead>
            <tbody>
              {doc.members.map((m) => (
                <tr key={m.user_id}>
                  <td>{m.display_name} <span className="muted">{m.email}{!m.is_active && ' (inactive)'}</span></td>
                  <td>
                    {owner ? (
                      <select value={m.role} onChange={(e) => run(() => api.putMember(projectId, m.email, e.target.value as ProjectRole))}>
                        {(['viewer', 'editor', 'owner'] as const).map((r) => <option key={r} value={r}>{r}</option>)}
                      </select>
                    ) : m.role}
                  </td>
                  <td>{owner && <button className="btn small" onClick={() => {
                    if (confirm(`Remove ${m.email} from this project?`)) void run(() => api.removeMember(projectId, m.user_id));
                  }}>Remove</button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {owner && (
            <div className="row-gap wrap" style={{ marginTop: 12 }}>
              <input type="email" placeholder="colleague@example.org" value={email} onChange={(e) => setEmail(e.target.value)} data-testid="member-email" style={{ flex: 1 }} />
              <select value={role} onChange={(e) => setRole(e.target.value as ProjectRole)} data-testid="member-role">
                {(['viewer', 'editor', 'owner'] as const).map((r) => <option key={r} value={r}>{r}</option>)}
              </select>
              <button className="btn primary" data-testid="member-add" onClick={() => run(async () => { await api.putMember(projectId, email, role); setEmail(''); })}>Add / update</button>
            </div>
          )}
          <ul className="muted small-list">{(Object.keys(ROLE_HELP) as ProjectRole[]).map((r) => <li key={r}><strong>{r}</strong>: {ROLE_HELP[r]}</li>)}</ul>
          {msg && <p className="error-text" data-testid="members-error">{msg}</p>}
        </>
      )}
    </Modal>
  );
}

function AdminDialog({ onClose, me }: { onClose: () => void; me: AuthUser }) {
  const [tab, setTab] = useState<'users' | 'audit'>('users');
  return (
    <Modal title="Administration" onClose={onClose} width={900} testId="admin-dialog">
      <Tabs tabs={[{ id: 'users', label: 'Accounts' }, { id: 'audit', label: 'Audit log' }]} value={tab} onChange={setTab} />
      {tab === 'users' ? <UsersTab me={me} /> : <AuditTab />}
    </Modal>
  );
}

function UsersTab({ me }: { me: AuthUser }) {
  const [users, setUsers] = useState<AuthUser[]>([]);
  const [form, setForm] = useState({ email: '', display_name: '', password: '', is_admin: false });
  const [msg, setMsg] = useState<string | null>(null);
  const toast = useStore((s) => s.toast);
  const load = () => api.listUsers().then(setUsers).catch((e) => setMsg(e.message));
  useEffect(() => { void load(); }, []);
  const run = async (f: () => Promise<unknown>, ok?: string) => {
    setMsg(null);
    try { await f(); if (ok) toast('success', ok); await load(); } catch (e) { setMsg((e as Error).message); }
  };
  return (
    <div>
      <table className="grid-table" data-testid="users-table">
        <thead><tr><th>Account</th><th>Admin</th><th>Active</th><th>Last sign-in</th><th /></tr></thead>
        <tbody>
          {users.map((u) => (
            <tr key={u.id}>
              <td>{u.display_name} <span className="muted">{u.email}</span></td>
              <td><input type="checkbox" checked={u.is_admin} disabled={u.id === me.id}
                onChange={(e) => run(() => api.patchUser(u.id!, { is_admin: e.target.checked }))} /></td>
              <td><input type="checkbox" checked={!!u.is_active} disabled={u.id === me.id}
                onChange={(e) => run(() => api.patchUser(u.id!, { is_active: e.target.checked }))} /></td>
              <td className="muted">{u.last_login_at ? new Date(u.last_login_at).toLocaleString() : 'never'}</td>
              <td><button className="btn small" onClick={() => {
                const pw = prompt(`New password for ${u.email} (at least 10 characters). Their sessions will be signed out.`);
                if (pw) void run(() => api.patchUser(u.id!, { password: pw }), `Password of ${u.email} reset`);
              }}>Reset password</button></td>
            </tr>
          ))}
        </tbody>
      </table>
      <h3 style={{ marginTop: 16 }}>New account</h3>
      <div className="form-grid-2">
        <Field label="E-mail"><input type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} data-testid="new-user-email" /></Field>
        <Field label="Display name"><input value={form.display_name} onChange={(e) => setForm({ ...form, display_name: e.target.value })} data-testid="new-user-name" /></Field>
        <Field label="Initial password" hint="Give it to the person through a separate channel; they can change it after signing in.">
          <input type="password" autoComplete="new-password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} data-testid="new-user-password" />
        </Field>
        <label className="check"><input type="checkbox" checked={form.is_admin} onChange={(e) => setForm({ ...form, is_admin: e.target.checked })} /> Administrator</label>
      </div>
      <button className="btn primary" data-testid="new-user-create" onClick={() => run(async () => {
        await api.createUser(form);
        setForm({ email: '', display_name: '', password: '', is_admin: false });
      }, 'Account created')}>Create account</button>
      {msg && <p className="error-text" data-testid="users-error">{msg}</p>}
    </div>
  );
}

const PAGE = 100;

function AuditTab() {
  const [rows, setRows] = useState<AuditRow[]>([]);
  const [offset, setOffset] = useState(0);
  const [action, setAction] = useState('');
  const [user, setUser] = useState('');
  const [msg, setMsg] = useState<string | null>(null);
  useEffect(() => {
    api.auditLog({ limit: PAGE, offset, action: action || undefined, user_email: user || undefined }).then(setRows).catch((e) => setMsg(e.message));
  }, [offset, action, user]);
  return (
    <div>
      <div className="row-gap wrap">
        <select value={action} onChange={(e) => { setOffset(0); setAction(e.target.value); }} data-testid="audit-action">
          <option value="">All events</option>
          {['api.request', 'auth.login', 'auth.login_failed', 'auth.login_throttled', 'auth.logout', 'auth.password_changed',
            'user.created', 'user.updated', 'request.rejected_origin'].map((a) => <option key={a} value={a}>{a}</option>)}
        </select>
        <input placeholder="account e-mail" value={user} onChange={(e) => { setOffset(0); setUser(e.target.value); }} />
        <span className="spacer" />
        <button className="btn small" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Newer</button>
        <button className="btn small" disabled={rows.length < PAGE} onClick={() => setOffset(offset + PAGE)}>Older</button>
      </div>
      <div className="table-scroll" style={{ maxHeight: 420 }}>
        <table className="grid-table" data-testid="audit-table">
          <thead><tr><th>Time</th><th>Account</th><th>Event</th><th>Request</th><th>Status</th><th>Address</th></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id} title={Object.keys(r.details ?? {}).length ? JSON.stringify(r.details) : undefined}>
                <td className="nowrap">{new Date(r.at).toLocaleString()}</td>
                <td>{r.user_email ?? '—'}</td>
                <td>{r.action}</td>
                <td className="mono">{r.method} {r.path}</td>
                <td>{r.status ?? ''}</td>
                <td className="muted">{r.ip ?? ''}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {msg && <p className="error-text">{msg}</p>}
    </div>
  );
}
