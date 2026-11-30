# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Curated *Fractured Skies* (Version 24.02) sites that do not yet have EVE
  University wiki pages: `Collapsed Drifter Cache`, `Fabricated Rogue Cache`,
  the four `Ambushed <Empire> Expedition` sites, `SARO Lockup` and
  `SARO Surveillance Outpost`.
- Resizable table and detail panes via mouse dragging on the divider bar
  (double-click to reset) or keyboard shortcuts (`alt+↑`/`alt+↓`,
  `ctrl+↑`/`ctrl+↓`, `alt+0`, and command palette entries), removing the
  20-line height cap and persisting the chosen split ratio in the user config.
- Keyboard shortcuts to scroll the detail panel without leaving the filter
  input (`Shift+↑`/`Shift+↓` or `alt+k`/`alt+j` to scroll, `ctrl+b`/`ctrl+f`
  or `alt+u`/`alt+d` to page), plus automatic scroll reset when selecting a
  different site.
- Persist the selected Textual theme across sessions in the user config file
  (`~/.config/expo-catalog/config.json` / `$EXPO_CATALOG_CONFIG`).

### Changed

- Redesigned the detail panel for readability: grouped metadata sections with
  blank-line spacing and semantic colours, suppressed empty optional rows and
  stray `EWAR: no` artifacts, separated descriptions from source links, and
  grouped enemy waves by room/wave with dynamic column alignment and
  hull-class/tier/EWAR colouring.

### Fixed

- Removed non-site container, structure and beacon-only strings left over from
  the pre-launch *Fractured Skies* Singularity dump (`Rogue Hoard`,
  `Rogue Trove`, `Rogue Stockpile`, `Surveillance Vault`, etc.), and wired
  `EXTRA_SITES` into `curated.generated_sites()`.
- `rules.normalise_space()` now preserves wormhole class ranges (e.g.
  `C1-6 Wormholes` → `C1-C6`) and mixed K-space + wormhole locations (e.g.
  `High-sec, Low-sec, C1-C3 wormholes` → `High, Low, C1-C3`).
- `Enter` (and other priority shortcuts) no longer get intercepted by the main
  screen when the command palette or another modal screen is open.

## [0.1.0] - 2026-11-14

First release.

### Added

- Textual TUI listing every EVE Online cosmic signature and anomaly across
  known space, wormhole space (C1–C6, Thera, shattered, Drifter) and Pochven,
  with Name, Type, Space, Danger, Enemies and Min ship columns and a detail
  panel with the full record and per-wave enemy rows.
- fzf-style filtering (fuzzy terms, `'exact`, `!exclude`, `^prefix`,
  `suffix$`) plus `field:value` terms for `space:`, `type:`, `danger:`,
  `ship:`, `faction:`, `name:`, `ewar:` and `status:`, each negatable with `!`.
- Removed and unverified sites hidden by default; `ctrl+r`, `--all` or a
  `status:` term shows them.
- Catalog database bundled in the package, so `uv tool install` works without
  a checkout; `--db`, `EXPO_CATALOG_DB`, `--refresh` and `--version` options.
- Scraper CLI `python -m scraper fetch|parse|build|check|refresh` over the
  EVE University wiki API, with curated lists for sites the wiki does not
  describe consistently and wiki change detection against
  `data/wiki_state.json`.
- COSMOS complexes and other site pages outside the tracked wiki categories,
  with system security and region resolved through ESI.
- Weekly `Wiki refresh` workflow that rebuilds the catalog and opens a pull
  request when the wiki changed, and a CI workflow running tests, ruff lint
  and format checks.
- MIT license for the code and CC BY-SA 4.0 license for the data derived from
  the EVE University wiki, with attribution and a CCP trademark disclaimer in
  the README and a data credit line in the TUI help.
- Community files: contributing guide, Code of Conduct (Contributor Covenant
  3.0), security policy, issue forms (bug report, data correction, feature
  request), pull request template and CODEOWNERS.
- Dependabot version updates for GitHub Actions and uv dependencies.
- README quick start for players new to Python, screenshots rendered from the
  real app, worked filter examples, a troubleshooting section, badges, and
  Contributing / License / Disclaimer sections.

### Security

- CI hardening: actions pinned to commit SHAs, least-privilege workflow
  permissions, no persisted checkout credentials, and a zizmor audit of the
  workflows.

[Unreleased]: https://github.com/grimmy0/expo-catalog/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/grimmy0/expo-catalog/releases/tag/v0.1.0
