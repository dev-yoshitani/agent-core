# Third-Party Notices

This repository (`agent-core`) includes third-party components under `writing/vendor/` with their original license texts preserved.

## 1. `tsuzuri` (`writing/vendor/tsuzuri/`)
- **Copyright**: Copyright (c) 2026 MaryCache
- **License**: MIT License
- **License file**: `writing/vendor/tsuzuri/LICENSE`
- **Scope**: Vendored canonical files tracked in `writing/manifest/versions.json` (`v1.2.0`).

## 2. `yomiyasu` (`writing/vendor/yomiyasu/`)
- **Copyright**: Copyright (c) 2026 nanaism
- **License**: MIT License (`writing/vendor/yomiyasu/LICENSE`)
- **Unicode Data Copyright & License**: Copyright (c) 1991-2026 Unicode, Inc. — UNICODE LICENSE V3 (`writing/vendor/yomiyasu/UNICODE-LICENSE.txt`)
- **Scope**: Vendored canonical scripts, references, and rules tracked in `writing/manifest/versions.json` (`v3.4.1`).
- **Excluded asset**: Upstream `assets/algo-artis.png` is intentionally excluded from `agent-core` (and its wheel/release archives) because it is not referenced by any script or skill runtime and its standalone image/logo redistribution terms could not be independently verified.

## 3. Project page (`site/`)

These are used only by the [project page](https://dev-yoshitani.github.io/agent-core/). They are not part of the `agent-core` package.

- **Fonts** (`site/fonts/`, cut down to the characters the page uses): BIZ UDPGothic and BIZ UDGothic, Copyright 2022 The BIZ UDGothic Project Authors; Archivo, Copyright 2020 The Archivo Project Authors — SIL Open Font License 1.1 (`site/fonts/OFL.txt`)
- **Pyodide** 314.0.8: Mozilla Public License 2.0. `tools/build_site.py` downloads it when the page is built, and it is not stored in this repository. Source code: <https://github.com/pyodide/pyodide>
