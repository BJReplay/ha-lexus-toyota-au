# Running the tests

From the repository root, run the full unit suite with Python's `unittest`:

```bash
python -m unittest discover -s tests
```
or
```bash
python3 -m unittest discover -s tests
```

Home Assistant does not need to be installed or running. The tests provide lightweight stubs for Home Assistant imports, including the entity registry, and mock vehicle API calls. When adding a Home Assistant import to the integration, check that the standalone suite still discovers all tests and extend the shared stubs if needed.

You can run a subset of tests with (for example)

```bash
python3 -m unittest discover -s tests -p "test_live*.py"
```

