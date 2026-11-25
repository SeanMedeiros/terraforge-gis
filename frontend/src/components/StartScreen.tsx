import { FolderOpen, Plus, Trash2, Upload } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { api } from '../api/client';
import type { ProjectSummary } from '../api/types';
import { useStore } from '../store/store';
import { openProject } from '../store/projectActions';
import { CrsPicker } from './CrsPicker';
import { UserMenu } from './Auth';
import { Field } from './ui';

export function StartScreen() {
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [name, setName] = useState('');
  const [crs, setCrs] = useState('EPSG:4326');
  const [desc, setDesc] = useState('');
  const [health, setHealth] = useState<string>('checking…');
  const toast = useStore((s) => s.toast);
  const fileRef = useRef<HTMLInputElement>(null);

  const refresh = () => api.listProjects().then(setProjects).catch((e) => toast('error', e.message));
  useEffect(() => {
    void refresh();
    api.health().then((h) => setHealth(`server ${h.version} · PostGIS ${h.postgis} · GDAL ${h.libraries.gdal} · PROJ ${h.libraries.proj}`)).catch(() => setHealth('backend unreachable'));
  }, []);

  const create = async () => {
    if (!name.trim()) { toast('warning', 'Enter a project name'); return; }
    try {
      const p = await api.createProject(name.trim(), crs, desc);
      await openProject(p.id);
    } catch (e) { toast('error', (e as Error).message); }
  };

  return (
    <div className="start">
      <div className="start-top">
      <div className="start-brand">
        <svg viewBox="0 0 32 32" width="42" height="42"><rect width="32" height="32" rx="6" fill="#1d2a33" /><path d="M4 24 L12 12 L17 19 L21 14 L28 24 Z" fill="#c9a227" /><path d="M4 27 H28" stroke="#6fa3b8" strokeWidth="2" /></svg>
        <div>
          <h1>TerraForge GIS</h1>
          <p className="muted">Open-source GIS for geology and geophysics · <span data-testid="health">{health}</span></p>
        </div>
      </div>
      <UserMenu dark={false} />
      </div>
      <div className="start-grid">
        <section className="card">
          <h2><Plus size={16} /> New project</h2>
          <Field label="Name"><input data-testid="new-project-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Serra Verde mapping 2026" /></Field>
          <Field label="Description"><textarea rows={2} value={desc} onChange={(e) => setDesc(e.target.value)} /></Field>
          <Field label="Project CRS" hint="Used for coordinate read-out and as default processing target. Layers keep their own CRS.">
            <CrsPicker value={crs} onChange={setCrs} />
          </Field>
          <button className="btn primary" data-testid="create-project" onClick={create}>Create project</button>
        </section>
        <section className="card">
          <h2><FolderOpen size={16} /> Open project</h2>
          <div className="project-list" data-testid="project-list">
            {projects.length === 0 && <div className="muted pad">No projects yet.</div>}
            {projects.map((p) => (
              <div key={p.id} className="project-row">
                <button className="project-open" onClick={() => openProject(p.id).catch((e) => toast('error', e.message))}>
                  <strong>{p.name}</strong>
                  <span className="muted">{p.crs} · {p.dataset_count ?? 0} datasets · saved {new Date(p.updated_at).toLocaleString()}
                    {p.your_role && p.your_role !== 'owner' && <> · <span data-testid="project-role">{p.your_role}</span></>}</span>
                </button>
                <button className="icon-btn" disabled={!!p.your_role && p.your_role !== 'owner'}
                  title={p.your_role && p.your_role !== 'owner' ? 'Only project owners can delete a project' : 'Delete project and its datasets'} onClick={async () => {
                  if (!confirm(`Delete project "${p.name}" and all its datasets? This cannot be undone.`)) return;
                  try { await api.deleteProject(p.id); } catch (e) { toast('error', (e as Error).message); }
                  void refresh();
                }}><Trash2 size={15} /></button>
              </div>
            ))}
          </div>
          <input ref={fileRef} type="file" accept=".json,application/json" hidden onChange={async (e) => {
            const f = e.target.files?.[0];
            if (!f) return;
            try {
              const r = await api.importProjectFile(f);
              if (r.missing_datasets?.length) toast('warning', `${r.missing_datasets.length} referenced dataset(s) are not on this server and must be re-imported.`);
              await openProject(r.id);
            } catch (err) { toast('error', (err as Error).message); }
          }} />
          <button className="btn" onClick={() => fileRef.current?.click()}><Upload size={14} /> Open project file (.tfproj.json)…</button>
        </section>
      </div>
    </div>
  );
}
