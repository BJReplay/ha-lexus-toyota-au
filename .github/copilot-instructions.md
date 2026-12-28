# GitHub Copilot Instructions

Follow all rules, architectural boundaries, and contribution standards defined in [`AGENTS.md`](../AGENTS.md) at the repository root.

## Mandatory Pre-PR Verification
Before creating or updating any pull request, or concluding a coding task:
1. Run the standalone unit test suite from the repository root and confirm all tests pass:
   ```bash
   python3 -m unittest discover -s tests
   ```
2. If you added any new `homeassistant.*` imports to `custom_components/lexus_toyota_au`, verify test discovery still succeeds and update the lightweight stubs in `tests/` as needed.
3. Ensure no North American or European Toyota/Lexus API contracts or endpoints were introduced (AU/NZ backend only).
4. Ensure no changes introduce aggressive background polling that could trigger unnecessary vehicle wake requests (`Refresh vehicle` / `Wake vehicle`) and drain the 12V battery.

## PR & Issue Output Standards
- Populate all sections of any template in `.github/pull_request_template.md` or `.github/ISSUE_TEMPLATE/`.
- Clearly document test results, any stub updates in `tests/`, and whether changes were verified against a live vehicle or redacted debug logs.
