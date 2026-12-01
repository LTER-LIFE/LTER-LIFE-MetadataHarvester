# Contributing

Thanks for helping improve the LTER-LIFE Metadata Harvester. Bug reports, new data sources and
mapping corrections are all welcome.

## Reporting a problem

Open an issue with:

- the source (portal) and, if possible, the identifier of one record that is wrong;
- what the catalogue shows and what you expected;
- for crashes, the log output of the harvest job.

## Making a change

1. Create a branch from `main` and keep the change focused on one thing.
2. Set up and run the checks:

   ```bash
   python3 -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt -r requirements-dev.txt
   pytest
   ruff check .
   ```

3. Add or update tests with the change:
   - mapping changes: a converter test, ideally with a real record saved in `tests/fixtures/`
     (replace e-mail addresses and other personal data);
   - harvesting changes: a test against a fake HTTP layer, as in `tests/test_protocols.py`;
   - a bug you cannot fix yet: a `@pytest.mark.xfail(strict=True, reason=...)` test that describes it.
4. Add a line under `## [Unreleased]` in [CHANGELOG.md](CHANGELOG.md) for user-visible changes.
5. Open a pull request that explains why the change is needed and how you checked it.
   CI runs the linter and the tests on Python 3.11–3.13.

Before merging a change that touches harvesting, run the live checks against the real portals:

```bash
pytest -m network
```

## Adding a data source

See [Adding a new data source](README.md#adding-a-new-data-source) in the README.

## Secrets

Never commit credentials. Configuration lives in `.env` (git-ignored); document new settings in
`.env.example` with placeholder values.

## Licence

By contributing you agree that your contributions are licensed under the [MIT License](LICENSE).
