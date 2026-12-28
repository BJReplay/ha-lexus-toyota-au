# AI Agent Instructions for `ha-lexus-toyota-au`

This repository provides a Home Assistant custom integration (`custom_components/lexus_toyota_au`) for Lexus and Toyota Connected services in Australia and New Zealand (targeting Home Assistant 2026.11+).

## Core Principles & Boundaries
- **AU / NZ Backend Only:** This integration targets the Australia/New Zealand Lexus and Toyota Connected backend. Do not import or copy authentication flows, endpoints, or API contracts from North American or European integrations (`pytoyoda`, `HA Toyota EU/NA`), as they use different contracts.
- **Native Home Assistant UX:** Stable user-facing features must behave like standard Home Assistant entities—never expose raw debugging hooks as primary entities (except disabled-by-default diagnostic code sensors such as `Connector status code`, `Plug status code`, and `Plug-in history code`).
- **12V Battery & Polling Safety:** Do not introduce automatic polling loops that call `Refresh vehicle` or `Wake vehicle` frequently, as active vehicle wake requests can drain the 12V battery. Standard background polling must read cached cloud status.
- **No Unverified "AI Slop":** Do not open issues or PRs with speculative fixes, hallucinated API endpoints, or unverified changes.

## Testing & Verification Requirements
- **Standalone `unittest` Suite:** Home Assistant does not need to be installed or running. The `tests/` suite provides lightweight stubs for Home Assistant imports (including the entity registry) and mocks vehicle API calls.
- **Mandatory Test Execution:** Before opening any PR, run the full unit test suite from the repository root and confirm all tests pass:
  ```bash
  python3 -m unittest discover -s tests
  ```
- **Extending Home Assistant Stubs:** Whenever you add a new `homeassistant.*` import to `custom_components/lexus_toyota_au`, verify that `python3 -m unittest discover -s tests` still discovers and executes all tests without `ImportError`, and extend the shared test stubs in `tests/` if needed.
- **Targeted Test Runs:** You can run specific test subsets during development using `-p`, for example:
  ```bash
  python3 -m unittest discover -s tests -p "test_live*.py"
  ```
- **Live Vehicle Verification:** Because vehicle capabilities and endpoints vary across Lexus/Toyota AU model years, PRs modifying API payloads, commands, or entity state parsing must document how they were verified against a real vehicle or captured API logs.

## Pull Request Guidelines
- Create a focused branch from `main` for a single issue or feature.
- Check `.github/` for any PR templates and populate every section completely.
- Link related issues using `Closes #<issue-number>` or `Fixes #<issue-number>`.
- State clearly in the PR description:
  1. The result of running `python3 -m unittest discover -s tests` and which new tests were added.
  2. Whether any Home Assistant test stubs in `tests/` were added or modified.
  3. Which vehicle model/year (or redacted debug payload) the changes were verified against.

## Issue Guidelines
- **Check Duplicates:** Search existing Issues and Discussions before creating a new issue.
- **Required Context for Bug Reports:** Include:
  - Vehicle make, model, year, and region (AU or NZ).
  - Home Assistant version and integration version.
  - Redacted debug logs (`custom_components.lexus_toyota_au: debug`).
  - Raw states for disabled diagnostic sensors (`Connector status code`, `Plug status code`, `Plug-in history code`) if reporting EV/PHEV charging or plug-state issues.
