# Third-party notices

Stonks is all rights reserved (see `LICENSE`). It is built on open source software, and this file says where the notices for each part are. The Docker image ships this file, `LICENSE` and the files named below in `/app`.

| What ships | Where its notices are |
|---|---|
| Python packages in the image | `/app/THIRD_PARTY_LICENSES.txt`. The image build writes it from the installed packages: each package, its version, its licence and the licence files it ships. |
| The web console's packages (Angular, RxJS, DOMPurify, Lightweight Charts and others) | `/app/web/dist/3rdpartylicenses.txt`, written by the console's production build. |
| Code and data ported from other projects | `/app/third_party/`, one folder per project with its licence text and the files taken from it. |

## Ported code

| Project | Licence | Used in |
|---|---|---|
| [Qlib](https://github.com/microsoft/qlib) | MIT, Copyright (c) Microsoft Corporation | The Alpha158 factor set |
| [neurotrader888](https://github.com/neurotrader888) research repositories | MIT, Copyright (c) 2023 and 2025 neurotrader888 | The harmonic pattern ratio templates. Several features and example strategies credit these repositories as the source of their ideas. |
| [Vibe-Trading](https://github.com/HKUDS/Vibe-Trading) | MIT, Copyright (c) 2026 Vibe-Trading Contributors | The Landlock file rules and the system call filter of the code strategy sandbox, the reader of filing text and the rules for amended 13F reports |

`third_party/README.md` sets the rule for adding a port.

## The licence check

`uv run python -m tools.licence_check` runs in the CI lint job and again inside the image build. It fails when a package that ships is under GPL, AGPL, SSPL or the Commons Clause, when a console package is under any of those or LGPL, when a package names no licence that someone has checked, when copyleft code sits in `src/` or `web/src/`, and when a `third_party/` folder is incomplete. An LGPL Python package used unchanged is allowed and reported as a note.
