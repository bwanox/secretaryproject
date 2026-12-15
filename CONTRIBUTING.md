# Contributing

Please discuss substantial changes with the maintainers before investing in them. Keep changes focused, include regression tests for behavior changes, and preserve the existing MIT license and third-party notices.

## Local development

Python 3.11 is used by CI. From the repository root:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q
ruff check app tests
```

The default pytest configuration excludes `tests/integration`; those tests can require external services or machine access. Review their code and `tests/integration/README.md` before running them. Do not run automation against real accounts or grant microphone, camera, screen, or accessibility permissions merely to run unit tests. Use test fixtures and mocks for external services.

For frontend compilation, run `cd desktop && npm ci && npm run build`. Electron and optional voice, vision, browser, model and database functionality require additional dependencies and setup; see the README and the `requirements-*.txt` files. Never commit `.env`, credentials, personal data, recorded media or local profiles. Remove sensitive information from logs and screenshots before sharing.

Run the checks relevant to your change and describe what was and was not tested in the pull request. Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md).
