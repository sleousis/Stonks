# Third-party code

Stonks is all rights reserved. Code or data taken from another project lives in our source only under a permissive licence (MIT, BSD, Apache 2.0 and the like), and each such project has a folder here.

## The rule

- One folder per upstream project: `third_party/<project>/`.
- `LICENSE` holds the upstream licence text, copied as it is.
- `README.md` names the upstream repository and the commit or release, lists each Stonks file that copies or translates from it in backticks, and says what changed.
- Each ported file keeps the upstream copyright line in its module docstring and points to the folder here. Under Apache 2.0 the file also says that it was changed and from which upstream file.
- Data files follow the same rule (for example futures rows or market hours).

Code under GPL, LGPL, AGPL, SSPL or the Commons Clause never comes in, not even translated, and whoever writes a clean-room version should not have that source open. `docs/design/open-source-adopt-or-build.md` lists the projects this covers.

## The check

`uv run python -m tools.licence_check` runs in the CI lint job. It fails when a folder here has no `LICENSE`, when the licence is copyleft, or when the README names a file that does not exist. It also checks the licences of the Python and console packages that ship, and looks for copyleft licence headers in `src/` and `web/src/`. `THIRD_PARTY_NOTICES.md` at the repository root says what ships in the image.
