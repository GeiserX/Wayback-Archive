---
title: "Set up local development, tests, docs, and releases"
description: "Set up a dev environment and run ruff, mypy, offline pytest with 85% coverage, strict Zensical docs builds, Docker image builds, and package releases."
---

# Development

## Set up

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r config/requirements-dev.txt
pip install -e .
```

On Windows, the second line is `.venv\Scripts\activate`.

## Lint and test

CI runs these on every pull request, and each one must pass:

```bash
ruff check wayback_archive tests
ruff format --check wayback_archive tests
mypy wayback_archive
pytest tests/ -q --cov=wayback_archive --cov-fail-under=85
```

`ruff format wayback_archive tests` rewrites files in place. The ruff and mypy settings live in `pyproject.toml`.

The tests never reach the network. An autouse guard in `tests/conftest.py` refuses every connection that is not to localhost, so a test that needs a response mocks it or serves it from a local server.

CI runs the suite on Python 3.10 to 3.14 on Linux, and on Python 3.13 on Windows and macOS. The Python versions in the CI matrix and the classifiers in `pyproject.toml` must match; `tests/test_packaging.py` fails when they do not.

## Docs

The site is built with [Zensical](https://zensical.org/) from `docs/` and `zensical.toml`. Zensical needs Python 3.11 or newer, one version above the 3.10 the tool itself supports; CI builds the site on 3.13.

```bash
pip install -r docs/requirements-docs.txt
python -m zensical build --clean --strict
python -I .github/scripts/site-check.py site
```

The `Docs` workflow runs the same two steps on every pull request and deploys `main` to GitHub Pages. The strict build fails on a broken link or anchor inside the site (links to other sites are not fetched); `site-check.py` fails on what the build lets through: a page left out of the nav, a nav entry for a missing file, a missing image, a link rooted at `/`. `python -m zensical serve` previews the site while you edit.

## Docker image

```bash
docker build -t wayback-archive .
mkdir -p output
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD/output:/output" \
  wayback-archive example.com --max-files 50
```

CI builds the image on every pull request and checks that it runs the CLI.

## Releases

Follow "Cutting a release" in `CONTRIBUTING.md`: set the version, update the files that name it, merge, tag `vX.Y.Z` and publish a GitHub release for the tag. The release workflow then:

1. checks that the tag matches `__version__`, runs the tests, builds the wheel and sdist, installs each in a clean environment, and builds the Docker image without publishing it;
2. publishes them to PyPI and attaches them to the GitHub release;
3. pushes `drumsergio/wayback-archive:X.Y.Z` and `:X.Y` to Docker Hub, for amd64 and arm64.

Running the workflow by hand on a tag (`gh workflow run release.yml --ref vX.Y.Z`) does step 1 only.

## Contributing

Pull requests are welcome; see `CONTRIBUTING.md` in the repository.
