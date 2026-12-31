# Radiometrics (airborne and ground gamma-ray spectrometry)

<!-- docs-header -->
[Documentation](../README.md) › [Scientific reference](README.md)

> Gamma-ray spectrometry: reduction of multichannel spectra to K, eU and eTh (NASVD, backgrounds, stripping, height, sensitivities), registration, per-channel QC, air absorbed dose rate, ratios and ternary images.
<!-- /docs-header -->

<!-- toc -->
**Contents**

- [Spectral processing: spectra → K, eU, eTh](#spectral-processing-spectra--k-eu-eth)
- [Registration](#registration)
- [Quality control (per channel)](#quality-control-per-channel)
- [Air absorbed dose rate](#air-absorbed-dose-rate)
- [Ratios](#ratios)
- [Ternary image](#ternary-image)
- [Synthetic sample](#synthetic-sample)
<!-- /toc -->

Implementation:
- `backend/terraforge/geophysics/radiometrics.py`: dose rate, masked ratios, percentile stretch, ternary composite (pure functions);
- `backend/terraforge/services/geophysics.py`: survey registration (`method = radiometrics`), per-channel QC;
- `backend/terraforge/geophysics/gammaspec.py`: spectrum processing (windows, NASVD, backgrounds, stripping, STP height, attenuation; pure functions);
- operations `radiometrics.spectral`, `geophysics.grid` (with `channel`), `radiometrics.derived`, `radiometrics.ternary`, `radiometrics.grid_ratio`;
- API `GET /api/datasets/{id}/gamma/spectra` (mean spectra, NASVD components, stored raw and cleaned spectra) and the viewer `frontend/src/components/Gamma.tsx`.

Tests:
- `tests/test_radiometrics.py` (IAEA coefficients, ratio masking, stretch, unit recovery on the synthetic survey, per-channel QC, RGBA tile transparency);
- `tests/test_gamma_spectral.py` (windows, stripping against the mixing it inverts, STP height, NASVD on a low-rank set, noise-free and noisy synthetic spectra, operation and API);
- E2E `test_radiometrics_workflow`, `test_gamma_spectral_processing`.

## Spectral processing: spectra → K, eU, eTh

**Geophysics ▸ Process gamma-ray spectra** (operation `radiometrics.spectral`) reduces multichannel spectra to ground
concentrations, following IAEA-TECDOC-1363 (2003), chapter 5.

**Input:**
- a point layer with one spectrum per point, in fields named by a prefix and the channel number (e.g. `CH000` … `CH255`; at least 64
  channels, numbered from 0 without gaps), in counts;
- the live time of each spectrum, the cosmic channel (above 3 MeV, counts or cps), the height above ground, the air temperature and
  pressure (fields or constants);
- the **system file**: the spectrometer's calibration (JSON; the dialog loads it, and the API takes it as `calibration`):

| Key | Content |
|---|---|
| `gain_kev`, `offset_kev` | Linear energy calibration: energy of each channel centre |
| `aircraft_cps`, `cosmic_per_cps`, `radon_cps` | Backgrounds per window (K, U, Th, TC) |
| `stripping` | α, β, γ, a (and b, g) on the ground; their change per metre of STP height |
| `attenuation_per_m` | Window attenuation coefficients in air at STP |
| `sensitivity`, `nominal_height_m` | Stripped, background-free cps per % K / ppm eU / ppm eTh at the nominal height |

Nothing in the calibration is assumed. The only built-in values are the standard windows and, when the file gives no
altitude increments, the IAEA ones.

**Steps:**
1. **Live time**: counts ÷ live time. Dead time must already be in the live time.
2. **NASVD** (optional; Hovgaard 1997; Hovgaard & Grasty 1997; Minty & McFadden 1998). Each spectrum is divided by √(cᵢ·mⱼ),
   where cᵢ is its total count and mⱼ the mean spectral shape (unit sum), so Poisson noise has about unit variance in every channel.
   The matrix is decomposed by SVD and rebuilt from the first *k* components. The viewer plots the fraction of the sum of squares per
   component: signal components stand above a flat tail of noise components.
3. **Windows** (IAEA 1991; TECDOC-1363 Table 3.1): K 1370–1570, U 1660–1860, Th 2410–2810, TC 400–2810 keV. A channel that
   straddles a window edge counts in proportion to its overlap.
4. **Aircraft and cosmic background** (eq. 5.4): a + b · n_cosmic per window.
5. **Radon**: a constant per window, as estimated by the survey (over water, upward detectors…). It is not estimated here.
6. **Effective height** (eq. 5.13): h_STP = h · 273.15/(273.15 + T) · P/101.325 (T in °C, P in kPa).
7. **Stripping** (eq. 5.11), with α, β, γ increased linearly with h_STP (Table 5.1, after IAEA 1991: 0.00049, 0.00065 and 0.00069
   per metre, unless the system file gives its own):
   - Th_c = (Th − a·U) / (1 − aα)
   - U_c = (U − α·Th) / (1 − aα)
   - K_c = K − β·Th_c − γ·U_c

   With non-zero b and g, the full 3 × 3 system is solved instead; it reduces to these equations for b = g = 0.
8. **Height attenuation** (eq. 5.12): n(H) = n(h_STP) · exp(−μ (H − h_STP)), to the nominal height H.
9. **Concentrations** (eq. 5.14): C = n / S.

**Output:**
- a new point layer, registered as a radiometric survey in % and ppm. Spectrum fields are dropped; the other fields are kept;
- `H_STP_M`, window count rates `K_WIN_CPS`, `U_WIN_CPS`, `TH_WIN_CPS`, `TC_WIN_CPS` (after NASVD, before corrections),
  `TC_CORR_CPS`, and `K_PCT`, `EU_PPM`, `ETH_PPM`;
- the source layer is not changed;
- the processing chain is written into the registration (`corrections_applied`) and the calibration into the layer metadata
  (`gamma_spectral`).

Gridding, dose rate, ratios and the ternary image then work as for any corrected survey.

**Validation** (`tests/test_gamma_spectral.py`; synthetic sample, 744 spectra):
- **Noise-free spectra** through the full chain recover the true concentrations within 1 % (K, eTh) and 3 % (eU) for every spectrum.
  This is the error of the approximations: linear change of the stripping ratios with height, one exponential per window.
- **Noisy spectra** — standard deviation of the error:

  | | K (%) | eU (ppm) | eTh (ppm) |
  |---|---|---|---|
  | Without NASVD | 0.178 | 0.99 | 1.65 |
  | NASVD, 2 components | 0.33 | 0.31 | 0.69 |
  | NASVD, 3 components | 0.161 | 0.25 | 0.51 |
  | NASVD, 4 components | 0.160 | 0.25 | 0.54 |
  | NASVD, 8 components | 0.161 | 0.26 | 0.62 |

  The singular values show three signal components above the noise tail, and three is indeed the best choice. Two remove signal:
  the K error doubles. More than three keep some noise. NASVD reduces the noise about 4 times in eU and 3 times in eTh, and hardly
  at all in K, as Dickson & Taylor (1998) also found for K.
- **Bias**: the mean error of this sample is +0.08 ppm eU. That comes from the counting noise of this realization (NASVD keeps the
  mean of the noise): over 20 other noise realizations of the same spectra, the mean error is −0.008 ± 0.007 ppm eU.
- **Library checks**: stripping inverts the mixing it models exactly (closed form and matrix); a channel straddling a window edge is
  split by overlap; NASVD of a rank-3 Poisson set cuts the error more than 4 times.

**Synthetic data** (`synthetic_gamma_spectra_utm23s.csv`, `synthetic_gamma_system.json`, `synthetic_gamma_truth.csv`):
- 3 E-W lines, a 1-s spectrum every 40 m, 256 channels of 12 keV;
- simplified response model: photopeaks with 7 % FWHM at 662 keV and a scatter continuum that grows with height. It is not a Monte
  Carlo detector model;
- aircraft, cosmic and radon backgrounds, radar altitude 60–140 m, temperature and pressure, Poisson counts;
- ground concentrations as in the corrected sample, averaged over a 7-point footprint;
- the calibration file is derived from the same model, as pads and test lines would. Its values are in the range of real 33-litre
  systems (α 0.17, β 0.23, γ 0.20, a 0.063; K 55 cps/%, eU 5.5 and eTh 3.5 cps/ppm at 100 m), but they belong to this
  synthetic system only.

**Limitations:**
- every calibration constant comes from the system file, and radon is a constant per window: no radon estimation from upward
  detectors or spectral ratios;
- linear energy calibration, fixed for the survey: no spectrum-by-spectrum drift correction;
- height correction with one exponential per window, adequate for about 50–250 m over subdued topography (TECDOC-1363 §5.5.8);
  no topographic or footprint (deconvolution) correction;
- NASVD on the whole dataset at once: no clustering by spectral shape (Minty & McFadden 1998), no MNF. Like any component
  truncation, it can suppress a real but rare spectral shape. Choose the number of components from the singular values;
- no levelling or micro-levelling of the concentrations.

**Other sources.** Corrected window data from a contractor (K, eU, eTh already processed) are registered directly, as below,
with the corrections stated in *corrections applied*.

References:
- IAEA (2003). Guidelines for radioelement mapping using gamma ray spectrometry data. IAEA-TECDOC-1363, Vienna.
- IAEA (1991). Airborne gamma ray spectrometer surveying. Technical Reports Series No. 323, Vienna.
- Hovgaard, J. (1997). A new processing technique for airborne gamma-ray spectrometer data (noise adjusted singular value
  decomposition). ANS Sixth Topical Meeting on Emergency Preparedness and Response, 123–127.
- Hovgaard, J. & Grasty, R.L. (1997). Reducing statistical noise in airborne gamma-ray data through spectral component analysis.
  Proceedings of Exploration 97, 753–764.
- Minty, B. & McFadden, P. (1998). Improved NASVD smoothing of airborne gamma-ray spectra. *Exploration Geophysics* 29, 516–523.
  doi:10.1071/EG998516
- Dickson, B. & Taylor, G. (1998). Noise reduction of aerial gamma-ray surveys. *Exploration Geophysics* 29, 324–329.

## Registration

| Item | Rule |
|---|---|
| Channels | K, eU and eTh fields are mandatory and must be numeric; total count is optional. |
| Units | Stated per channel: K `%` or `cps`; eU/eTh `ppm` or `cps`. Grids carry the unit of the channel gridded. |
| Quantity | `concentration`, `count_rate` or `dose_rate`; magnetics/gravity quantities are refused. |
| Lines | Line and fiducial fields, as for magnetics; used by QC and profiles. |

The panel recognises common column names (`K_PCT`, `EU_PPM`, `ETH_PPM`…). It only pre-fills the form for the user to confirm and never registers anything automatically.

## Quality control (per channel)

The magnetics line QC is reused on the chosen channel: dummies, range, fourth-difference spikes, gaps and coordinates.
Results are stored **per channel** (`qc_by_channel`).

When gridding, *exclude flagged* uses only the flags of the channel being gridded. If that channel has no QC run, the option is
refused rather than borrowing flags from another channel (a spike in eU says nothing about K).

Small negative concentrations are physically expected after background and stripping corrections. They come from counting statistics, mostly in eU. They are **kept** in the data. `radiometrics.derived` reports how many there are.

## Air absorbed dose rate

D (nGy/h) = 13.078 · K(%) + 5.675 · eU(ppm) + 2.494 · eTh(ppm)

These are the IAEA (2003) conversion factors for the terrestrial air kerma rate at 1 m above an infinite, uniform
source. Reference: IAEA-TECDOC-1363, *Guidelines for radioelement mapping using gamma ray spectrometry data*, Table 2.

Limitations:
- The coefficients assume secular equilibrium in the U and Th series. "eU" and "eTh" are *equivalent* concentrations for exactly this reason.
- The dose rate is a mapping quantity. It is not a radiological protection assessment.

## Ratios

`radiometrics.derived` writes a new point layer with `dose_ngy_h`, `u_th`, `u_k` and `th_k`. The source layer is not modified.

Ratios are left blank (NULL) where the denominator is below a threshold:
- `min_k`, default 0.25 % K;
- `min_th`, default 2 ppm eTh.

Ratios of near-zero values are dominated by noise, and blanking them is the conventional practice. Both thresholds are stored in provenance.

`radiometrics.grid_ratio` computes the same kind of ratio between two co-registered grids, with an explicit `min_denominator`.

## Ternary image

`radiometrics.ternary` builds an RGBA GeoTIFF from three co-registered grids: red = K, green = eTh, blue = eU.
- Each channel is stretched linearly between its own lower and upper percentile (default 2–98 %). The limits are
  stored in `metadata.ternary` and printed in the legend.
- Cells that are NoData in any channel are transparent (alpha band).
- The grids must share size and georeferencing, so grid them with the same cell size from the same survey.

The image is a relative display: the same colour does not mean the same concentrations in two different images.

## Synthetic sample

`synthetic_radiometrics_utm23s.csv` (7 363 points, 100 m line spacing) is **synthetic**. Values are assigned per mapped unit,
with noise. The alteration halo within 150 m of the NE fault adds +2 % K and +0.8 ppm eU. The tests check that gridding
recovers the granite (Ng, 4.2 % K) and quartzite (Pmq, 0.5 % K) values within 0.4 % K, and that the ternary is bright over
the granite and dark over the quartzite.
