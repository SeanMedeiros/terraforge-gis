# Electromagnetics (FDEM and TDEM point surveys)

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
| TDEM geometry | Central loop, coincident, offset, airborne or other. Loop side, radius or area; turn-off ramp. |
| Height | Height field (e.g. corrected altimeter) or a constant height; otherwise 0 is assumed **and reported**. |

**System description.** A JSON file can fill the form (see `sample-data/synthetic_fdem_system.json` and `synthetic_tdem_system.json`). The panel only pre-fills values for checking.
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

### Exact half-space apparent conductivity (HCP)

The measured quadrature is matched to the half-space Q(σ; f, r, h):
- solved by Brent's method on the **rising branch** of Q(σ), below its maximum;
- samples above the maximum or with Q ≤ 0 are left blank (with a count);
- sensor height is honoured per sample;
- the in-phase is not used (it carries susceptibility effects, which are not modelled);
- VCP channels are skipped, not substituted.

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

## Viewer

*Profiles and soundings* plots the channels of one line against distance:
- σa, ρa and TDEM gates on log scales;
- clicking a station shows its sounding: σa, quadrature and in-phase against frequency, or the decay or ρa against time;
- SVG export.

## References

- Ward, S.H. & Hohmann, G.W. (1988). Electromagnetic theory for geophysical applications. In Nabighian (ed.), *Electromagnetic Methods in Applied Geophysics*, Vol. 1, SEG, 131–311.
- McNeill, J.D. (1980). *Electromagnetic terrain conductivity measurement at low induction numbers*. Geonics Technical Note TN-6.
- Spies, B.R. & Frischknecht, F.C. (1991). Electromagnetic sounding. In Nabighian (ed.), Vol. 2, 285–425.
- Spies, B.R. & Eggers, D.E. (1986). The use and misuse of apparent resistivity in electromagnetic methods. *Geophysics* 51(7), 1462–1471.
- Key, K. (2009). 1D inversion of multicomponent, multifrequency marine CSEM data. *Geophysics* 74(2), F9–F20.
- Werthmüller, D. et al. libdlf, Library for Digital Linear Filters (BSD-3-Clause).

## Synthetic samples

All of these are **synthetic**:
- `synthetic_fdem_ground_utm23s.csv`, with its system file and truth file;
- `synthetic_tdem_soundings_utm23s.csv`, with its system file and two-layer truth model.

See `sample-data/README.md`.
