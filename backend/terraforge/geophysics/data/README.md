# Bundled reference data

## igrf14coeffs.txt

International Geomagnetic Reference Field, 14th generation (IGRF-14):
Schmidt semi-normalised spherical-harmonic coefficients (nT) of the main
field for 1900.0–2025.0 in 5-year epochs, plus the predictive secular
variation (nT/yr) for 2025.0–2030.0.

- Source: IAGA Division V, Working Group V-MOD, distributed by NOAA NCEI at
  https://www.ngdc.noaa.gov/IAGA/vmod/coeffs/igrf14coeffs.txt
  (MD5 `3606931c15c9234d9ba8e2e91b729cb0`, identical to the file in the
  Zenodo record below). The file is shipped unmodified.
- Licence: Creative Commons Attribution 4.0 International (CC BY 4.0).
- Cite as:
  - IAGA Division V, Working Group V-MOD (2024). *International Geomagnetic
    Reference Field — the 14th generation (IGRF-14)* [Data set]. Zenodo.
    https://doi.org/10.5281/zenodo.14012302
  - Beggan, C. D. et al. (2026). International geomagnetic reference field:
    the fourteenth generation. *Earth, Planets and Space* 78, 127.
    https://doi.org/10.1186/s40623-025-02360-0

## us_nga_egm96_15.tif

EGM96 geoid undulation N (m) relative to the WGS 84 ellipsoid, on a 15-minute
worldwide grid of point values (1440 × 721 nodes, pixel centres at the nodes,
longitudes -180 … 179.75, latitudes 90 … -90). Tide-free system.

- Source: the PROJ-data package, file `us_nga/us_nga_egm96_15.tif`
  (https://github.com/OSGeo/PROJ-data), a GeoTIFF conversion of NGA's
  `egm96_15.gtx`. Shipped unmodified;
  SHA-256 `db493027562c9b004d7220fa881f5603adada4e1c5029b933fa7de4547b0e78d`.
- Licence: public domain (US National Geospatial-Intelligence Agency; the
  file's TIFF copyright tag reads "Derived from work by NGA. Public Domain").
- Reference: Lemoine, F.G. et al. (1998). *The Development of the Joint NASA
  GSFC and the National Imagery and Mapping Agency (NIMA) Geopotential Model
  EGM96*. NASA/TP-1998-206861.

## hardisp_tides.txt

Doodson multipliers (τ s h p N′ ps) and Cartwright–Tayler–Edden amplitudes of the 342 tides used to interpolate
ocean-loading admittances. These are the data of the IERS program HARDISP.F (D. C. Agnew; IERS Conventions Center,
2008), taken from their reproduction in Orekit (`OceanLoading.java`, Apache-2.0,
https://github.com/CS-SI/Orekit), extracted programmatically and unmodified in value.

- Licence: IERS Conventions Software License (derived work; see the notice in `../oceanload.py` and
  THIRD_PARTY_NOTICES.md). Publications using results obtained with it should acknowledge HARDISP.
- References: Cartwright & Tayler (1971); Cartwright & Edden (1973); Petit & Luzum (2010), IERS Technical Note 36, ch. 7.

