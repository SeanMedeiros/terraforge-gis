# Resistivity and induced polarisation (2-D lines)

Implementation:
- `backend/terraforge/geophysics/resistivity.py`: arrays, QC, data format (pure functions);
- `backend/terraforge/geophysics/ert_inversion.py`: SimPEG adapter;
- `backend/terraforge/services/ert.py`: import, georeferencing, storage;
- the `resistivity.invert` operation.

Tests:
- `tests/test_resistivity.py`;
- `tests/test_ert_api.py`;
- E2E `test_resistivity_ip_workflow`.

## Engine choice

Both candidate libraries install with pip and have permissive licences:
- SimPEG 0.26 (MIT, with discretize, pymatsolver and geoana, MIT; libdlf, BSD-3);
- pyGIMLi 1.6 (Apache-2.0).

**SimPEG** was selected:
- pure-Python wheels on top of SciPy, with no compiled core of its own to bundle;
- a documented modular inversion framework (data misfit, regularisation, directives) that also serves future
  methods (EM, magnetics inversion);
- the same 2.5-D nodal formulation for DC and IP.

The adapter (`ert_inversion.py`) isolates the engine, so pyGIMLi could be added behind the same interface. The
choice is recorded in the provenance of every model (engine and versions).

## Data and conventions

- Electrodes are indexed along the line, with along-line distance x (m) and elevation z (m). A pole electrode is −1
  and is assumed at infinity.
- A quadripole is (A, B, M, N): current A+ / B−, potential M − N.
- Stored values: transfer resistance **R = V/I (Ω)**, geometric factor k, apparent resistivity ρa = k·R, IP
  chargeability in **mV/V**, and the measurement error (%).
- Import format: the **unified data format** of pyGIMLi/BERT (`.ohm`/`.dat`, open and documented): an electrode
  block `# x z` followed by a data block `# a b m n r [ip err …]`, with 1-based electrode numbers and 0 for a pole.
  A table of A/B/M/N positions is also supported by the API.
- Georeferencing is **explicit**: the easting/northing of x = 0, plus a grid azimuth or a second point. Electrode
  elevations come from the file, are sampled from a project DEM, or are flat (stated). Nothing is guessed.
- A georeferenced electrode point layer is created for the map. The original file is preserved with its checksum;
  the canonical tables are kept as CSV.

## Geometric factor and pseudosection

For electrodes on a homogeneous half-space (Telford et al., 1990):

    k = 2π / (1/AM − 1/BM − 1/AN + 1/BN)

Verified against the standard closed forms:

| Array | k |
|---|---|
| Wenner | 2πa |
| Dipole–dipole | πn(n+1)(n+2)a |
| Schlumberger | π(L² − l²)/(2l) |
| Pole–pole | 2π·AM |
| Pole–dipole | 2π·AM·AN/MN |

With topography this flat factor is only used to *display* ρa. The inversion fits R with the topography in the mesh.

The pseudosection plots data at the mean electrode position and at the **median depth of investigation** (Edwards,
1977). Using the half-space cumulative sensitivity of a pole–pole pair, `1 − r/√(r² + 4z²)` (Roy & Apparao, 1971),
superposed over the four electrode pairs and solved for F(z) = 0.5, the implementation reproduces Edwards' table:

| Array | Median depth |
|---|---|
| Wenner | 0.519 a |
| Dipole–dipole, n = 1 | 0.416 a |
| Pole–pole | 0.867 a |

## Quality control

QC writes flags only; values are never modified.

| Flag | Rule |
|---|---|
| `missing`, `zero_signal` | non-finite or zero R |
| `negative_rhoa` | k·R ≤ 0 |
| `rhoa_out_of_range` | outside [0.1, 10⁶] Ω·m (configurable) |
| `large_geometric_factor` | \|k\| > 10⁵ m (low signal) |
| `reciprocal_error` | \|R − R_rec\| / mean > 5 % (configurable), where the reciprocal is (M, N, A, B) (LaBrecque et al., 1996). Repeats are counted |
| `ip_out_of_range` | IP outside −5 to 1000 mV/V |

## Inversion

- **Forward modelling**: SimPEG `Simulation2DNodal`.
  - 2.5-D formulation: 3-D point sources over a 2-D model, solved over a set of wavenumbers.
  - Tensor mesh: core cell = ½ electrode spacing horizontally and ¼ spacing vertically; 15 padding cells
    (factor 1.3) on each side and below.
  - Topography is represented by active cells; electrodes are draped vertically onto the surface, without any
    horizontal shift.
- **Model**: m = ln ρ on active cells.
- **Objective function**:
  - φ = ‖W_d (F(m) − d)‖² + β [α_s ‖m − m_ref‖² + α_x ‖∂m/∂x‖² + α_z ‖∂m/∂z‖²];
  - σ_i = rel·|R_i| + floor (defaults 3 % and 0.1 % of the median |R|);
  - m_ref = geometric mean of ρa;
  - α_s = 1/dx² with α_x = α_z = 1 (smoothness-dominated).
- **Optimisation**: inexact Gauss–Newton. β₀ comes from the eigenvalue ratio (×10) and is cooled by a factor 2 each
  iteration. The run stops at **χ² = φ_d/N ≤ 1** or the iteration limit.
- **IP**: linear inversion for intrinsic chargeability η (V/V), bounded 0 ≤ η ≤ 1 by projected Gauss–Newton, with
  the sensitivity of the recovered DC model (Oldenburg & Li, 1994). Default errors are 5 % + 2 mV/V.
- **Coverage**: S_j = √(Σ_i (J_ij/σ_i)²)/V_j at the final model, normalised and shown as log10. The model view
  fades cells below a threshold (default −2.5), where the data barely constrain the model and the reference model
  dominates (cf. Oldenburg & Li, 1999).
- **Modelling-error check** (flat lines): the inversion mesh is run on a homogeneous half-space and compared with
  the analytic k. A warning is raised if the error exceeds the assumed data error.

The mesh resolution was checked against the analytic half-space. For dipole–dipole data (n ≤ 6, a = 4 m):

| Cell size | Median error | Max error |
|---|---|---|
| ½ spacing | 0.5 % | 2.9 % |
| ¼ spacing | 0.3 % | 0.5 % |

The default ½-spacing mesh is therefore adequate for data errors ≥ 3 %.

## Validation (synthetic line)

The synthetic line runs across the demo fault: 48 electrodes × 5 m with DEM topography, and dipole–dipole data at
a = 5 m (n = 1–6) and a = 10 m (n = 1–4), plus reciprocals. It was forward-modelled on a **finer, independent
mesh** (1.25 m) to avoid the "inverse crime", with 1.5 % noise on R, 1 mV/V on IP, 3 sign-flipped data and one
20 % reciprocal pair.

The model:
- 300 Ω·m bedrock;
- an 80 Ω·m weathered layer (0–6 m);
- a 15 Ω·m, η = 0.08 fault zone, 12 m wide, dipping 70°;
- a 2000 Ω·m block at 55–75 m, 8–20 m deep.

| Check | Result |
|---|---|
| QC | exactly the 3 negative data and the reciprocal pair (both members) flagged |
| χ² | 70 → 0.73 in 7 iterations (target 1) |
| Fault zone median ρ | 17.6 Ω·m (true 15) |
| Bedrock median ρ | 219 Ω·m (true 300, smoothed with the weathered layer) |
| Resistive block median ρ | 789 Ω·m (true 2000) |
| Fault-zone chargeability | 0.094 (true 0.08) |
| Background chargeability | 0.004 (true 0.005) |

The test asserts:
- fault < 0.4 × bedrock;
- block > 1.5 × bedrock;
- bedrock within a factor 2 of 300 Ω·m;
- fault η > 3 × background η.

These are qualitative recovery criteria. Smooth inversions do not recover sharp values.

## Limitations

- **2-D assumption**: bodies off the line or oblique to it are mapped into the section.
- **Smooth, non-unique models**: boundaries are blurred, extreme values attenuated and thin layers lost. Read every
  model with its coverage and misfit.
- Only the default smoothness (L2) regularisation is exposed. Robust/blocky (L1) norms and DOI by two reference
  models are not implemented.
- The IP inversion is linear: small chargeabilities, with the DC model fixed. Time-domain IP in ms cannot be
  inverted as mV/V without the instrument window, and is refused.
- Datasets mixing pole and dipole receivers for one source are not supported in the inversion. Borehole electrodes
  are not supported.
- No 3-D inversion and no time-lapse inversion.

## References

- Cockett, R., Kang, S., Heagy, L.J., Pidlisecky, A., Oldenburg, D.W. (2015). SimPEG: an open source framework for
  simulation and gradient based parameter estimation in geophysical applications. *Computers & Geosciences* 85,
  142–154.
- Edwards, L.S. (1977). A modified pseudosection for resistivity and IP. *Geophysics* 42(5), 1020–1036.
- Roy, A., Apparao, A. (1971). Depth of investigation in direct current methods. *Geophysics* 36(5), 943–959.
- Telford, W.M., Geldart, L.P., Sheriff, R.E. (1990). *Applied Geophysics*, 2nd ed. Cambridge University Press.
- LaBrecque, D.J., Miletto, M., Daily, W., Ramirez, A., Owen, E. (1996). The effects of noise on Occam's inversion of
  resistivity tomography data. *Geophysics* 61(2), 538–548.
- Oldenburg, D.W., Li, Y. (1994). Inversion of induced polarization data. *Geophysics* 59(9), 1327–1341.
- Oldenburg, D.W., Li, Y. (1999). Estimating depth of investigation in DC resistivity and IP surveys. *Geophysics*
  64(2), 403–416.
- Günther, T., Rücker, C., Spitzer, K. (2006). Three-dimensional modelling and inversion of DC resistivity data
  incorporating topography – II. Inversion. *Geophys. J. Int.* 166, 506–517.
