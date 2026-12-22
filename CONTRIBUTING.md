# Contributing to Pharos

Thanks for helping out!

## 1. What must not be in the repository

- Third-party binaries or copied source code.
- Secret or identifying values (network keys, real PAN ids, serial numbers, MAC
  addresses). These are runtime configuration.

## 2. Keep it green

```bash
python3 -m pytest -q
```


Pharos itself needs only the Python standard library and `pyserial`; the tests need `pytest`.

Please keep commits focused and messages descriptive.
