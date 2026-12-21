/** Form of the bulk-edit dialog and its translation into the API body (kept pure for tests). */
export const COLLAR_FIELDS = ['x', 'y', 'z', 'total_depth', 'azimuth', 'dip'] as const;

export type BulkForm = {
  target: 'intervals' | 'collars'; table: string; holes: string;
  whereField: string; whereOp: 'eq' | 'ne' | 'lt' | 'le' | 'gt' | 'ge' | 'in' | 'empty' | 'not_empty'; whereValue: string;
  kind: 'set' | 'replace' | 'scale' | 'offset' | 'clear' | 'delete'; field: string; value: string; old: string; factor: string; unit: string;
};

/** A typed value: a number when the text is a number, else the text itself (trimmed). */
export function typedValue(s: string): string | number {
  const t = s.trim();
  return t !== '' && Number.isFinite(Number(t)) ? Number(t) : t;
}

/** Split "a, b;c  d" into hole ids (null = all holes). */
export function parseHoles(s: string): string[] | null {
  const h = s.split(/[\s,;]+/).map((x) => x.trim()).filter(Boolean);
  return h.length ? [...new Set(h)] : null;
}

/** The API body, or an error message. */
export function buildBulkBody(f: BulkForm): Record<string, unknown> | string {
  if (f.target === 'intervals' && !f.table) return 'Choose a table';
  if (f.kind !== 'delete' && !f.field) return 'Choose a field';
  const action: Record<string, unknown> = { kind: f.kind };
  if (f.kind !== 'delete') action.field = f.field;
  if (f.kind === 'set') action.value = typedValue(f.value);
  if (f.kind === 'replace') {
    if (f.old.trim() === '') return 'Give the value to replace';
    action.old = typedValue(f.old);
    action.value = typedValue(f.value);
  }
  if (f.kind === 'scale') {
    const k = Number(f.factor);
    if (!f.factor.trim() || !Number.isFinite(k) || k === 0) return 'The factor must be a non-zero number';
    action.factor = k;
    if (f.unit.trim()) action.unit = f.unit.trim();
  }
  if (f.kind === 'offset') {
    const v = Number(f.value);
    if (!f.value.trim() || !Number.isFinite(v)) return 'The value to add must be a number';
    action.value = v;
  }
  const body: Record<string, unknown> = { target: f.target, action, holes: parseHoles(f.holes) };
  if (f.target === 'intervals') body.table = f.table;
  if (f.whereField) {
    const op = f.whereOp;
    const value = op === 'in' ? f.whereValue.split(',').map(typedValue).filter((x) => x !== '') : op === 'empty' || op === 'not_empty' ? null : typedValue(f.whereValue);
    if (!['empty', 'not_empty'].includes(op) && (value === '' || (Array.isArray(value) && !value.length))) return 'Give the value of the condition';
    body.where = { field: f.whereField, op, value };
  }
  return body;
}
