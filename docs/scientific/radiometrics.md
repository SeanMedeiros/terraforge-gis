# Radiometrics (airborne and ground gamma-ray spectrometry)

<!-- docs-header -->
[Documentation](../README.md) › [Scientific reference](README.md)

> Gamma-ray spectrometry window data: registration, per-channel QC, air absorbed dose rate, ratios and ternary images.
<!-- /docs-header -->

Implementation:
- `backend/terraforge/geophysics/radiometrics.py`: dose rate, masked ratios, percentile stretch, ternary composite (pure functions);
- `backend/terraforge/services/geophysics.py`: survey registration (`method = radiometrics`), per-channel QC;
- operations `geophysics.grid` (with `channel`), `radiometrics.derived`, `radiometrics.ternary`, `radiometrics.grid_ratio`.

Tests:
- `tests/test_radiometrics.py` (IAEA coefficients, ratio masking, stretch, unit recovery on the synthetic survey, per-channel QC, RGBA tile transparency);
- E2E `test_radiometrics_workflow`.

## Scope: what TerraForge does and does not do

TerraForge works with **already corrected** window data: K (%), eU and eTh (ppm), optionally total count. It
does **not** process 256/512-channel spectra. That means none of the following:
- energy calibration;
- NASVD/MNF noise reduction;
- aircraft and cosmic background;
- radon removal;
- Compton stripping;
- height attenuation;
- conversion of count rates to concentrations.

Those steps belong to the acquisition contractor's processing (IAEA-TECDOC-1363, 2003). Registration records which corrections the
source states were applied (free text, stored in provenance). Nothing is implied when that field is empty.

Count rates (cps) can be registered, QC'd and gridded. Operations that need concentrations (dose rate, ratios) refuse cps.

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
