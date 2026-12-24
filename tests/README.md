# Running the tests

From the repository root, run the full unit suite with Python's `unittest`:

```bash
python -m unittest discover -s tests
```

Home Assistant does not need to be installed or running. The tests provide lightweight stubs for Home Assistant imports, including the entity registry, and mock vehicle API calls. When adding a Home Assistant import to the integration, check that the standalone suite still discovers all tests and extend the shared stubs if needed.
