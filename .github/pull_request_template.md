## Summary
<!-- Briefly describe what this PR changes and why. -->

## Related Issue / Discussion
<!-- Link any related issue using Closes #<number> or Fixes #<number> -->

## Testing & Verification
- [ ] Full standalone test suite passes (`python3 -m unittest discover -s tests`)
- [ ] Added or updated unit tests in `tests/` for new logic or payload parsing
- [ ] Checked that any new `homeassistant.*` imports work with the shared test stubs in `tests/`
- [ ] Verified changes against a live AU/NZ vehicle or redacted debug payload

### Test & Vehicle Details
- **Unit Test Summary:** <!-- e.g., Ran 42 tests, OK. Added tests for ... -->
- **Stub Changes in `tests/`:** <!-- None, or list updated Home Assistant stubs -->
- **Vehicle / Environment Tested:** <!-- e.g., 2024 Lexus NX 350h (AU), HA 2026.11 -->
- **Live Verification Notes:** <!-- Describe how this was verified on a real vehicle or captured API log -->

## Safety & Architecture Checklist
- [ ] Targets Lexus / Toyota Connected Australia/NZ endpoints only (no NA/EU API contracts)
- [ ] Does not introduce frequent `Refresh vehicle` / `Wake vehicle` polling that could drain the 12V battery
- [ ] User-facing entities follow standard Home Assistant UX (diagnostic raw codes remain disabled by default)
