# Licensing decision

**TerraForge GIS is licensed under AGPL-3.0-or-later.**

## Why the AGPL

- The primary deployment model is a **network service**: self-hosted servers used by survey teams, universities and companies.
- With the GPL, someone could modify the software and offer it to users over a network without sharing the changes. The AGPL's §13 closes that gap: users who interact with a modified version over a network are entitled to its source.
- This protects the users' control over the software that processes their scientific data, which is a core principle of the project.
- Organisations running it internally (including commercially) are not restricted, and their own data is never covered by the licence.

## Alternatives considered

| Licence | Assessment |
|---|---|
| GPL-3.0 | Same copyleft as AGPL for distribution, but no network clause. A valid choice if a desktop-only distribution becomes primary. |
| MIT / Apache-2.0 | Maximises adoption, but allows closed forks of a network GIS. Rejected because user control is an explicit project goal. |

## Dependency compatibility

See `dependency-licenses.md`, generated from the installed packages.

- All Python and JavaScript runtime dependencies are permissive or weak-copyleft: MIT, BSD, Apache-2.0, ISC, PSF, MPL-2.0, LGPL-3.0 (psycopg). Each is compatible with AGPL-3.0.
- **GemPy 2026.0.3 and gempy_engine 2026.0.3.post1** (EUPL-1.2), checked for this exact version at integration time:
  - TerraForge imports them as unmodified libraries.
  - EUPL-1.2 Art. 5 and its Appendix list AGPL-3.0 among the compatible licences. A combined work distributed under AGPL-3.0-or-later is therefore permitted.
  - Their copyright and licence notices are kept (`THIRD_PARTY_NOTICES.md`, the packages' `dist-info`).
  - They run on the NumPy backend. PyTorch (BSD-3) is optional and not installed.
- **three.js** (MIT) is used for the 3-D viewer.
- **PostGIS** (GPL-2.0-or-later) runs inside a separate PostgreSQL server and is accessed over SQL. It is not linked into TerraForge.
- **Candidate future dependencies**, checked before adoption:

| Library | Licence | Compatibility |
|---|---|---|
| pyGIMLi | Apache-2.0 | compatible with (A)GPL-3 |
| SimPEG | MIT | compatible |
| ObsPy | LGPL-3.0 | compatible |
| PyVista / VTK | MIT / BSD-3 | compatible |
| PDAL | BSD | compatible |

No dependency is treated as "open source" without its licence being checked. The automated report flags unknown licences for manual review.
