# Contributing

ProgramGen constructs and certifies repository reconstruction tasks. Start with
[the architecture and extension points](docs/en.md#use-tasks-and-extend-task-modes), then choose
the path that matches your change. Commands below run from the ProgramGen checkout.

| Change | Main files | Acceptance |
| --- | --- | --- |
| Documentation | Both READMEs, `docs/`, `tools/docs/` | Bilingual facts, links, downloads and browser behavior |
| Language support | `src/execution/`, the relevant `src/modes/` adapter | Adapter regressions, building and running tests in a real container and a fully certified task |
| Generation or verification | `src/agent/`, `src/pipeline.py`, `src/production.py`, `src/verification/` | Relevant regressions, preserved failure evidence and new task generation and certification from an installed package |
| Distribution | `pyproject.toml`, `tools/build_starter.py`, dependency constraints | Archive contents, clean installation and the relevant runtime checks |

## Documentation changes

Edit English and Chinese together. Website prose comes from the READMEs and two
complete guides; layout and interaction live in `tools/docs/`. Keep stable section
identifiers when moving headings. See [website maintenance](tools/docs/README.md).

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -c tools/tested-constraints.txt -e '.[dev,docs-test]'
python -m playwright install chromium
python tools/docs/check.py
PROGRAMGEN_DOCS_BROWSER=1 python -m pytest -q tests/test_docs.py tests/test_docs_browser.py
```

These checks run locally without Docker or model credentials. Preview changes
should retain the approved original files and their hashes. The compact task goals
in `docs/previews.json` feed both the README and website cards. Model-setup snippets
are derived from the public presets; quality summaries follow policy constants.
After editing the source facts or translated templates, regenerate their blocks:

```bash
python tools/docs/check.py --write
```

Run the checks again, then build into a new directory outside the checkout and
inspect both languages at desktop and phone widths. Build and deployment commands
are in [tools/docs/README.md](tools/docs/README.md#build-and-preview).

## Language support

Use the same virtual environment, adding the generation executor:

```bash
python -m pip install -c tools/tested-constraints.txt -e '.[sdk,dev,docs-test]'
python -m pytest -q tests/test_multilang_environment.py
```

Also run the relevant adapter and runtime tests. A supported language needs working
runtime selection, dependency installation, test collection and measurement,
source isolation, task packaging and final verification. On a supported Linux
Docker host, exercise a real repository and retain a full certification result.
Update both guides' language tables to describe the measured support and its limits.

## Generation and verification changes

Preserve scoring rules, minimum quality requirements and source provenance. Add regressions
for the affected stage and run the relevant tests; before release, run the full suite:

```bash
python -m pytest -q
```

Linux execution checks need bubblewrap with user namespaces. Real generation and
grader runs also need Docker, compatible model access and the required toolchain image:

```bash
docker build -t programgen-toolchain:local -f tools/images/Dockerfile .
programgen verify /path/to/task --level full --evidence /path/to/new-evidence
```

Retain the original failing task and report a separately verified result. Distinguish
candidate rejection, infrastructure failure and cancellation. Use harmless test markers
to detect leaks in isolation checks. Changes affecting model execution, generation or publication
require fresh generation and full certification from an installed package for each
affected mode; mocks or checks of previously generated tasks cannot establish that result.

### Harbor runtime compatibility

Public Harbor compatibility is checked against the versions declared in
`src/artifacts/harbor.py`. For a live regression, set `PROGRAMGEN_HARBOR_BIN` to
an isolated installation's `harbor` executable, `PROGRAMGEN_HARBOR_REVERSE_TASK`
and `PROGRAMGEN_HARBOR_FORWARD_TASK` to newly promoted task directories, and
`PROGRAMGEN_HARBOR_MODEL` to the inference model. Use Harbor's normal credential
environment variables; `PROGRAMGEN_HARBOR_API_BASE` optionally selects a gateway.
Run `pytest -q tests/test_harbor_runtime.py -k real_harbor_inference` once per
supported version. These opt-in tests make model calls, relocate the tasks and
require real tool use, trajectories and valid scores. A model need not solve every
test; task-quality certification remains a separate requirement.

## Distribution changes

Build from reviewed, committed source. The default sdist-then-wheel build below
builds the wheel from the source archive, avoiding stale `build/lib` contents:

```bash
python -m pip install build twine
python -m build
python -m twine check --strict dist/*
PROGRAMGEN_DISTRIBUTION_WHEEL="$(find dist -name '*.whl' -print -quit)" PROGRAMGEN_DISTRIBUTION_SDIST="$(find dist -name '*.tar.gz' -print -quit)" python -m pytest -q tests/test_distribution_payload.py
python tools/build_starter.py --output ../programgen-starter.zip
```

Run the release guard on the reviewed tree, all referenced history and both archives:

```bash
python tools/check_release.py --release \
  --wheel /path/to/release.whl \
  --sdist /path/to/release.tar.gz
```

It checks credential formats, actual credential values present in the environment,
internal address/path literals and archive contents. Findings contain locations,
not secret values. Review scanner matches in context: source commit IDs and file
checksums are valid data. Preserve private backups outside the repository.

Compare packaged runtime files with `src/`; archive checks reject ignored or untracked
files. Install each archive in a fresh environment and run outside the checkout.
Check both presets and packaged prompts. Keep `pyproject.toml` and `src/__init__.py`
versions synchronized. The matching starter ZIP contains configuration, fixed inputs,
image recipes and tested constraints, with per-file hashes.

Update dependency constraints after clean Python 3.11/3.12 installation and real task
acceptance. Local builds do not authorize an upload. Publishing requires a
separately authorized release. For an authorized PyPI publication, install Twine
in the release environment and use the guarded upload command below. It checks
history and both archives, then passes the verified copies to Twine.

```bash
python tools/check_release.py --upload --wheel /path/to/release.whl --sdist /path/to/release.tar.gz
```

## Report a problem or submit a change

Include the ProgramGen commit, mode, source repository and commit, command, failure
stage, redacted configuration and the smallest relevant logs. Keep API keys and
machine-specific credentials out of reports. Explain what changed, the checks run
and any remaining limits. For documentation, include desktop and phone screenshots
when the layout changes. Generated tasks and third-party code retain their own terms.
