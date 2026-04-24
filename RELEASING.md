# Releasing

## Versioning

1. Update version in `pyproject.toml`.
2. Run tests locally.
3. Commit the version bump.

## Tag Release

1. Create annotated tag `vX.Y.Z`.
2. Push `main` and the tag.
3. Wait for `.github/workflows/release.yml` to complete.

## Verify Publish

1. Confirm package/version on PyPI.
2. Run a smoke check:

```bash
uvx helmrelease-verifier --help
uvx helmrelease-verifier verify --help
```

## Rollback / Fix-forward

1. Do not overwrite a published version.
2. Ship a patch version (`vX.Y.(Z+1)`) with fixes.
