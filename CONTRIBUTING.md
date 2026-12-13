# Contributing to Auping Connect

Use the HTTP simulator in the tests. The test data represents fictional devices. Avoid real sharing codes, addresses or logs with private information.

## Integration tests

From the repository root, create a Python 3.14 virtual environment.

```sh
python3.14 -m venv .venv
. .venv/bin/activate
python -m pip install -r tests/requirements.txt
python -m pytest -q -p no:respx -o asyncio_mode=auto -o asyncio_default_fixture_loop_scope=function tests
python scripts/package.py
```

## Dashboard tests

Use Node.js 24 and Playwright. The tests use simulated Home Assistant states.

```sh
npm install --no-save --no-package-lock playwright@1.62.1
npx playwright install chromium
node tests/card.cjs
```

## Changes to movement

Check both mixed and matching bases, independent timing, unknown estimates, explicit Stop, expiry, command reversal, connection loss and native alarm handover. Never retry a movement automatically after an uncertain response. Include tests for any changed behaviour. Keep the standalone Connect module distinct from the newer integrated controller.

Keep the English translation and action descriptions complete. Write documentation for both the dashboard and native entities. The maintainer reviews changes before release.
