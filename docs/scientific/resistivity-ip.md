# Resistivity and induced polarisation (2-D lines)

<!-- docs-header -->
[Documentation](../README.md) › [Scientific reference](README.md)

> Resistivity and induced polarisation: data conventions, geometric factors, QC, 2.5-D inversion (smooth, blocky, depth of investigation), time-lapse and 3-D inversion.
<!-- /docs-header -->

<!-- toc -->
**Contents**

- [Engine choice](#engine-choice)
- [Data and conventions](#data-and-conventions)
- [Geometric factor and pseudosection](#geometric-factor-and-pseudosection)
- [Quality control](#quality-control)
- [Inversion](#inversion)
- [Time-lapse inversion](#time-lapse-inversion)
- [3-D inversion of several lines](#3-d-inversion-of-several-lines)
- [Validation (synthetic line)](#validation-synthetic-line)
- [Limitations](#limitations)
- [References](#references)
<!-- /toc -->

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
- **Blocky models** (option *Blocky*): iteratively reweighted least squares (IRLS; Farquharson & Oldenburg 1998,
  SimPEG `Sparse` regularisation and `UpdateIRLS`; Fournier & Oldenburg 2019). The smallness keeps the ℓ2 norm and
  the x and z gradients take the ℓ1 norm (norms 2, 1, 1, gradient components): the model becomes piecewise constant
  and boundaries sharper.
  - The inversion first reaches the target misfit with ℓ2, then re-weights. The IRLS threshold starts at the
    largest gradient and is divided by 1.5 per iteration; it stops after `max_irls` iterations (default 15) or when
    the regularisation changes by less than 10⁻⁴.
  - On a synthetic line (100 Ω·m over 1000 Ω·m below 10 m, a 20 Ω·m block 60–90 m along the line and 4–12 m deep,
    2 % noise, 378 dipole–dipole data), the median |Δ log₁₀ ρ| to the true model in the top 18 m was 0.204 blocky vs
    0.277 smooth, with χ² 1.1 and 0.85. The test asserts blocky < 0.85 × smooth.
  - ℓ1 on gradient *components* favours boundaries along the mesh axes; dipping contacts come out stepped.
- **Depth of investigation** (option *Depth of investigation*; Oldenburg & Li 1999). Two more inversions of the
  same data, with homogeneous reference (and starting) models ρ0/f and ρ0·f (f = 10 by default, ρ0 the geometric
  mean of ρa):
  - R(x, z) = (m₁ − m₂)/(ln ρ_ref1 − ln ρ_ref2), m = ln ρ. R ≈ 0 where the data fix the model and R → 1 where the
    model follows the reference.
  - Same errors, mesh and regularisation as the model. The smallness weight α_s can be scaled for the DOI runs
    (`doi_alpha_scale`, default 1). A smaller α_s gives a deeper, less conservative DOI: on the synthetic line,
    0.01 × α_s moved the median DOI from 14 to 22 m.
  - The iteration limit of the DOI runs is twice the model's (at least 20). A warning appears when either does not
    reach χ² ≤ 2.
  - The DOI depth of a column is the top of the run of cells with |R| ≥ cut-off (default 0.1) that reaches the model
    base. The viewer fades those cells in the resistivity and chargeability tabs, draws the DOI as a dashed line, and
    has a *DOI index* tab.
  - On the synthetic above (smooth model), |R| was 0.08 in the top 6 m and 1.0 below 30 m, and the DOI was 22 m.
- **Modelling-error check** (flat lines): the inversion mesh is run on a homogeneous half-space and compared with
  the analytic k. A warning is raised if the error exceeds the assumed data error.

The mesh resolution was checked against the analytic half-space. For dipole–dipole data (n ≤ 6, a = 4 m):

| Cell size | Median error | Max error |
|---|---|---|
| ½ spacing | 0.5 % | 2.9 % |
| ¼ spacing | 0.3 % | 0.5 % |

The default ½-spacing mesh is therefore adequate for data errors ≥ 3 %.

## Time-lapse inversion

*Resistivity / IP panel ▸ Time-lapse*: the survey selected in the panel is the baseline, and a later survey of the
same line is the monitor. Code: `terraforge/geophysics/ert_inversion.py` (`invert_timelapse`), processing
operation `resistivity.timelapse`.

- **Data.** The electrodes must match (default tolerance 5 cm). Only the quadripoles usable in both surveys are
  used: present in both, finite, positive ρa, and not QC-flagged in either. The others are counted in a warning.
- **Difference inversion** (default; LaBrecque & Yang 2001):
  1. invert the baseline as usual, giving m₀;
  2. invert the shifted monitor data d′ = d_t − d₀ + F(m₀), with m₀ as the reference and starting model. Both the
     smallness and the smoothness act on m − m₀ (SimPEG `reference_model_in_smooth`).
  - Errors that recur in both surveys cancel: electrode positions and contacts, systematic noise, and the
    modelling error of the mesh. Only the changes the data require appear.
  - The shifted data use their own *repeat error* (default 1 %), the repeatability between the surveys. It is
    usually much smaller than the data error.
  - Too small a repeat error makes noise look like change. On the synthetic below, 0.5 % (repeat noise 0.7 %) raised
    the artefacts from 0.70 to 2.2 %.
- **Independent inversions**: the monitor is inverted on its own, on the baseline's mesh.
- **Output.** An `ert_model` with the monitor model, the baseline model (`rho_baseline`) and the change
  100·(ρ_t/ρ₀ − 1) % (`change`). The predicted monitor data are F(m_t) − F(m₀) + d₀ for the difference method.
  The viewer opens on a *Change (%)* tab with a blue–white–red scale and the coverage fade.
- **Validation** (`tests/test_ert_timelapse.py`):
  - *Unit synthetic*: 32 electrodes; 150 Ω·m over 60 Ω·m and a 600 Ω·m block. The monitor has −40 % at x 40–70 m,
    0–5 m deep. Both surveys share the same 3 % error draw, plus 0.5 % independent noise.
    - Difference: median change in the zone −40.5 %; median |change| elsewhere 0.70 %.
    - Independent inversions: −40.6 % in the zone, 1.64 % elsewhere.
    - The test asserts difference < 0.6 × independent outside the zone.
  - *Sample line* (`synthetic_ert_line_monitor.ohm`): −60 % at x 150–185 m, 0–5 m deep. The difference inversion
    gives −60.0 % in the zone and 0.19 % far from it.
- **Limitations:**
  - two surveys only (no 4-D, space–time regularised inversion);
  - resistivity only (no IP);
  - no temperature correction;
  - a poor baseline model biases the change.

## 3-D inversion of several lines

*Resistivity / IP panel ▸ 3-D inversion of several lines*: 2 to 8 surveys in the same CRS. Code:
`terraforge/geophysics/ert3d.py`, processing operation `resistivity.invert3d`, output kind `ert_model3d`.

- **Data.** Electrodes in projected coordinates: easting and northing from each line's georeferencing, and the
  elevation of the line. Usable data of every line: finite R, positive ρa, not QC-flagged.
- **Forward modelling.** SimPEG `Simulation3DNodal` (3-D nodal finite volume, Robin boundary conditions).
  - Tensor mesh in local coordinates. Core cells: the electrode spacing horizontally (option *cell size*) and half
    of it vertically. Seven padding cells (×1.4) on every side and below.
  - Model depth: 0.3 × the longest array, at least 4 cells.
  - The ground surface is interpolated linearly between the electrodes (nearest electrode outside their hull). Cells
    above it are air (10⁸ Ω·m). Electrodes are draped on the top active cells.
  - Direct solver: SuperLU via `pymatsolver.SolverLU`, the only one in the open-source dependency set. MKL Pardiso is
    not used (proprietary).
- **Inversion.** Same scheme as the 2.5-D inversion:
  - ln ρ; Tikhonov L2 regularisation (α_s = 1/dx², α_x = α_y = α_z = 1) towards the geometric mean of ρa;
  - errors rel_error·|R| + floor; inexact Gauss–Newton;
  - β from the largest eigenvalue, divided by 2 per iteration; stop at χ² ≤ 1 or after `max_iter` (default 10).
  - Sensitivities are stored (`storeJ`). Coverage is the normalised error-weighted sensitivity, as in 2-D.
  - At most 80 000 active cells.
- **Output.**
  - `model3d.npz`: ρ and coverage on the core grid; electrodes; observed and predicted ρa.
  - `model3d.vti`: VTK ImageData for ParaView.
  - A CSV of the cell centres.
  - The viewer shows a plan slice at a chosen elevation and a vertical section along any of the lines, both with the
    coverage fade.
- **Validation** (`tests/test_ert3d.py`). Four SYNTHETIC parallel lines (`synthetic_ert3d_line1-4.ohm`), each with
  24 electrodes at 5 m, 15 m apart, dipole–dipole a = 1, 2, n = 1–6; 756 data with 3 % noise. Forward-modelled in
  3-D on a 2.5 m mesh, with electrode elevations from the synthetic DEM. In the inverted model (5 m cells):

  | Body | True ρ (Ω·m) | Recovered median (Ω·m) |
  |---|---|---|
  | Lens (4–12 m deep) | 15 | 20 |
  | N–S dyke | 500 | 580 |
  | Host | 120 | 135 |

  χ² 0.9–1.2 after 9–10 iterations, about 4–5 minutes on two CPU cores.
- **Limitations:**
  - smooth regularisation only (no blocky, no DOI index, no IP, no time-lapse in 3-D);
  - uniform core cells and SuperLU: run time and memory grow quickly with the mesh;
  - between parallel lines the model depends largely on the regularisation; the coverage shows where;
  - topography between distant lines is interpolated, not measured.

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
- Blocky models use ℓ1 on the gradient components only (no ℓ0/compact norms, no robust ℓ1 data misfit).
- The DOI index depends on the reference factor and the smallness weight; R is noisy cell to cell, and the cut-off
  is a guide, not a hard limit. It costs two more inversions.
- The IP inversion is linear: small chargeabilities, with the DC model fixed. Time-domain IP in ms cannot be
  inverted as mV/V without the instrument window, and is refused.
- Datasets mixing pole and dipole receivers for one source are not supported in the inversion. Borehole electrodes
  are not supported.
- 3-D inversion is smooth-only and limited to about 80 000 active cells (see above). Time-lapse inversion handles two surveys of one line only.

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
- Farquharson, C.G., Oldenburg, D.W. (1998). Non-linear inversion using general measures of data misfit and model
  structure. *Geophysical Journal International* 134(1), 213–227.
- Fournier, D., Oldenburg, D.W. (2019). Inversion using spatially variable mixed ℓp norms. *Geophysical Journal
  International* 218(1), 268–282.
- Loke, M.H., Barker, R.D. (1996). Practical techniques for 3D resistivity surveys and data inversion. *Geophysical
  Prospecting* 44(3), 499–523.
- LaBrecque, D.J., Yang, X. (2001). Difference inversion of ERT data: a fast inversion method for 3-D in situ
  monitoring. *Journal of Environmental and Engineering Geophysics* 6(2), 83–89.
- Günther, T., Rücker, C., Spitzer, K. (2006). Three-dimensional modelling and inversion of DC resistivity data
  incorporating topography – II. Inversion. *Geophys. J. Int.* 166, 506–517.
