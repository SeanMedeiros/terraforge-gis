/** Guided tour of the SYNTHETIC demo project (scripts/make_sample_data.py, built by terraforge.demo).
 *
 *  Pure code: the steps are assembled from the open project (datasets, layers, sections, layouts) by the fixed names
 *  the demo builder gives them. A step whose targets are missing (e.g. a demo built by an older version) is marked
 *  unavailable instead of failing. The panel (components/DemoTour.tsx) performs the actions. */

import type { Dataset, LayerItem, LayerNode, LayoutDoc, SectionDoc } from '../api/types';

export const DEMO_PREFIX = 'DEMO';

/** The demo's geophysical grids: a step that shows one hides the others (they overlap). */
const GRIDS = ['TMI reduced to pole', 'TMI ordinary kriging', 'TMI kriging standard deviation', 'Levelled TMI (levelling block)',
  'Complete Bouguer anomaly', 'Radiometric ternary K–eTh–eU', 'FDEM σa HCP 1600 Hz 20 m', 'Height above ground (lidar)', 'Lidar DTM 2 m'];

export type PanelKey = 'structural' | 'boreholes' | 'sections' | 'geophysics' | 'ert' | 'seismic' | 'geomodels' | 'pointclouds' | 'history';

export interface TourAction {
  /** Layer names to show (all other layers in the same groups stay as they are). */
  show?: string[];
  /** Layer names to hide. */
  hide?: string[];
  /** Layer to make active (panels such as the stereonet use the active layer). */
  active?: string;
  panel?: PanelKey;
  dialog?: { kind: string; payload?: unknown };
  /** Zoom to this dataset's extent. */
  zoomTo?: string;
  /** Survey (dataset id) to select in the Geophysics panel. */
  survey?: string;
}

export interface TourStep {
  id: string;
  title: string;
  /** What the step shows and what to try; plain sentences. */
  text: string;
  action: TourAction;
  /** False when the project lacks what the step needs (missing names are listed). */
  available: boolean;
  missing: string[];
}

export function isDemoProject(name: string | null | undefined): boolean {
  return !!name && name.startsWith(DEMO_PREFIX);
}

function flatten(nodes: LayerNode[]): LayerItem[] {
  return nodes.flatMap((n) => (n.type === 'group' ? n.children : [n]));
}

export function buildTour(datasets: Dataset[], layers: LayerNode[], sections: SectionDoc[], layouts: LayoutDoc[]): TourStep[] {
  const byName = new Map(datasets.map((d) => [d.name, d]));
  const layerNames = new Set(flatten(layers).map((l) => l.name));
  const ds = (n: string) => byName.get(n);
  const steps: TourStep[] = [];

  /** Add a step; `need` lists dataset names (d:), layer names (l:), section names (s:) or layout names (y:) it uses. */
  const add = (id: string, title: string, text: string, need: string[], action: () => TourAction) => {
    const missing = need.filter((k) => {
      const [kind, name] = [k.slice(0, 2), k.slice(2)];
      if (kind === 'd:') return !byName.has(name);
      if (kind === 'l:') return !layerNames.has(name);
      if (kind === 's:') return !sections.some((s) => s.name === name);
      if (kind === 'y:') return !layouts.some((l) => l.name === name);
      return true;
    }).map((k) => k.slice(2));
    steps.push({ id, title, text, action: missing.length ? {} : action(), available: missing.length === 0, missing });
  };

  const sec = sections.find((s) => s.name === 'A–A′');
  const layout = layouts.find((l) => l.name === 'Geological map A3 (demo)');

  add('map', 'Geological map',
    'Geological units with lithological patterns, faults drawn by type and certainty, and strike/dip symbols rotated by their measured orientation. Click a feature with Identify to see its attributes.',
    ['l:Geological units', 'l:Faults', 'l:Planar structures', 'd:Geological units (synthetic)'],
    () => ({ show: ['Geological units', 'Faults', 'Planar structures', 'Mineral lineations'], hide: GRIDS, zoomTo: ds('Geological units (synthetic)')!.id }));
  add('stereonet', 'Structural data on the stereonet',
    'Poles to foliation and bedding on an equal-area net, with Kamb contours and statistics: mean vector, Fisher cone, and Bingham axes with confidence ellipses. Try filtering by structure type.',
    ['l:Planar structures'],
    () => ({ active: 'Planar structures', panel: 'structural' }));
  add('drillholes', 'Drillholes, logs and assays',
    'Seven inclined holes from collar, survey, lithology and assay tables, with validation of overlaps and gaps (some are deliberate). Open a hole to see its strip log with the downhole geophysical curves: DH-01, 03, 04 and 06 were imported from LAS 2.0 files, DH-02 from a LAS 3.0 file (log and core sections) and DH-05 from a DLIS file recorded in tenths of an inch from a rig floor 1.20 m above the collar.',
    ['d:Drillholes (synthetic)', 'l:Collars', 'l:Traces', 'l:Au (ppm), 2 m samples'],
    () => ({ show: ['Collars', 'Traces', 'Au (ppm), 2 m samples'], panel: 'boreholes' }));
  add('variogram', 'Variography of gold grades',
    'The Au grades were composited to 4 m and a variogram was fitted and saved: load it from the list at the bottom of the window. Its notes explain why no block model is built here: the grades are correlated over about 25 m, while the holes are about 2 km apart.',
    ['d:Drillholes (synthetic)'],
    () => ({ panel: 'boreholes', dialog: { kind: 'bh-vario', payload: { datasetId: ds('Drillholes (synthetic)')!.id } } }));
  add('declustering', 'Declustering and grade–tonnage',
    'The 4 m gold composites, declustered with 2 km cells so that each of the seven holes counts equally, however many samples it has. Change of support — the share of tonnage and the grade above a cut-off for blocks rather than samples — is computed from the saved variogram in the block-model dialog (Grade–tonnage at this block size).',
    ['d:Drillholes (synthetic)'],
    () => ({ panel: 'boreholes', dialog: { kind: 'bh-stats', payload: { datasetId: ds('Drillholes (synthetic)')!.id, preset: { table: 'comp_4m', decluster: true, declusterCell: 2000 } } } }));
  add('indicators', 'Indicator variograms and indicator kriging',
    'Indicator variograms of the gold composites at the median, the upper quartile and the ninth decile. Below the median the grades show no spatial structure at the 4 m spacing; the high grades do, with fitted ranges of about 40–70 m — the reason for one variogram per threshold (multiple-indicator kriging). The dialog would krige the proportion of each block above every threshold; it is not run here because the holes are 2 km apart.',
    ['d:Drillholes (synthetic)'],
    () => ({ panel: 'boreholes', dialog: { kind: 'bm-ik', payload: { datasetId: ds('Drillholes (synthetic)')!.id } } }));
  add('cokriging', 'Coregionalisation and co-kriging',
    'A linear model of coregionalisation of gold with copper: direct and cross variograms, with sills fitted so the model is always valid. Co-kriging then estimates gold from both. In these synthetic data the two metals were generated independently (correlation near 0), so the cross variogram scatters around zero and co-kriging cannot beat kriging — the dialog and the block model say so. It pays off when a correlated secondary is sampled more densely than the primary.',
    ['d:Drillholes (synthetic)'],
    () => ({ panel: 'boreholes', dialog: { kind: 'bm-cok', payload: { datasetId: ds('Drillholes (synthetic)')!.id } } }));
  add('section', 'Cross-section A–A′ with an interpretation',
    'Topography, the mapped units, drillholes projected onto the section, structural measurements at their apparent dips and geophysical profiles. The fault and the contact drawn below the surface are an interpretation (shown as such), each with the basis it was drawn from.',
    ['s:A–A′'],
    () => ({ panel: 'sections', dialog: { kind: 'section-view', payload: { id: sec!.id } } }));
  const secB = sections.find((s) => s.name === 'B–B′');
  add('fence', 'Fence diagram: both sections in 3-D',
    'A–A′ and a second section, B–B′, which bends once, standing in 3-D over the terrain. Each interpretation stays on the vertical plane of its section, the drillholes are at their true positions, and an orange line marks where the two sections cross. Rotate it and change the vertical exaggeration.',
    ['s:A–A′', 's:B–B′'],
    () => ({ panel: 'sections', dialog: { kind: 'fence-view', payload: { ids: [sec!.id, secB!.id] } } }));
  add('model3d', '3-D geological model',
    'A GemPy model computed from the mapped contacts and the foliation measurements, with the drillholes and the terrain. Rotate, clip and change the vertical exaggeration.',
    ['d:3-D model — metamorphic pile (synthetic)'],
    () => ({ panel: 'geomodels', dialog: { kind: 'gm-view', payload: { id: ds('3-D model — metamorphic pile (synthetic)')!.id } } }));
  add('magnetics', 'Magnetics: reduction to the pole',
    'An airborne survey checked for spikes and gaps, gridded and reduced to the pole. Open the Geophysics panel to see the QC and gridding options, and draw a profile across the anomalies.',
    ['l:TMI reduced to pole', 'd:Aeromagnetic survey (synthetic)'],
    () => ({ show: ['TMI reduced to pole'], hide: [...GRIDS.filter((g) => g !== 'TMI reduced to pole'), 'Geological units'], panel: 'geophysics', survey: ds('Aeromagnetic survey (synthetic)')!.id, zoomTo: ds('Aeromagnetic survey (synthetic)')!.id }));
  add('kriging', 'Kriging and its uncertainty',
    'The same survey gridded by ordinary kriging with a fitted variogram. The standard deviation is nearly uniform here (about 5.5 nT, set mostly by the fitted nugget) except where data are missing: the bright patch is the deliberate 400 m gap in flight line 1190, where it rises above 6.6 nT.',
    ['l:TMI ordinary kriging', 'l:TMI kriging standard deviation', 'd:Aeromagnetic survey (synthetic)'],
    () => ({ show: ['TMI kriging standard deviation'], hide: [...GRIDS.filter((g) => g !== 'TMI kriging standard deviation'), 'Geological units'], panel: 'geophysics', survey: ds('Aeromagnetic survey (synthetic)')!.id, zoomTo: ds('Aeromagnetic survey (synthetic)')!.id }));
  add('levelling', 'Levelling of flight lines',
    'Raw lines with a diurnal variation, line offsets and drifts: corrected with a base station, levelled on tie lines (the line-crossing misfit drops from about 8 nT to 0.02 nT) and gridded by minimum curvature.',
    ['l:Levelled TMI (levelling block)', 'd:Levelling block — tie-line levelled (synthetic)'],
    () => ({ show: ['Levelled TMI (levelling block)', 'Levelling: line crossings'], hide: [...GRIDS.filter((g) => g !== 'Levelled TMI (levelling block)'), 'Geological units'], zoomTo: ds('Levelling block — tie-line levelled (synthetic)')!.id }));
  add('gravity', 'Gravity: complete Bouguer anomaly',
    'Relative readings from three daily loops, reduced with drift, latitude, free-air, Bouguer and terrain corrections (the terrain from the DEM), then gridded.',
    ['l:Complete Bouguer anomaly', 'd:Gravity stations — reduced (synthetic)'],
    () => ({ show: ['Complete Bouguer anomaly'], hide: [...GRIDS.filter((g) => g !== 'Complete Bouguer anomaly'), 'Geological units'], zoomTo: ds('Gravity stations — reduced (synthetic)')!.id }));
  add('ert', 'Resistivity and IP inversion',
    'A 2-D resistivity/IP line across the fault, checked (negative readings, reciprocal errors) and inverted with SimPEG. The synthetic ground has a conductive, chargeable fault zone: compare it with the inverted section. The dashed line is the depth of investigation: below it the model follows the reference, not the data. A repeat survey of the same line, after a synthetic infiltration, is also loaded: run Time-lapse in the Resistivity panel to see the change. Four parallel lines (ERT 3-D grid, synthetic) can be inverted together in 3-D from the same panel.',
    ['d:ERT/IP line across the fault (synthetic)', 'd:ERT/IP line — inverted model (synthetic)'],
    () => ({ panel: 'ert', dialog: { kind: 'ert-view', payload: { surveyId: ds('ERT/IP line across the fault (synthetic)')!.id, modelId: ds('ERT/IP line — inverted model (synthetic)')!.id } } }));
  add('radiometrics', 'Radiometric ternary image',
    'Potassium, thorium and uranium grids combined into a ternary image; the potassic alteration along the fault shows in red.',
    ['l:Radiometric ternary K–eTh–eU', 'd:Gamma-ray survey (synthetic)'],
    () => ({ show: ['Radiometric ternary K–eTh–eU'], hide: [...GRIDS.filter((g) => g !== 'Radiometric ternary K–eTh–eU'), 'Geological units'], zoomTo: ds('Gamma-ray survey (synthetic)')!.id }));
  add('gamma', 'Gamma-ray spectra and NASVD',
    'Three lines of raw 256-channel spectra (synthetic) reduced to K, eU and eTh with the spectrometer calibration: NASVD noise reduction, aircraft, cosmic and radon backgrounds, stripping at the height of each spectrum, attenuation to 100 m and sensitivities (IAEA-TECDOC-1363). The singular values show three signal components above the noise tail; NASVD with three cuts the eU noise about four times.',
    ['d:Gamma-ray spectra → K, eU, eTh (synthetic)'],
    () => ({ dialog: { kind: 'gamma-view', payload: { datasetId: ds('Gamma-ray spectra → K, eU, eTh (synthetic)')!.id } } }));
  add('seismic', 'Seismic section',
    'A post-stack SEG-Y line along A–A′, band-pass filtered with AGC. The reflectors are offset across the fault.',
    ['d:Seismic line A–A′ — 8–60 Hz, AGC 250 ms (synthetic)'],
    () => ({ panel: 'seismic', dialog: { kind: 'seis-view', payload: { id: ds('Seismic line A–A′ — 8–60 Hz, AGC 250 ms (synthetic)')!.id } } }));
  add('horizons', 'Seismic horizons',
    'Four reflectors picked on the stored line: a seed on each side of the fault (◆), then best-first tracking on band-passed traces follows each event and stops at the 60 ms throw. The weaker R2 needed more seeds; R4 is too noisy to track. Horizons are interpretations, kept apart from the traces; R3 is also exported as points with its two-way time, and all four are converted to depth with the checkshot survey of a synthetic well (SYN-S1, 0.5 ms noise): about 1 m RMS from the true depths down to R3; a third of R5 lies below the deepest checkshot, where the last interval velocity is extrapolated (3.4 m RMS).',
    ['d:Seismic line A–A′ (synthetic)', 'd:Horizons A–A′ — depth, checkshot SYN-S1 (synthetic)'],
    () => ({ panel: 'seismic', dialog: { kind: 'seis-view', payload: { id: ds('Seismic line A–A′ (synthetic)')!.id } } }));
  add('em', 'Electromagnetics',
    'Ground FDEM converted to apparent conductivity and gridded, and central-loop TDEM soundings converted to apparent resistivity (open a sounding to see its decay curve).',
    ['l:FDEM σa HCP 1600 Hz 20 m', 'd:TDEM ρa — half-space (synthetic)', 'd:FDEM ground survey (synthetic)'],
    () => ({ show: ['FDEM σa HCP 1600 Hz 20 m', 'TDEM soundings (ρa)'], hide: [...GRIDS.filter((g) => g !== 'FDEM σa HCP 1600 Hz 20 m'), 'Geological units'], zoomTo: ds('FDEM ground survey (synthetic)')!.id,
      dialog: { kind: 'em-view', payload: { datasetId: ds('TDEM ρa — half-space (synthetic)')!.id } } }));
  add('em1d', 'EM 1-D models',
    'The 25 TDEM soundings inverted for smooth layered models (SimPEG 1-D): the conductive regolith over the bedrock, and the conductive fault zone. Soundings are inverted independently; χ² near 1 means the data are fitted.',
    ['d:TDEM soundings A–A′ — 1-D models (synthetic)'],
    () => ({ dialog: { kind: 'em1d-view', payload: { modelId: ds('TDEM soundings A–A′ — 1-D models (synthetic)')!.id } } }));
  add('lci', 'EM laterally constrained inversion',
    'The same 25 TDEM soundings inverted together: one misfit for the whole line and a smoothness between neighbouring soundings (LCI). The section is smoother, but LCI assumes slow lateral change: the narrow conductive fault zone at 2.8 km is smoothed away and that sounding is no longer fitted (its χ² point is far above 1).',
    ['d:TDEM soundings A–A′ — LCI models (synthetic)'],
    () => ({ dialog: { kind: 'em1d-view', payload: { modelId: ds('TDEM soundings A–A′ — LCI models (synthetic)')!.id } } }));
  add('aem', 'Airborne EM 1-D models',
    'An airborne TDEM line (generic helicopter-style system): an octagonal loop 28–44 m above the ground, the receiver 15 m behind it, a trapezoidal waveform. Every 2nd sounding inverted with that geometry and waveform; the 80 Ω·m cover over the bedrock is recovered.',
    ['d:Airborne TDEM L1010 — 1-D models (synthetic)'],
    () => ({ dialog: { kind: 'em1d-view', payload: { modelId: ds('Airborne TDEM L1010 — 1-D models (synthetic)')!.id } } }));
  add('hem', 'Airborne FDEM with susceptibility',
    'An airborne FDEM line (generic helicopter bird, five frequencies, 25–40 m above the ground) crossing a synthetic magnetite-bearing segment (0.03 SI between 1.4 and 2 km). Every 4th sounding is inverted for the conductivities and one uniform susceptibility: the purple strip above the section recovers the segment. Without it the low-frequency in-phase there cannot be fitted. A susceptible layer at depth would give a smaller, apparent value.',
    ['d:Airborne FDEM L1020 — 1-D models with susceptibility (synthetic)'],
    () => ({ dialog: { kind: 'em1d-view', payload: { modelId: ds('Airborne FDEM L1020 — 1-D models with susceptibility (synthetic)')!.id } } }));
  add('lidar', 'Lidar point cloud',
    'An unclassified tile classified into ground and non-ground, then turned into a 2 m terrain model and a height-above-ground grid. Open the point cloud in 3-D.',
    ['d:Lidar tile — ground classified (synthetic)', 'l:Lidar DTM 2 m'],
    () => ({ show: ['Lidar tile footprint', 'Height above ground (lidar)'], hide: GRIDS.filter((g) => g !== 'Height above ground (lidar)'), panel: 'pointclouds', zoomTo: ds('Lidar tile — ground classified (synthetic)')!.id,
      dialog: { kind: 'pc-view', payload: { id: ds('Lidar tile — ground classified (synthetic)')!.id } } }));
  add('layout', 'Map layout ready to print',
    'An A3 layout with legend, scale bar, north arrow, coordinate grid and a location map. Export it as PDF, SVG or a high-resolution image.',
    ['y:Geological map A3 (demo)'],
    () => ({ dialog: { kind: 'layout', payload: { layoutId: layout!.id } } }));
  add('history', 'How was each result produced?',
    'Every processed dataset records its inputs, parameters and software version. Here is the provenance of the kriged grid; the Processing history panel lists every run of the project.',
    ['l:TMI ordinary kriging'],
    () => ({ panel: 'history', dialog: { kind: 'layer-props', payload: { layerName: 'TMI ordinary kriging', tab: 'provenance' } } }));
  return steps;
}
