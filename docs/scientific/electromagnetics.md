# Electromagnetics (FDEM and TDEM point surveys)

<!-- docs-header -->
[Documentation](../README.md) › [Scientific reference](README.md)

> FDEM and TDEM survey registration, half-space apparent conductivity and resistivity, and 1-D inversion of soundings — independent or laterally constrained, including airborne system geometry and waveforms and FDEM magnetic susceptibility.
<!-- /docs-header -->

<!-- toc -->
**Contents**

- [Scope](#scope)
- [Registration](#registration)
- [FDEM: horizontal coplanar half-space response](#fdem-horizontal-coplanar-half-space-response)
- [TDEM: central-loop half-space response](#tdem-central-loop-half-space-response)
- [1-D inversion (layered earth)](#1-d-inversion-layered-earth)
- [Viewer](#viewer)
- [References](#references)
- [Synthetic samples](#synthetic-samples)
<!-- /toc -->

Implementation:
- `backend/terraforge/geophysics/em.py`: half-space responses and apparent-value transforms (pure functions);
- `backend/terraforge/services/geophysics.py`: registration (`method = electromagnetics`, `em` block);
- `backend/terraforge/services/em.py`, `api/em.py`: soundings and multi-channel profiles;
- operations `em.fdem_apparent_conductivity`, `em.tdem_apparent_resistivity` and `geophysics.grid` (with `channel` and `transform = log10`);
- UI: `frontend/src/components/EM.tsx`.

Tests:
- `tests/test_em.py`;
- E2E `test_electromagnetics_workflow`.

## Scope

TerraForge manages, checks, displays and transforms EM data that the instrument or contractor has already calibrated:
- frequency-domain (FDEM) in-phase/quadrature ratios in ppm, ppt, % or fraction of the primary field;
- time-domain (TDEM) dBz/dt decays normalised by the transmitter moment.

**Not implemented**:
- 1-D/2-D/3-D inversion;
- system-response deconvolution;
- calibration, drift or levelling;
- airborne TEM (AEM) system geometry and waveforms;
- magnetic susceptibility and IP effects in the transforms.

Apparent conductivity and apparent resistivity are **transforms of the data for a homogeneous half-space**. They are not models of the subsurface.

All formulas assume:
- quasi-static fields;
- μ = μ0 (no magnetic susceptibility);
- time dependence e^{+iωt}, with γ² = iωμ0σ.

## Registration

| Item | Rule |
|---|---|
| FDEM channels | Frequency, coil geometry (HCP or VCP), separation, in-phase and/or quadrature field, units. At least one of the two fields per channel. |
| Quadrature sign | Stated: +1 if a conductor gives positive quadrature in the file. |
| TDEM gates | Field and centre time after the end of turn-off, strictly increasing. Units: V, µV, nV or pV per (A·m⁴). |
| TDEM geometry | Central loop, coincident, offset, airborne or other. Loop side, radius, area or polygon (x in-line, y cross-line, from the loop centre); or a vertical-dipole transmitter (data per unit moment). Receiver offset from the loop centre (in-line, cross-line, up), constant or per sample (in-line and vertical fields); component z, or in-line x with the dipole. Sign in the file (−dB/dt positive, the usual convention, or +dB/dt). |
| TDEM waveform | Ideal step-off, a linear turn-off ramp, or any piecewise-linear current: (time, current) points with times ≤ 0, ending with zero current at t = 0; gate times are measured from t = 0. Currents are normalised to their peak (data must be normalised by the peak moment). |
| Height | Height field (e.g. corrected altimeter) or a constant height; otherwise 0 is assumed **and reported**. |

**System description.** A JSON file can fill the form (see `sample-data/synthetic_fdem_system.json`, `synthetic_tdem_system.json` and `synthetic_aem_system.json`). The panel only pre-fills values for checking.
- Column names are matched to suggest channels (`Q_10M_PPM`, `G01`…).
- Frequencies are never guessed.

QC (dummies, range, spikes, gaps) runs per channel, as for magnetics. Gridding accepts any channel and can interpolate log10(value).

## FDEM: horizontal coplanar half-space response

For HCP coils (vertical dipoles) at separation r and common height h:

Hs/Hp = −r³ ∫₀^∞ r_TE(λ) λ² e^{−2λh} J0(λr) dλ,   r_TE = (λ − u)/(λ + u),  u = √(λ² + γ²)

- **Integral**: evaluated with Key's (2009) 201-point J0 digital filter, as packaged by libdlf (filter coefficients CC BY 4.0).
- **h = 0, closed form**: Hz/Hp = 2/(γr)² [9 − (9 + 9γr + 4γ²r² + γ³r³) e^{−γr}] (Ward & Hohmann 1988). For |γr| < 0.5 it is evaluated by its exact Taylor series, g²/4 − 4g³/15 + g⁴/8 − 4g⁵/105 + …, to avoid cancellation.
- **Agreement**: the filter and the closed form agree to better than 1e-8 in the tested cases (B ≈ 0.16 to 1.3). Near B → 0 the filter has an accuracy floor of about 2e-5 relative to Q.

### Low-induction-number (LIN) apparent conductivity

σa = 4Q / (ωμ0 r²)   (McNeill 1980)

valid for B = r/δ ≪ 1 (δ = √(2/(ωμ0σ))), HCP or VCP, coils on the ground.

The series shows the leading error: Q/Q_LIN − 1 ≈ −(16/15)·B. LIN therefore **underestimates** σ by about 5 % at B = 0.05 and 30 % at B = 0.3. The induction number is written for every sample, and samples with B > 0.3 are counted in a warning.

### Layered earth, HCP and VCP

`em.fdem_layered` evaluates any layered earth with the TE reflection coefficient computed upward through the layers
(Ward & Hohmann 1988, eqs. 4.120–4.122). Each layer has a conductivity and a magnetic permeability μ = μ0(1 + χ):
- HCP (vertical dipoles): Hs/Hp = −r³ ∫ r_TE λ² e^{−2λh} J0(λr) dλ;
- VCP (horizontal dipoles, broadside): Hs/Hp = −r² ∫ r_TE λ e^{−2λh} J1(λr) dλ (J1 filter of the same Key set).

It agrees with SimPEG's `Simulation1DLayered` to better than 1e-6 relative. The test cases are: HCP and VCP; half-space
and three layers; heights 0–30 m; susceptibilities up to 0.1 SI. For VCP at low induction number, Q → ωμ0σr²/4, as
for HCP.

### Exact half-space apparent conductivity (HCP and VCP)

The measured quadrature is matched to the half-space Q(σ; f, r, h):
- solved by Brent's method on the **rising branch** of Q(σ), below its maximum;
- samples above the maximum or with Q ≤ 0 are left blank (with a count);
- sensor height is honoured per sample;
- the in-phase is not used (it carries susceptibility effects, which are not modelled);
- VCP channels use the VCP half-space response (since 0.55.0).

### Validation (synthetic survey)

The synthetic ground survey has 4 480 stations, each a homogeneous half-space. The exact solution recovers the true σ:

| Statistic | Ratio σa / σ true |
|---|---|
| Median | 1.000 |
| 1st–99th percentile | 0.97–1.03 |

The 99 % range reflects the 0.5 % + 20 ppm noise. LIN on the same data is biased low:

| Zone | LIN median ratio |
|---|---|
| Schist (10 mS/m, B up to 0.16) | 0.83 |
| Fault zone (80 mS/m, B ≈ 0.45) | 0.54 |

## TDEM: central-loop half-space response

Step-off current, loop radius a, receiver at the centre, half-space σ (Ward & Hohmann 1988, eq. 4.98):

|∂Bz/∂t| / m = F(θa) / (π a⁵ σ),   θ = √(μ0σ/(4t)),   m = Iπa²

with F(x) = 3 erf(x) − (2/√π) x (3 + 2x²) e^{−x²}.

F′(x) = (8/√π) x⁴ e^{−x²}, so F(x) = 3·P(5/2, x²), the regularised incomplete gamma function. This form is free of cancellation at late time. Square loops are treated as the circular loop of equal area (a = side/√π), and the processing record says so.

### Two independent implementations agree

The closed form agrees with SimPEG's 1-D layered TDEM simulation (Hankel/Fourier transforms of the layered-earth kernel):
- to 1e-5 relative between 0.01 and 3 ms (tested to 1e-4);
- to 1e-3 at 8 ms.

### Late-time apparent resistivity

ρa = μ0/(4πt) · [2μ0 / (5 t η)]^{2/3},   η = |∂Bz/∂t|/m   (Spies & Frischknecht 1991)

This is the θa → 0 limit. At early times it is biased **high**: +26 % at θa ≈ 0.7 for a 28 m radius loop at 10 µs over 50 Ω·m.

### Exact half-space apparent resistivity

At fixed t, the response is not monotonic in σ: it has an early-time and a late-time branch (Spies & Eggers 1986).
- The exact solution is taken on the late-time branch only (θa below the maximum of F(x)/x², at x ≈ 1.614).
- Gates with no late-branch solution are blank and counted.
- On a half-space it returns σ exactly (tested to 1e-8).
- On the synthetic two-layer soundings the earliest gate gives 49 Ω·m over the 50 Ω·m regolith, where late-time ρa gives 62 Ω·m.

### Other rules

- Values ≤ 0 (sign reversals from IP, superparamagnetic or 3-D effects, or noise) are blank and counted.
- Gates earlier than 5× the stated turn-off ramp are listed as ramp-affected; the ramp is not modelled.

## 1-D inversion (layered earth)

*EM panel ▸ 1-D inversion*. Code: `terraforge/geophysics/em1d.py`, processing operation `em.invert_1d`, output kind
`em_model`.

- **Model.** Each sounding is inverted on its own for ln σ of a fixed stack of layers over a basal half-space.
  - Default: 20 layers in all. Thicknesses grow geometrically from the first thickness to the half-space top:
    - FDEM: 0.1 × the smallest coil separation, down to 1.5 × the largest on the ground, or 100 m when the
      median sensor height is above 1 m (airborne);
    - TDEM: 2 m, down to 300 m.
- **Regularisation.** Smooth (Occam-like; Constable et al. 1987): SimPEG `WeightedLeastSquares` on the layer mesh,
  with α_s = 10⁻³ towards a homogeneous reference and first-derivative smoothness in depth.
  - The reference is the median LIN σa (FDEM) or the late-time ρa (TDEM) of the sounding.
  - β starts from the largest eigenvalue and is halved each iteration. The inversion stops at χ² ≤ 1 or after
    `max_iter` (default 40).
- **FDEM.** HCP and VCP coil pairs at the stated height (per sample or constant). Data are the in-phase and
  quadrature in ppm; the in-phase is optional. Errors default to 5 % + 20 ppm. Susceptibility is either held fixed
  (uniform, default 0) or inverted (see *Magnetic susceptibility (FDEM)* below). Starting model: the median LIN σa on
  the ground; at a height the best homogeneous half-space (the LIN estimate assumes coils on the ground).
- **Unbounded failures.** Without susceptibility the model is unbounded. Data the 1-D model cannot fit can drive
  ln σ to overflow, and the forward then returns NaN. Such a sounding is inverted again with σ bounded to
  10⁻⁵–10 S/m (SimPEG `ProjectedGNCG`), and the operation reports how many were.
- **TDEM, central loop.** The circular loop of the stated radius, or of equal area for a square one; receiver at the
  centre. Data: dBz/dt per unit current. Starting model: the late-time ρa.
- **TDEM, offset loop and airborne.** The transmitter is the registered loop as a horizontal wire polygon (square
  from its side; a circle as a 72-sided polygon of equal area), its current integrated along every segment (SimPEG
  `LineCurrent`), or a vertical magnetic dipole. It is at the registered height (per sample or constant; required
  for airborne systems), the receiver at its offset (in-line and vertical offsets may vary per sample). Data: dBz/dt
  per unit current (loops) or dBz/dt or dBx/dt per unit moment (dipole). Starting model: the best homogeneous
  half-space (misfit on 9 conductivities half a decade apart, refined by a parabola).
- **TDEM waveform.** Step-off, linear ramp-off, or the registered piecewise-linear current, convolved with the step
  response by SimPEG (Gauss–Legendre quadrature over each segment).
- **TDEM errors.** 5 % + a floor, by default 1 % of the median of the last gate. **Set the floor to the noise level
  of the late gates** (the panel has a field for it): a floor below the real noise makes the late gates impossible
  to fit (χ² > 2 on the sample airborne line with the default; 0.76 with the data's 0.001 pV/(A·m⁴)).
- **Output.** σ per layer per sounding, χ², iterations, observed and predicted data (`em_model.npz`). The viewer
  shows, per line, the resistivity section against distance and depth below the ground, with the χ² of every
  sounding above it and the system (transmitter, receiver offset, component, waveform, heights). CSV export: one row per sounding and layer.
- **Validation** (`tests/test_em1d.py`):
  - *Layered FDEM synthetic*: 10 mS/m (5 m) over 100 mS/m (7 m) over 5 mS/m. HCP and VCP at 10/20/40 m, data
    computed with this application's kernel (not SimPEG's), 1 % noise. Results: χ² 0.91; conductive peak at 6.5 m
    (true 5–12 m); 110 mS/m (true 100); top 7.7 mS/m (true 10).
  - *Sample TDEM soundings* (25, two-layer earth), median ratio to the true model:

    | Quantity | Median ratio |
    |---|---|
    | Regolith σ | 1.03 |
    | Bedrock σ | 0.94 |
    | Interface depth (the smooth transition places it deeper) | 1.22 |

    The conductive fault zone is resolved.
  - *Sample FDEM survey* (every ~150th station, half-spaces): median ratio of the top-20 m σ to the true σ is 1.03.
  - The sample TDEM data were computed with SimPEG's 1-D simulation, the same engine as the inversion. The layer
    stacks differ, so the inversion is not exact, but this is not an independent check of the TDEM forward. That
    forward was checked against the central-loop formula elsewhere in this document.
- **Validation of the airborne geometry and waveforms** (`tests/test_aem.py`):
  - vertical dipole on a half-space, receiver at 30 and 100 m: SimPEG = the closed-form transient field (Ward &
    Hohmann 1988) to 10⁻³ at every time from 10 µs to 10 ms, including the early-time sign reversal;
  - wire loop 2 m × 2 m seen from 120 m = the dipole (10⁻³); a 72-gon of equal area at the centre = the circular loop
    (2·10⁻³) = the analytic central-loop response (10⁻³);
  - receiver outside a square loop: the early-time sign is reversed, and in-line ±x and cross-line y give the same
    response (symmetry);
  - trapezoidal waveform (0.5 ms ramp-on, 100 µs ramp-off): SimPEG = an independent adaptive quadrature of the
    analytic central-loop step-off response convolved with the current (10⁻³); the two-point waveform equals the
    linear ramp-off (10⁻⁶);
  - *Sample airborne line* (every 5th of 50 soundings, errors 5 % + 0.001 pV/(A·m⁴)): χ² median below 1, none above
    2; median ratio to the true model: cover σ 1.07, bedrock σ 0.98. The same data inverted as a central loop on
    the ground with a step-off — ignoring the height, the offset and the waveform — are fitted as well (1-D
    equivalence) but give a cover about 15 times too resistive: the geometry is not optional.
- **Magnetic susceptibility (FDEM).** Optional (*Susceptibility: inverted (uniform)*, parameter
  `invert_susceptibility`; needs the in-phase of every channel). One susceptibility χ (SI) per sounding, the same in
  every layer (μ = μ0 (1 + χ), SimPEG `ChiMap`), is inverted together with ln σ of the layers:
  - why it matters: a susceptible ground adds a nearly frequency-independent negative in-phase, largest at the low
    frequencies, and hardly changes the quadrature (Beard & Nyquist 1998; Huang & Fraser 1998). With μ = μ0 the
    1-D model cannot fit it and distorts the conductivities instead;
  - χ is bounded to 0–1 SI and σ to 10⁻⁵–10 S/m (projected Gauss-Newton); a weak smallness (weight 10⁻²) pulls χ
    towards 0, so it stays 0 where the data do not need it;
  - **why only one uniform value.** A χ per layer was tried and rejected: with five frequencies it is not
    resolved — χ spread to the surface and the deep resistivities collapsed to 0–1 Ω·m on the test case. A single
    value is what the data constrain. For a susceptible layer at depth it is an **apparent**, smaller value, and its
    depth is not recovered;
  - in LCI each sounding has its own χ, without a lateral constraint on it;
  - about 3 s per sounding (11–12 Gauss-Newton iterations typically), against about 1 s without χ.
- **Validation of the susceptibility** (`tests/test_em_susceptibility.py`; five HCP frequencies 400–140 000 Hz, 8 m,
  30 m height, data from SimPEG's 1-D simulation with a fixed μ, independent of the inversion's χ parametrisation,
  noise 2 % + 5 ppm):
  - derivatives with respect to ln σ and χ: Jvec = finite differences (relative 10⁻⁵), Jtvec its adjoint (10⁻⁸);
  - uniform χ 0.02 over two layers: χ recovered within ±0.004, top σ within a factor 1.6, χ² below 1.5; with χ held
    at 0 the same data give χ² more than five times larger;
  - no susceptibility: χ below 0.005;
  - χ 0.05 only between 20 and 50 m: an apparent χ between 0.001 and 0.03 fits the data — the limitation above;
  - LCI of six soundings, χ 0.03 in two: each χ within ±0.006.
  - *Sample helicopter FDEM line* (every 2nd of 101 soundings, errors 2 % + 5 ppm; measured by hand, the test suite
    uses every 5th):

    | | With χ | Without χ |
    |---|---|---|
    | χ² median (all 51) | 0.88, none above 2 | 0.77, 6 above 2 |
    | χ² median in the susceptible segment (7 soundings) | 0.76 | 14.8 |
    | χ in the segment (true 0.03) | 0.031–0.035 | — |
    | χ outside the segment (true 0) | median 0, at most 0.012 | — |
    | Cover σ, median ratio to the truth | 1.00 | 1.01 |
    | Bedrock σ in the segment, median ratio | 1.17 | 0.01 (100 times too conductive) |

    Without χ, 3 soundings of the segment failed unbounded and were inverted again with bounds. The spurious χ of
    up to 0.012 SI where there is none (at the start of the line, over the 250 Ω·m unit) is the size of what noise
    and the trade-off with the conductivities produce here: do not interpret values of about 0.01 SI on their own.
    LCI with χ: χ 0.031–0.039 in the segment, at most 0.009 outside, χ² median 0.78, in 1.5 minutes against 4.
- **Laterally constrained inversion (LCI).** Optional (*Soundings: laterally constrained*). The soundings of each
  line are inverted together, as in the LCI of Auken & Christiansen (2004) and Auken et al. (2005), but with the
  same smooth many-layer models (not a few layers with sharp interfaces):
  - one data misfit over all the soundings of a segment (SimPEG `MetaSimulation` of the 1-D simulations);
  - one regularisation on the segment's distance × layer mesh: the vertical smoothness of the independent
    inversion, plus a lateral term on the change of ln σ of each layer between neighbouring soundings, divided by
    their distance;
  - weight: α_x = *lateral* × (median spacing / median layer thickness)²; 1 (default) makes a change of ln σ
    between neighbouring soundings cost as much as between neighbouring layers;
  - the inversion stops when the misfit of the whole segment reaches χ² = 1 — single soundings may fit worse or
    better;
  - a gap longer than 3× (*gap factor*) the median spacing starts a new segment; segments are cut at 300 soundings;
    a segment of one sounding is inverted alone; the starting and reference model is the median of the soundings'
    starting conductivities.
  - **Lateral weight in practice.** On the test line, weights 0.3–3 give nearly the same model. Because the misfit
    target is fixed, a much larger weight lowers β, which also loosens the vertical smoothing: weights 10–30 gave
    models rougher in both directions. Keep it near 1 unless there is a reason.
- **Validation of the LCI** (`tests/test_lci.py`):
  - derivatives of the stacked simulation: Jvec = finite differences (relative 1e-6), Jtvec its adjoint (1e-10);
  - synthetic line of 12 central-loop soundings (30 Ω·m cover, 20–60 m thick, over 300 Ω·m; 8 % noise, errors 8 %):
    χ² 0.8–1.2; ln σ error to the true model 0.46 against 0.50 for independent soundings, and lateral roughness
    (mean |Δ ln σ| between neighbours) 0.07 against 0.27;
  - TDEM sample (25 soundings): one segment, χ² 0.7–1.3; ln σ error 0.236 against 0.253, roughness 0.106 against
    0.121;
  - **a sharp lateral change is smoothed away.** In the demo the sounding over the narrow conductive fault zone
    (T15, 2.8 km) is pulled towards its neighbours: χ² 11.8 (3.7 with weight 0.1), while the rest of the line is
    fitted to about 0.4 so that the whole line reaches χ² 1. The operation warns about every sounding with χ² > 2;
    compare with the independent models before interpreting such a place;
  - on the airborne sample (25 soundings, every second): cover ×1.04, bedrock ×0.95, χ² 0.65, about 3 minutes
    (checked by hand, not in the test suite).
- **Limitations:**
  - 1-D: lateral changes and 3-D bodies give artefacts; the LCI ties neighbours together, it does not model 2-D or
    3-D effects;
  - LCI: smooth models only (no few-layer sharp-interface parametrisation, no constraints on interface depths), no
    spatially constrained inversion across lines, no model uncertainty;
  - smooth models spread interfaces over several layers;
  - FDEM susceptibility: one uniform value per sounding (apparent for a layer at depth), no frequency-dependent
    (superparamagnetic) permeability; TDEM ignores susceptibility; IP is not modelled;
  - TDEM: the loop is level (no pitch or roll), the receiver is not tilted, the cross-line offset is constant; the
    system's low-pass filters, gate-window integration and the repetition of the waveform (earlier half-cycles,
    bipolar base frequency) are not modelled; the waveform is piecewise linear (curved turn-offs must be sampled);
    coincident loops are not supported;
  - about 1 s per sounding (central loop) to 3–10 s (polygonal loop with a waveform), at most 3 000 soundings per run
    (use the stride).

## Viewer

*Profiles and soundings* plots the channels of one line against distance:
- σa, ρa and TDEM gates on log scales;
- clicking a station shows its sounding: σa, quadrature and in-phase against frequency, or the decay or ρa against time;
- SVG export.

## References

- Auken, E. and Christiansen, A. V. (2004). Layered and laterally constrained 2D inversion of resistivity data.
  *Geophysics* 69(3).
- Auken, E., Christiansen, A. V., Jacobsen, B. H., Foged, N. and Sørensen, K. I. (2005). Piecewise 1D laterally
  constrained inversion of resistivity data. *Geophysical Prospecting* 53, 497–506.

- Beard, L.P. & Nyquist, J.E. (1998). Simultaneous inversion of airborne electromagnetic data for resistivity and
  magnetic permeability. *Geophysics* 63(5), 1556–1564. doi:10.1190/1.1444452
- Huang, H. & Fraser, D.C. (1998). Magnetic permeability and electrical resistivity mapping with a multifrequency
  airborne EM system. *Exploration Geophysics* 29(2), 249–253. doi:10.1071/EG998249
- Ward, S.H. & Hohmann, G.W. (1988). Electromagnetic theory for geophysical applications. In Nabighian (ed.), *Electromagnetic Methods in Applied Geophysics*, Vol. 1, SEG, 131–311.
- McNeill, J.D. (1980). *Electromagnetic terrain conductivity measurement at low induction numbers*. Geonics Technical Note TN-6.
- Spies, B.R. & Frischknecht, F.C. (1991). Electromagnetic sounding. In Nabighian (ed.), Vol. 2, 285–425.
- Spies, B.R. & Eggers, D.E. (1986). The use and misuse of apparent resistivity in electromagnetic methods. *Geophysics* 51(7), 1462–1471.
- Constable, S.C., Parker, R.L., Constable, C.G. (1987). Occam's inversion: a practical algorithm for generating
  smooth models from electromagnetic sounding data. *Geophysics* 52(3), 289–300.
- Heagy, L.J., Cockett, R., Kang, S., Rosenkjaer, G.K., Oldenburg, D.W. (2017). A framework for simulation and
  inversion in electromagnetics. *Computers & Geosciences* 107, 1–19.
- Key, K. (2009). 1D inversion of multicomponent, multifrequency marine CSEM data. *Geophysics* 74(2), F9–F20.
- Werthmüller, D. et al. libdlf, Library for Digital Linear Filters (BSD-3-Clause).

## Synthetic samples

All of these are **synthetic**:
- `synthetic_fdem_ground_utm23s.csv`, with its system file and truth file;
- `synthetic_tdem_soundings_utm23s.csv`, with its system file and two-layer truth model;
- `synthetic_aem_line_utm23s.csv`: 50 airborne TDEM soundings of a generic helicopter-style system (octagonal loop,
  offset receiver, trapezoidal waveform), with its system file and two-layer truth model;
- `synthetic_hem_line_utm23s.csv`: 101 airborne FDEM soundings of a generic helicopter bird (five HCP frequencies,
  8 m), crossing a susceptible segment (0.03 SI between 1400 and 2000 m), with its system file and truth model.

See `sample-data/README.md`.
