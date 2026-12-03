# pallets/itsdangerous

## Project Overview

ItsDangerous is a small, dependency-free Python library from the Pallets project for passing data to untrusted environments and getting it back intact. It does not encrypt anything: the recipient can always read whatever you hand them, but any modification is detectable, because the value carries a cryptographic signature that only someone holding the secret key can produce. Typical uses are unsubscribe and account-activation links, data stored in cookies instead of a server-side session store, and any round trip of server-side state through a client.

The library is built in layers. At the base, ``Signer`` appends an HMAC signature to a byte string and unsigns it to verify authenticity. It supports several key-derivation schemes (``concat``, ``django-concat``, ``hmac``, ``none``), a pluggable digest method and signing algorithm, a salt that separates signing contexts so a token minted for one purpose is invalid for another, and key rotation through a list of secret keys, the newest used for signing and all tried when verifying. ``Serializer`` wraps a signer in a ``dumps``/``loads`` interface modeled on ``json``, converting Python objects to bytes with a configurable serializer (JSON by default) before signing them. ``TimestampSigner`` and ``TimedSerializer`` embed a signing timestamp and can reject tokens older than a given ``max_age``, raising ``SignatureExpired``. The URL-safe variants layer base64 encoding on top, plus zlib compression when it actually shortens the payload, so tokens are safe in URLs, headers, and cookies. Small support modules provide encoding helpers and an exception hierarchy rooted at ``BadData`` and ``BadSignature``.

Re-implement this repository from scratch so that the original test suite passes. The sections below document the language/environment, the project structure, the public API the tests exercise, and per-capability implementation guidance.

## Submission Constraints (read carefully — the evaluation depends on these)

This is a **closed-book** task. The graded test suite is **hidden** and will be
injected into the workspace at evaluation time. To be scored correctly you MUST
follow these rules:

1. **Do NOT create or modify any files under the test directories** (e.g.
   `tests/`, `test/`, `testing/`, or files named `test_*.py` / `conftest.py`).
   The grader injects its own test files at those paths; any file you place
   there will collide with the injected suite and cause the whole evaluation to
   score 0. Implement **only** the library/source code — never the tests.

2. **Your package MUST be importable by the name the tests use.** The hidden
   tests `import` your package by its documented top-level name (see the
   Project Directory Structure and API Usage Guide below). Provide a valid
   `pyproject.toml` / `setup.py` / `setup.cfg` and lay out your modules so that
   `pip install -e .` succeeds and the package imports cleanly. If your package
   is not installable/importable, every test errors out and the reward is 0.

3. **Match the documented module paths and public API exactly** (names,
   signatures, and any literal error/exception strings). Internal helpers not
   listed in the API guide may be implemented however you like.

## Install / Reconstruction Contract

Follow this contract before implementing the documented APIs:
- **Project root**: `/workspace/repo` at runtime; the submitted repository root is `.`.
- **Package/distribution name**: `itsdangerous`
- **Package roots**: `src`
- **Install strategy**: `editable-install`
- **Import/entry**: use the package and public entry points listed in the API Usage Guide; do not invent a different top-level package.
- **Provision commands**:
  ```bash
  python3 -I -c 'import base64; from pathlib import Path; Path('"'"'/tmp/programgen-pip-compat-v1.py'"'"').write_bytes(base64.b64decode('"'"'aW1wb3J0IG9zCmZyb20gcGF0aGxpYiBpbXBvcnQgUGF0aAppbXBvcnQgc3VicHJvY2VzcwppbXBvcnQgc3lzCmltcG9ydCB0ZW1wZmlsZQoKZGVmIGNvbnN0cmFpbmVkX2J1aWxkX2luc3RhbGwoY29tbWFuZCwgcnVuKToKICAgIGNvbnN0cmFpbnQgPSBvcy5lbnZpcm9uLmdldCgnUFJPR1JBTUdFTl9CVUlMRF9DT05TVFJBSU5UJykKICAgIGlmIG5vdCBjb25zdHJhaW50IG9yICctLW5vLWJ1aWxkLWlzb2xhdGlvbicgaW4gY29tbWFuZDoKICAgICAgICByZXR1cm4gTm9uZQogICAgaWYgc3lzLnZlcnNpb25faW5mb1s6Ml0gPCAoMywgOSk6CiAgICAgICAgcHJpbnQoJ1twcm9ncmFtZ2VuXSBpc29sYXRlZCBidWlsZCBjb25zdHJhaW50cyByZXF1aXJlIFB5dGhvbiA+PTMuOScsIGZsdXNoPVRydWUpCiAgICAgICAgcmV0dXJuIDEKICAgICMgQSBkZWRpY2F0ZWQgaW5zdGFsbGVyIGNvbnRyb2xzIFBFUCA1MTcgYnVpbGQgZGVwZW5kZW5jaWVzIG9ubHkuIEl0IGRvZXMKICAgICMgbm90IHVwZ3JhZGUgcGlwL3NldHVwdG9vbHMgaW4gdGhlIG1lYXN1cmVkIHByb2plY3QncyBydW50aW1lIGVudmlyb25tZW50LgogICAgd2l0aCB0ZW1wZmlsZS5UZW1wb3JhcnlEaXJlY3RvcnkocHJlZml4PSdwcm9ncmFtZ2VuLWJ1aWxkLWluc3RhbGxlci0nKSBhcyBkaXJlY3Rvcnk6CiAgICAgICAgcnVubmVyID0gc3RyKFBhdGgoZGlyZWN0b3J5KSAvICdiaW4nIC8gJ3B5dGhvbicpCiAgICAgICAgZm9yIHNldHVwIGluIChbc3lzLmV4ZWN1dGFibGUsICctbScsICd2ZW52JywgZGlyZWN0b3J5XSwKICAgICAgICAgICAgICAgICAgICAgIFtydW5uZXIsICctbScsICdwaXAnLCAnaW5zdGFsbCcsICctLW5vLWNhY2hlLWRpcicsICdwaXA9PTI1LjMnXSk6CiAgICAgICAgICAgIHJlc3VsdCA9IHJ1bihzZXR1cCkKICAgICAgICAgICAgaWYgcmVzdWx0LnJldHVybmNvZGU6CiAgICAgICAgICAgICAgICByZXR1cm4gcmVzdWx0LnJldHVybmNvZGUKICAgICAgICBpZiBjb21tYW5kWzo0XSAhPSBbc3lzLmV4ZWN1dGFibGUsICctbScsICdwaXAnLCAnaW5zdGFsbCddIGFuZCBjb21tYW5kWzo0XSAhPSBbJ3B5dGhvbjMnLCAnLW0nLCAncGlwJywgJ2luc3RhbGwnXToKICAgICAgICAgICAgcHJpbnQoJ1twcm9ncmFtZ2VuXSB1bnN1cHBvcnRlZCBjb25zdHJhaW5lZCBpbnN0YWxsZXIgY29tbWFuZCcsIGZsdXNoPVRydWUpCiAgICAgICAgICAgIHJldHVybiAxCiAgICAgICAgdGFyZ2V0ID0gW3J1bm5lciwgJy1tJywgJ3BpcCcsICctLXB5dGhvbicsIHN5cy5leGVjdXRhYmxlLCAnaW5zdGFsbCcsCiAgICAgICAgICAgICAgICAgICctLWJ1aWxkLWNvbnN0cmFpbnQnLCBjb25zdHJhaW50XSArIGNvbW1hbmRbNDpdCiAgICAgICAgcmV0dXJuIHJ1bih0YXJnZXQpLnJldHVybmNvZGUKCmRlZiBpbnN0YWxsKGNvbW1hbmQsIHJ1bj1zdWJwcm9jZXNzLnJ1bik6CiAgICBmb3IgdmFyaWFibGUgaW4gKCdQUk9HUkFNR0VOX1JVTlRJTUVfQ09OU1RSQUlOVCcsICdQUk9HUkFNR0VOX1JVTlRJTUVfUkVQQUlSX0NPTlNUUkFJTlQnKToKICAgICAgICBydW50aW1lX2NvbnN0cmFpbnQgPSBvcy5lbnZpcm9uLmdldCh2YXJpYWJsZSkKICAgICAgICBpZiBydW50aW1lX2NvbnN0cmFpbnQ6CiAgICAgICAgICAgIGNvbW1hbmQgPSBsaXN0KGNvbW1hbmQpICsgWyctYycsIHJ1bnRpbWVfY29uc3RyYWludF0KICAgIGNvbnN0cmFpbmVkID0gY29uc3RyYWluZWRfYnVpbGRfaW5zdGFsbChjb21tYW5kLCBydW4pCiAgICBpZiBjb25zdHJhaW5lZCBpcyBub3QgTm9uZToKICAgICAgICByZXR1cm4gY29uc3RyYWluZWQKICAgIHJlc3VsdCA9IHJ1bihjb21tYW5kLCBzdGRvdXQ9c3VicHJvY2Vzcy5QSVBFLCBzdGRlcnI9c3VicHJvY2Vzcy5TVERPVVQsIHRleHQ9VHJ1ZSkKICAgIG91dHB1dCA9IHJlc3VsdC5zdGRvdXQgb3IgJycKICAgIHN5cy5zdGRvdXQud3JpdGUob3V0cHV0KQogICAgc3lzLnN0ZG91dC5mbHVzaCgpCiAgICBpZiByZXN1bHQucmV0dXJuY29kZSA9PSAwOgogICAgICAgIHJldHVybiAwCiAgICBsZWdhY3kgPSAnaW52YWxpZCBtZXRhZGF0YScgaW4gb3V0cHV0Lmxvd2VyKCkgYW5kICdwbGVhc2UgdXNlIHBpcDwyNC4xJyBpbiBvdXRwdXQubG93ZXIoKQogICAgaWYgbm90IGxlZ2FjeSBvciBub3QgKDMsIDgpIDw9IHN5cy52ZXJzaW9uX2luZm9bOjJdIDw9ICgzLCAxMik6CiAgICAgICAgcmV0dXJuIHJlc3VsdC5yZXR1cm5jb2RlCiAgICBwcmludCgnW3Byb2dyYW1nZW5dIGxlZ2FjeSBkaXN0cmlidXRpb24gbWV0YWRhdGE6IHJldHJ5aW5nIHRoZSB1bmNoYW5nZWQgcmVxdWlyZW1lbnRzIHdpdGggcGlwPDI0LjEnLCBmbHVzaD1UcnVlKQogICAgY2hhbmdlZCA9IHJ1bihbc3lzLmV4ZWN1dGFibGUsICctbScsICdwaXAnLCAnaW5zdGFsbCcsICdwaXA8MjQuMSddKQogICAgaWYgY2hhbmdlZC5yZXR1cm5jb2RlOgogICAgICAgIHJldHVybiBjaGFuZ2VkLnJldHVybmNvZGUKICAgIHJldHVybiBydW4oY29tbWFuZCkucmV0dXJuY29kZQoKaWYgX19uYW1lX18gPT0gJ19fbWFpbl9fJzoKICAgIHJhaXNlIFN5c3RlbUV4aXQoaW5zdGFsbChzeXMuYXJndlsxOl0pKQo='"'"'))'
programgen_pip_install() { python3 -I /tmp/programgen-pip-compat-v1.py "$@"; }
export -f programgen_pip_install
  programgen_pip_install python3 -m pip install -U pip 'setuptools<82' wheel
  programgen_pip_install python3 -m pip install 'flit_core<4'
  (
programgen_install_report="$(mktemp)"
trap 'rm -f "$programgen_install_report"' EXIT
SETUPTOOLS_SCM_PRETEND_VERSION=0.0.0 PDM_BUILD_SCM_VERSION=0.0.0 POETRY_DYNAMIC_VERSIONING_BYPASS=0.0.0 UV_DYNAMIC_VERSIONING_BYPASS=0.0.0 programgen_pip_install python3 -m pip install -e . --no-build-isolation --no-deps --report "$programgen_install_report"
python3 -c 'exec("import json,subprocess,sys\nfrom pip._vendor.packaging.requirements import Requirement\nfrom pip._vendor.packaging.utils import canonicalize_name\nreport=json.load(open(sys.argv[1], encoding='"'"'utf-8'"'"'))\n\nrequested={canonicalize_name(name) for name in ()}\nrequirements=[]\nfor item in report.get('"'"'install'"'"', []):\n    metadata=item.get('"'"'metadata'"'"', {})\n    name=canonicalize_name(metadata.get('"'"'name'"'"', '"'"''"'"'))\n    provided={canonicalize_name(value) for value in metadata.get('"'"'provides_extra'"'"', [])}\n    selected={'"'"''"'"'} | (provided & requested)\n    parsed=[Requirement(value) for value in metadata.get('"'"'requires_dist'"'"', [])]\n    while True:\n        added=set()\n        for requirement in parsed:\n            if requirement.marker is not None and not any(requirement.marker.evaluate({'"'"'extra'"'"': extra}) for extra in selected):\n                continue\n            if canonicalize_name(requirement.name)==name:\n                if requirement.url or (requirement.specifier and not requirement.specifier.contains(metadata.get('"'"'version'"'"', '"'"''"'"'), prereleases=True)):\n                    raise ValueError('"'"'local extra requires a different target distribution'"'"')\n                extras={canonicalize_name(value) for value in requirement.extras}\n                if not extras <= provided:\n                    raise ValueError('"'"'local extra refers to an undeclared extra'"'"')\n                added.update(extras - selected)\n        if not added:\n            break\n        selected.update(added)\n    for requirement in parsed:\n        if canonicalize_name(requirement.name)==name:\n            continue\n        if requirement.marker is None or any(requirement.marker.evaluate({'"'"'extra'"'"': extra}) for extra in selected):\n            requirement.marker=None\n            requirements.append(str(requirement))\nrequirements=list(dict.fromkeys(requirements))\nsubprocess.run([sys.executable, '"'"'-I'"'"', '"'"'/tmp/programgen-pip-compat-v1.py'"'"', sys.executable, '"'"'-m'"'"', '"'"'pip'"'"', '"'"'install'"'"', *requirements], check=True) if requirements else None\n")' "$programgen_install_report"
)
  ```
- **Runtime setup**:
  ```bash
  {
    [ -e "$PWD"/README.md ] || { mkdir -p "$(dirname "$PWD"/README.md)"; : > "$PWD"/README.md; };
    SETUPTOOLS_SCM_PRETEND_VERSION=0.0.0 PDM_BUILD_SCM_VERSION=0.0.0 POETRY_DYNAMIC_VERSIONING_BYPASS=0.0.0 UV_DYNAMIC_VERSIONING_BYPASS=0.0.0 SETUPTOOLS_SCM_WRITE_TO_SOURCE=1 python3 -m pip install -e "$PWD" --no-build-isolation --no-deps;
  }
  ```
- **Project root for installation**: `.`
- **Build-version environment**: `SETUPTOOLS_SCM_PRETEND_VERSION=0.0.0`, `PDM_BUILD_SCM_VERSION=0.0.0`, `POETRY_DYNAMIC_VERSIONING_BYPASS=0.0.0`, `UV_DYNAMIC_VERSIONING_BYPASS=0.0.0`
- **Test directory**: `tests/test_itsdangerous`
- **Test command**: `bash -lc 'set -uo pipefail
run=(python3 -m pytest -vv --continue-on-collection-errors -o addopts= tests/test_itsdangerous/test_encoding.py tests/test_itsdangerous/test_serializer.py tests/test_itsdangerous/test_signer.py tests/test_itsdangerous/test_timed.py tests/test_itsdangerous/test_url_safe.py)
if [ -n "${COVERAGE_FILE:-}" ]; then run=(python3 -m coverage run --source=. -m pytest -vv --continue-on-collection-errors -o addopts= tests/test_itsdangerous/test_encoding.py tests/test_itsdangerous/test_serializer.py tests/test_itsdangerous/test_signer.py tests/test_itsdangerous/test_timed.py tests/test_itsdangerous/test_url_safe.py); fi
collect=(python3 -m pytest -q -o addopts= tests/test_itsdangerous/test_encoding.py tests/test_itsdangerous/test_serializer.py tests/test_itsdangerous/test_signer.py tests/test_itsdangerous/test_timed.py tests/test_itsdangerous/test_url_safe.py)
collected_output=$("${collect[@]}" --collect-only)
collect_rc=$?
if [ "$collect_rc" -ne 0 ] && [ "$collect_rc" -ne 5 ]; then
  printf "%s\n" "$collected_output" >&2
  printf "[programgen] test collection failed with exit code %s\n" "$collect_rc" >&2
  exit "$collect_rc"
fi
mapfile -t collected < <(printf "%s\n" "$collected_output" | sed -n '"'"'/::/p'"'"' | sed '"'"'s/[[:space:]]*$//'"'"')
if [ "${#collected[@]}" -gt 500 ]; then
  while IFS= read -r id; do run+=("--deselect=$id"); done < <(printf "%s\n" "${collected[@]}" | awk -F'"'"'::'"'"' -v limit=500 '"'"'{f=$1; n[f]++; idx[f,n[f]]=NR; all[NR]=$0; if(!(f in seen)){seen[f]=1; order[++m]=f}} END{d=1; c=0; while(c<limit){a=0; for(i=1;i<=m;i++){f=order[i]; if(d<=n[f]){keep[idx[f,d]]=1; c++; a=1; if(c>=limit) break}} if(!a) break; d++} for(r=1;r<=NR;r++) if(!(r in keep)) print all[r]}'"'"')
fi
"${run[@]}"; exit $?'`
- **Test startup**: run the exact test command above from the project root after installation; hidden tests are injected separately.

## Environment & Project Structure

- **Language**: python
- **Build system**: python
- **Test command**: `bash -lc set -uo pipefail
run=(python3 -m pytest -vv --continue-on-collection-errors -o addopts= tests/test_itsdangerous/test_encoding.py tests/test_itsdangerous/test_serializer.py tests/test_itsdangerous/test_signer.py tests/test_itsdangerous/test_timed.py tests/test_itsdangerous/test_url_safe.py)
if [ -n "${COVERAGE_FILE:-}" ]; then run=(python3 -m coverage run --source=. -m pytest -vv --continue-on-collection-errors -o addopts= tests/test_itsdangerous/test_encoding.py tests/test_itsdangerous/test_serializer.py tests/test_itsdangerous/test_signer.py tests/test_itsdangerous/test_timed.py tests/test_itsdangerous/test_url_safe.py); fi
collect=(python3 -m pytest -q -o addopts= tests/test_itsdangerous/test_encoding.py tests/test_itsdangerous/test_serializer.py tests/test_itsdangerous/test_signer.py tests/test_itsdangerous/test_timed.py tests/test_itsdangerous/test_url_safe.py)
collected_output=$("${collect[@]}" --collect-only)
collect_rc=$?
if [ "$collect_rc" -ne 0 ] && [ "$collect_rc" -ne 5 ]; then
  printf "%s\n" "$collected_output" >&2
  printf "[programgen] test collection failed with exit code %s\n" "$collect_rc" >&2
  exit "$collect_rc"
fi
mapfile -t collected < <(printf "%s\n" "$collected_output" | sed -n '/::/p' | sed 's/[[:space:]]*$//')
if [ "${#collected[@]}" -gt 500 ]; then
  while IFS= read -r id; do run+=("--deselect=$id"); done < <(printf "%s\n" "${collected[@]}" | awk -F'::' -v limit=500 '{f=$1; n[f]++; idx[f,n[f]]=NR; all[NR]=$0; if(!(f in seen)){seen[f]=1; order[++m]=f}} END{d=1; c=0; while(c<limit){a=0; for(i=1;i<=m;i++){f=order[i]; if(d<=n[f]){keep[idx[f,d]]=1; c++; a=1; if(c>=limit) break}} if(!a) break; d++} for(r=1;r<=NR;r++) if(!(r in keep)) print all[r]}')
fi
"${run[@]}"; exit $?`

### Project Directory Structure

```
.devcontainer/devcontainer.json
.devcontainer/on-create-command.sh
.editorconfig
.github/ISSUE_TEMPLATE/bug-report.md
.github/ISSUE_TEMPLATE/config.yml
.github/ISSUE_TEMPLATE/feature-request.md
.github/pull_request_template.md
.github/workflows/lock.yaml
.github/workflows/pre-commit.yaml
.github/workflows/publish.yaml
.github/workflows/tests.yaml
.gitignore
.pre-commit-config.yaml
.programgen-tools/ex.py
.programgen-tools/gen_timed.py
.readthedocs.yaml
CHANGES.rst
LICENSE.txt
README.md
docs/Makefile
docs/_static/itsdangerous-icon.svg
docs/_static/itsdangerous-logo.svg
docs/_static/itsdangerous-name.svg
docs/changes.rst
docs/concepts.rst
docs/conf.py
docs/encoding.rst
docs/exceptions.rst
docs/index.rst
docs/license.rst
docs/make.bat
docs/serializer.rst
docs/signer.rst
docs/timed.rst
docs/url_safe.rst
pyproject.toml
src/itsdangerous/__init__.py
src/itsdangerous/_json.py
src/itsdangerous/encoding.py
src/itsdangerous/exc.py
src/itsdangerous/py.typed
src/itsdangerous/serializer.py
src/itsdangerous/signer.py
src/itsdangerous/timed.py
src/itsdangerous/url_safe.py
uv.lock
```

## API Usage Guide

Each capability below lists the components the tests exercise with their exact signatures and behavior. Re-create these so the tests pass; internal helpers not listed here may be implemented freely.

### Capability: Byte coercion and URL-safe base64 encoding

## Where this layer sits

The signer works only in bytes: it concatenates `secret_key`-derived key material with the payload, hashes it, and appends the digest, using `b'.'` as the separator. Tokens, however, travel through URLs, `Set-Cookie` headers, and query strings, where `+`, `/`, and `=` are hostile. This module is the adapter between those two worlds: it coerces text to bytes at every boundary and offers a padding-free base64url codec so an encoded component never contains a character that needs percent-escaping. Two 64-bit integer helpers exist for the same reason at a lower level -- they let a timestamp become a minimal-length, leading-zero-stripped big-endian value of at most eight bytes, which can then be base64url-encoded like any other byte run.

Nothing here is stateful; the state lives in the layers above (`Serializer.is_text_serializer`, the dotted compression flag). Treat these functions as pure and total on their documented domains, with the exact exception types noted below, because tests assert on identity of bytes values and on `BadData` specifically.

## Coercion (`want_bytes`)

Only `str` is converted; anything already `bytes` is returned unchanged, and the same object, not a copy. Non-`str`, non-`bytes` inputs (for example `bytearray`, `memoryview`, or `None`) fall through untouched -- there is no `TypeError` guard -- so callers that need strictness must supply it themselves. `encoding` and `errors` are forwarded straight to `str.encode`, so the default is UTF-8 with `strict`; a lone surrogate therefore raises `UnicodeEncodeError` rather than being replaced.

Coercion is applied at the outer edges: the payload before signing (`Serializer.dumps`), the incoming token before unsigning (`Serializer.loads`), a `str` salt in `Serializer.__init__`, and both the value and the separator in `TimedSigner.sign`. Consequence: every public entry point accepts `str` or `bytes` interchangeably, and round trips are byte-identical either way.

## base64url codec

`base64_encode` coerces with UTF-8, encodes with the URL-safe alphabet (`A-Z a-z 0-9 - _`), then strips every trailing `=` via `rstrip(b'=')`. Padding is never emitted, so output length is `ceil(len/3)*4` minus one or two characters; empty input yields `b''`. Trailing padding is the only thing removed -- no newlines are inserted (a plain `base64.encodebytes` would insert them every 76 characters), and the output is always `bytes` even for `str` input. Round-tripping is lossless because decoding restores padding.

`base64_decode` coerces with `encoding='ascii'`, `errors='ignore'`, a deliberate tolerance: real token components are pure ASCII, so a stray non-ASCII character in a `str` is silently dropped rather than raising `UnicodeEncodeError`. It then appends `b'=' * (-len(s) % 4)`, measured on the already-shortened string, to bring the length to a multiple of four, so padded, unpadded, and partially padded (`YQ=`) inputs all decode; then it calls `base64.urlsafe_b64decode` and converts `TypeError`/`ValueError` -- `binascii.Error` is a `ValueError` subclass -- into `BadData`. Nothing else is wrapped. Because padding is recomputed after the drop and the decoder skips characters outside the alphabet instead of validating them, a dropped character usually produces silently different bytes rather than an exception, and those bytes are rejected later by the signer as `BadSignature`. `BadData` appears only when the post-drop data-character count is congruent to 1 mod 4, so the input cannot be completed into a legal quantum.

The padding rule explains the classic failure: a length congruent to 1 mod 4 (for example `12345`) receives three `=` and remains one character past a legal boundary, so the decoder raises and the caller sees `BadData`. Decoding is lenient about the alphabet: `+` and `/` from standard base64 are accepted alongside `-` and `_`, and characters outside the alphabet are skipped by the underlying decoder, so `base64_decode` is not a validity oracle for canonical encoding -- the signature check is what rejects tampered tokens. Empty input decodes to `b''`.

## Integer packing

`int_to_bytes` packs big-endian unsigned 64-bit (`>Q`) and then strips leading zero bytes, so the representation is minimal and non-canonical inputs collapse: `0` maps to `b''`, `192` to `b'\xc0'`, `256` to `b'\x01\x00'`, and `2**64 - 1` to eight `\xff` bytes. Values outside `[0, 2**64)` raise `struct.error` (not `BadData`); negative numbers and `2**64` share the same message about the `Q` format.

`bytes_to_int` left-pads with `\x00` to exactly eight bytes and unpacks, so any input of length zero through eight is accepted, including non-minimal forms such as `b'\x00\x01'` (which reads back as `1`); more than eight bytes raises `struct.error`. The asymmetry is intentional and safe: producers emit minimal encodings, consumers accept anything that fits. `TimedSigner` relies on it -- it writes `base64_encode(int_to_bytes(timestamp))`, roughly seven characters and never padded, and reads back with `bytes_to_int(base64_decode(...))`, tolerating padded or padded-free input. Its decode path catches broad exceptions around that pair, since a malformed timestamp must degrade into a signature or time error rather than `struct.error`.

## Text vs binary serializers

`is_text_serializer` decides by actually calling `serializer.dumps({})` and testing `isinstance(result, str)`; it returns a bool. Because it invokes the serializer, any custom serializer must accept an empty `dict` in `dumps` even if it would never receive one in production. `Serializer.__init__` caches the answer in `self.is_text_serializer`; `load_payload` re-probes only when a different `serializer` is passed for that call. That flag drives two symmetric conversions: `dump_payload` runs the serializer and wraps the result in `want_bytes` (UTF-8), guaranteeing bytes to sign; `dumps` decodes the final signed token back to `str` when the inner serializer is textual, so a JSON-backed serializer returns `str` and a msgpack-like one returns `bytes`.

## Ordering in the URL-safe layer

The URL-safe mixin replaces the payload transform; signing is unchanged. On dump the order is: serialize, then zlib-compress, then compare, then base64url-encode, then prefix, then sign. Compression is used only when `len(compressed) < len(json) - 1`. The comparison is strict, and the `- 1` reserves room for the flag character, so a compressed form that merely ties with the raw form is discarded -- the encoded output can never grow because of the attempt. Compressed payloads get a leading `b'.'`; because `.` is outside the base64url alphabet, that first character is an unambiguous flag, and the signer's own `b'.'` separators live outside the encoded region.

On load the same steps run backwards and are driven solely by that flag: a leading `.` is stripped and marks the body as compressed, then base64url decoding happens, then decompression, then the ordinary serializer/UTF-8 path. Each failure raises `BadPayload` with its own message and carries the original exception as `original_error`: base64 failure is reported before decompression is attempted, and a decompression failure is reported separately. Since `BadPayload` is not a `BadSignature`, `Serializer.loads` does not swallow it -- a structurally corrupt payload surfaces immediately instead of being retried against fallback signers.

The mixin's `default_serializer` is the compact JSON wrapper, which sets `separators=(',', ':')` and `ensure_ascii=False`. So the same object signed with the same key produces different payload bytes for `Serializer` (`{"id": 42}`, with a space after the colon) versus `URLSafeSerializer` (`{"id":42}`), and non-ASCII text such as `ma\u00f1ana` is stored as UTF-8 rather than `\u` escapes. Both variants therefore yield different tokens; tests never compare across the two, only round trips and the presence or absence of the leading dot.

#### Exact API Reference

#### `itsdangerous.encoding.want_bytes`

- **Import Path**: `from itsdangerous.encoding import want_bytes`
- **Required Test Import Paths**:
  - itsdangerous.encoding.want_bytes
- **Exact Test Import Statements**:
  - from itsdangerous.encoding import want_bytes
- **Kind**: function
- **Signature**:

```python
def want_bytes(s: str | bytes, encoding: str='utf-8', errors: str='strict') -> bytes
```

#### `itsdangerous.encoding.base64_encode`

- **Import Path**: `from itsdangerous.encoding import base64_encode`
- **Required Test Import Paths**:
  - itsdangerous.encoding.base64_encode
- **Exact Test Import Statements**:
  - from itsdangerous.encoding import base64_encode
- **Kind**: function
- **Signature**:

```python
def base64_encode(string: str | bytes) -> bytes
```
- **Behavior**: Base64 encode a string of bytes or text. The resulting bytes are

#### `itsdangerous.encoding.base64_decode`

- **Import Path**: `from itsdangerous.encoding import base64_decode`
- **Required Test Import Paths**:
  - itsdangerous.encoding.base64_decode
- **Exact Test Import Statements**:
  - from itsdangerous.encoding import base64_decode
- **Kind**: function
- **Signature**:

```python
def base64_decode(string: str | bytes) -> bytes
```
- **Raises** (implementation must reproduce these exact messages):
  - `Invalid base64-encoded data`
- **Behavior**: Base64 decode a URL-safe string of bytes or text. The result is

#### `itsdangerous.encoding.int_to_bytes`

- **Import Path**: `from itsdangerous.encoding import int_to_bytes`
- **Required Test Import Paths**:
  - itsdangerous.encoding.int_to_bytes
- **Exact Test Import Statements**:
  - from itsdangerous.encoding import int_to_bytes
- **Kind**: function
- **Signature**:

```python
def int_to_bytes(num: int) -> bytes
```

#### `itsdangerous.encoding.bytes_to_int`

- **Import Path**: `from itsdangerous.encoding import bytes_to_int`
- **Required Test Import Paths**:
  - itsdangerous.encoding.bytes_to_int
- **Exact Test Import Statements**:
  - from itsdangerous.encoding import bytes_to_int
- **Kind**: function
- **Signature**:

```python
def bytes_to_int(bytestr: bytes) -> int
```

#### `itsdangerous.serializer.is_text_serializer`

- **Import Path**: `from itsdangerous.serializer import is_text_serializer`
- **Signature**:

```python
def is_text_serializer(serializer: _PDataSerializer[t.Any]) -> te.TypeGuard[_PDataSerializer[str]]
```
- **Behavior**: Checks whether a serializer generates text or binary.

#### `itsdangerous.url_safe.URLSafeSerializerMixin`

- **Import Path**: `from itsdangerous.url_safe import URLSafeSerializerMixin`
- **Signature**:

```python
class URLSafeSerializerMixin(Serializer[str]):
    default_serializer: _PDataSerializer[str]
    def load_payload(self, payload: bytes, *args: t.Any, serializer: t.Any | None=None, **kwargs: t.Any) -> t.Any
    def dump_payload(self, obj: t.Any) -> bytes
```
- **Raises** (implementation must reproduce these exact messages):
  - `Could not base64 decode the payload because of an exception`
  - `Could not zlib decompress the payload before decoding the payload`
- **Behavior**: Mixed in with a regular serializer it will attempt to zlib

#### `itsdangerous.url_safe.URLSafeSerializer`

- **Import Path**: `from itsdangerous.url_safe import URLSafeSerializer`
- **Required Test Import Paths**:
  - itsdangerous.url_safe.URLSafeSerializer
- **Exact Test Import Statements**:
  - from itsdangerous.url_safe import URLSafeSerializer
- **Kind**: class
- **Signature**:

```python
class URLSafeSerializer(URLSafeSerializerMixin, Serializer[str]):
    default_serializer: _PDataSerializer[str]
    def load_payload(self, payload: bytes, *args: t.Any, serializer: t.Any | None=None, **kwargs: t.Any) -> t.Any
    def dump_payload(self, obj: t.Any) -> bytes
```
- **Behavior**: Works like :class:`.Serializer` but dumps and loads into a URL

#### `itsdangerous.url_safe.URLSafeTimedSerializer`

- **Import Path**: `from itsdangerous.url_safe import URLSafeTimedSerializer`
- **Required Test Import Paths**:
  - itsdangerous.url_safe.URLSafeTimedSerializer
- **Exact Test Import Statements**:
  - from itsdangerous.url_safe import URLSafeTimedSerializer
- **Kind**: class
- **Signature**:

```python
class URLSafeTimedSerializer(URLSafeSerializerMixin, TimedSerializer[str]):
    default_serializer: _PDataSerializer[str]
    def load_payload(self, payload: bytes, *args: t.Any, serializer: t.Any | None=None, **kwargs: t.Any) -> t.Any
    def dump_payload(self, obj: t.Any) -> bytes
```
- **Behavior**: Works like :class:`.TimedSerializer` but dumps and loads into a

### Capability: Signing and verifying raw values

## Purpose

`Signer` is the authenticity primitive underneath every other public API in the library. It takes an arbitrary byte string, appends the separator plus a URL-safe base64 HMAC of that value, and returns bytes. Nothing is encrypted: the value stays readable in the output. The signer's only job is to make modification detectable by anyone who does not hold the secret key, and to let the holder recover the original bytes.

## Construction-time state

All configuration is resolved once in `__init__`; later methods read attributes only, so changing constructor arguments afterwards has no effect.

- `secret_keys` is always a list of bytes, oldest to newest. A single `str`/`bytes` key becomes a one-element list; any other iterable is coerced element-wise, preserving order.
- `secret_key` is a read-only property returning `secret_keys[-1]`, the newest key and the only one used for signing.
- `sep` is coerced to bytes. A separator occurring anywhere in the URL-safe base64 alphabet (`A-Za-z0-9-_=`) is rejected at construction with `ValueError`, since the signature could then be split incorrectly. The default `.` is safe.
- `salt` is coerced to bytes; `None` is replaced silently by the default salt `b"itsdangerous.Signer"` rather than disabling salting.
- `key_derivation` falls back to `default_key_derivation` (`"django-concat"`) when `None`, resolved and stored at construction time.
- `digest_method` falls back to `default_digest_method`, `_lazy_sha1` stored as a `staticmethod`. The wrapper defers the `hashlib.sha1` lookup until call time so FIPS builds without SHA-1 can still import the module and configure another digest.
- `algorithm` defaults to a fresh `HMACAlgorithm(self.digest_method)`. An explicit algorithm object is used as-is; `digest_method` is still stored and still used for key derivation.

## Operations and their ordering

1. `sign(value)` coerces with `want_bytes` (str becomes strict UTF-8), computes the signature, and returns `value + sep + signature` as bytes -- always bytes, even for str input.
2. `get_signature(value)` derives the key with no argument (newest key only), asks the algorithm for raw signature bytes, and URL-safe base64-encodes them with padding stripped. Timed variants and serializers attach signatures themselves in this exact format.
3. `verify_signature(value, sig)` first base64-decodes `sig`; any failure there -- the try/except catches `Exception` broadly -- returns `False` instead of raising. It then derives a key for every entry of `secret_keys` in reverse order (newest first) and returns `True` on the first match. That is the whole key-rotation mechanism: tokens minted with an older key keep verifying while it stays in the list.
4. `unsign(signed_value)` splits on the **last** occurrence of `sep` via `rsplit(sep, 1)`, so separators embedded in the payload are harmless. Missing separator raises `BadSignature` without a payload. A mismatch raises `BadSignature` with `payload` set to the bytes before the separator -- untrusted, diagnostic only, never to be treated as authentic.
5. `validate(signed_value)` wraps `unsign` in `try/except BadSignature`, returning a bool and never raising on malformed input.

## Key derivation

`derive_key` is the seam for customizing how salt and secret key combine. It accepts an optional explicit secret key (coerced to bytes) and otherwise uses the newest key. Every scheme applies `digest_method`:

- `concat`: `digest_method(salt + secret_key).digest()`
- `django-concat` (default): `digest_method(salt + b"signer" + secret_key).digest()` -- the literal `b"signer"` is part of the wire format and must match exactly
- `hmac`: `hmac.new(secret_key, digestmod=digest_method)` updated with `salt`, then `.digest()`
- `none`: the raw secret key bytes, undigested

Any other value raises `TypeError` at `derive_key` call time, not at construction: a signer with an invalid scheme constructs cleanly and fails only on the first signing or verification call.

## TimestampSigner semantics

`TimestampSigner` reuses the signing pipeline but stamps time into the token, yielding three separator-delimited segments: value, timestamp, signature.

- Clock seam: `get_timestamp()` returns `int(time.time())` and is the only place the clock is read, so tests override it for deterministic expiry. `timestamp_to_datetime(ts)` returns `datetime.fromtimestamp(ts, tz=timezone.utc)` -- always aware UTC, never naive.
- `sign` stamps first, then signs the stamped value, encoding the timestamp through `int_to_bytes`/`base64_encode`, so it is unpadded URL-safe base64 like the signature.
- Unsigning tolerates a bad signature on the way in. `unsign` calls `super().unsign(...)`; on `BadSignature` it saves the error and continues with `e.payload or b""`, so a token whose layout is intact but whose HMAC is wrong still has its timestamp segment parsed. That saved error decides what is raised later.
- No timestamp segment at all: if signing had failed, the original `BadSignature` is re-raised unchanged; otherwise non-timestamp data reached a timestamp signer and `BadTimeSignature("timestamp missing", payload=result)` is raised.
- Signature failure with a timestamp present: the timestamp is decoded and, when it yields a valid datetime, used as `date_signed`; then `BadTimeSignature(str(sig_error), payload=value, date_signed=ts_dt)` is raised. The message is the base error's text, but the type is upgraded and `payload` is the value with the timestamp stripped, not the raw pre-separator bytes. If the integer cannot be converted to a datetime, `BadTimeSignature("Malformed timestamp", payload=value)` is raised instead.
- `max_age` applies only after the signature verifies. `age = get_timestamp() - ts_int`; `age > max_age` raises `SignatureExpired` for a stale token and `age < 0` raises it for a future-dated one -- clock skew and forgery are rejected exactly like expiry. Both carry `payload=value` and an aware-UTC `date_signed`.
- `return_timestamp=True` returns `(value, timestamp_to_datetime(ts))`; the default returns bare bytes.
- `SignatureExpired` subclasses `BadTimeSignature`, which subclasses `BadSignature`, so `validate(signed_value, max_age=...)` forwards `max_age` and answers `False` for expired tokens rather than raising.

## Test-sensitive behavior

- Tokens are split at the last `sep`, so a payload containing `.` is split correctly and the original value is recovered intact.
- A truncated token, or any single-character change inside the signature portion: `verify_signature`/`validate` return `False` and `unsign` raises `BadSignature` with `payload` equal to the pre-separator bytes -- populated, not `None`.
- Replacing the separator with a character outside the base64 alphabet leaves no `sep`, so `unsign` raises `BadSignature` without a payload.
- Two `Signer` instances with the same secret key but different salts produce mutually invalid tokens -- the designed context separation.
- With a `NoneAlgorithm`, `get_signature` returns `b""`, the token ends in a bare separator, and `verify_signature` compares two empty byte strings with `hmac.compare_digest`, which succeeds; round-tripping still works.
- With a list of keys, the last signs; `verify_signature` tries each in reverse and stops at the first success, so a token signed by any key still in the list verifies.
- `TimestampSigner` inherits the pipeline unchanged; its recovered value excludes the timestamp as well as the signature, so `unsign` of a stamped token yields only the original payload.

#### Exact API Reference

#### `itsdangerous.exc.BadSignature`

- **Import Path**: `from itsdangerous.exc import BadSignature`
- **Required Test Import Paths**:
  - itsdangerous.exc.BadSignature
- **Exact Test Import Statements**:
  - from itsdangerous.exc import BadSignature
- **Kind**: class
- **Signature**:

```python
class BadSignature(BadData):
    def __init__(self, message: str, payload: t.Any | None=None)
    payload: t.Any | None
    def __str__(self) -> str
    message: Any
```
- **Behavior**: Raised if a signature does not match.

#### `itsdangerous.exc.BadTimeSignature`

- **Import Path**: `from itsdangerous.exc import BadTimeSignature`
- **Required Test Import Paths**:
  - itsdangerous.exc.BadTimeSignature
- **Exact Test Import Statements**:
  - from itsdangerous.exc import BadTimeSignature
- **Kind**: class
- **Signature**:

```python
class BadTimeSignature(BadSignature):
    def __init__(self, message: str, payload: t.Any | None=None, date_signed: datetime | None=None)
    date_signed: Any
    payload: t.Any | None
    def __str__(self) -> str
    message: Any
```
- **Behavior**: Raised if a time-based signature is invalid. This is a subclass

#### `itsdangerous.exc.BadPayload`

- **Import Path**: `from itsdangerous.exc import BadPayload`
- **Required Test Import Paths**:
  - itsdangerous.exc.BadPayload
- **Exact Test Import Statements**:
  - from itsdangerous.exc import BadPayload
- **Kind**: class
- **Signature**:

```python
class BadPayload(BadData):
    def __init__(self, message: str, original_error: Exception | None=None)
    original_error: Exception | None
    def __str__(self) -> str
    message: Any
```
- **Behavior**: Raised if a payload is invalid. This could happen if the payload

#### `itsdangerous.signer.SigningAlgorithm`

- **Import Path**: `from itsdangerous.signer import SigningAlgorithm`
- **Required Test Import Paths**:
  - itsdangerous.signer.SigningAlgorithm
- **Exact Test Import Statements**:
  - from itsdangerous.signer import SigningAlgorithm
- **Kind**: class
- **Signature**:

```python
class SigningAlgorithm:
    def get_signature(self, key: bytes, value: bytes) -> bytes
    def verify_signature(self, key: bytes, value: bytes, sig: bytes) -> bool
```
- **Behavior**: Subclasses must implement :meth:`get_signature` to provide

#### `itsdangerous.signer._lazy_sha1`

- **Import Path**: `from itsdangerous.signer import _lazy_sha1`
- **Required Test Import Paths**:
  - itsdangerous.signer._lazy_sha1
- **Exact Test Import Statements**:
  - from itsdangerous.signer import _lazy_sha1
- **Kind**: function
- **Signature**:

```python
def _lazy_sha1(string: bytes=b'') -> t.Any
```
- **Behavior**: Don't access ``hashlib.sha1`` until runtime. FIPS builds may not include

#### `itsdangerous.signer.HMACAlgorithm`

- **Import Path**: `from itsdangerous.signer import HMACAlgorithm`
- **Required Test Import Paths**:
  - itsdangerous.signer.HMACAlgorithm
- **Exact Test Import Statements**:
  - from itsdangerous.signer import HMACAlgorithm
- **Kind**: class
- **Signature**:

```python
class HMACAlgorithm(SigningAlgorithm):
    default_digest_method: t.Any
    def __init__(self, digest_method: t.Any=None)
    def get_signature(self, key: bytes, value: bytes) -> bytes
    digest_method: t.Any
    def verify_signature(self, key: bytes, value: bytes, sig: bytes) -> bool
```
- **Behavior**: Provides signature generation using HMACs.

#### `itsdangerous.signer.Signer`

- **Import Path**: `from itsdangerous.signer import Signer`
- **Required Test Import Paths**:
  - itsdangerous.signer.Signer
- **Exact Test Import Statements**:
  - from itsdangerous.signer import Signer
- **Kind**: class
- **Signature**:

```python
class Signer:
    default_digest_method: t.Any
    default_key_derivation: str
    def __init__(self, secret_key: str | bytes | cabc.Iterable[str] | cabc.Iterable[bytes], salt: str | bytes | None=b'itsdangerous.Signer', sep: str | bytes=b'.', key_derivation: str | None=None, digest_method: t.Any | None=None, algorithm: SigningAlgorithm | None=None)
    @property
    def secret_key(self) -> bytes
    def derive_key(self, secret_key: str | bytes | None=None) -> bytes
    def get_signature(self, value: str | bytes) -> bytes
    def sign(self, value: str | bytes) -> bytes
    def verify_signature(self, value: str | bytes, sig: str | bytes) -> bool
    def unsign(self, signed_value: str | bytes) -> bytes
    def validate(self, signed_value: str | bytes) -> bool
    secret_keys: list[bytes]
    sep: bytes
    salt: Any
    key_derivation: str
    digest_method: t.Any
    algorithm: SigningAlgorithm
```
- **Raises** (implementation must reproduce these exact messages):
  - `The given separator cannot be used because it may be contained in the signature itself. ASCII letters, digits, and '-_=' must not be used.`
  - `Unknown key derivation method`
- **Behavior**: A signer securely signs bytes, then unsigns them to verify that

#### `itsdangerous.timed.TimestampSigner`

- **Import Path**: `from itsdangerous.timed import TimestampSigner`
- **Required Test Import Paths**:
  - itsdangerous.timed.TimestampSigner
- **Exact Test Import Statements**:
  - from itsdangerous.timed import TimestampSigner
- **Kind**: class
- **Signature**:

```python
class TimestampSigner(Signer):
    def get_timestamp(self) -> int
    def timestamp_to_datetime(self, ts: int) -> datetime
    def sign(self, value: str | bytes) -> bytes
    @overload
    def unsign(self, signed_value: str | bytes, max_age: int | None=None, return_timestamp: t.Literal[False]=False) -> bytes
    @overload
    def unsign(self, signed_value: str | bytes, max_age: int | None=None, return_timestamp: t.Literal[True]=True) -> tuple[bytes, datetime]
    def unsign(self, signed_value: str | bytes, max_age: int | None=None, return_timestamp: bool=False) -> tuple[bytes, datetime] | bytes
    def validate(self, signed_value: str | bytes, max_age: int | None=None) -> bool
    default_digest_method: t.Any
    default_key_derivation: str
    def __init__(self, secret_key: str | bytes | cabc.Iterable[str] | cabc.Iterable[bytes], salt: str | bytes | None=b'itsdangerous.Signer', sep: str | bytes=b'.', key_derivation: str | None=None, digest_method: t.Any | None=None, algorithm: SigningAlgorithm | None=None)
    @property
    def secret_key(self) -> bytes
    def derive_key(self, secret_key: str | bytes | None=None) -> bytes
    def get_signature(self, value: str | bytes) -> bytes
    def verify_signature(self, value: str | bytes, sig: str | bytes) -> bool
    secret_keys: list[bytes]
    sep: bytes
    salt: Any
    key_derivation: str
    digest_method: t.Any
    algorithm: SigningAlgorithm
```
- **Raises** (implementation must reproduce these exact messages):
  - `timestamp missing`
  - `Malformed timestamp`
- **Behavior**: Works like the regular :class:`.Signer` but also records the time

### Capability: Secret key rotation and fallback signers

## Purpose

Two independent escape hatches keep already-issued tokens valid across a configuration change. **Key rotation** is implemented inside a single `Signer`: the constructor accepts either one key or an iterable of keys ordered oldest to newest, and the signer signs with the newest while verifying against every one. **Fallback signers** are implemented by `Serializer`: when unsigning with the configured signer fails, it builds and tries additional signer instances with different parameters, so a digest, key-derivation, or algorithm upgrade does not strand existing values. They compose — a fallback signer is constructed once per secret key — so a deployment can rotate keys and change digests at the same time.

## Key rotation inside a signer

`secret_key` is normalized into `secret_keys`, a list of bytes: a lone `str` or `bytes` becomes a one-element list (a `bytes` value is never iterated per character), any other iterable is converted element by element, so tuples and generators are accepted. The `secret_key` property is not a separate field; it always returns `secret_keys[-1]`, which is the compatibility surface for pre-rotation code.

Signing and default derivation always use the last element: `get_signature` and `sign` call `derive_key()` with no argument, which falls back to `secret_keys[-1]`, and `derive_key(key)` accepts an explicit key to derive from, coercing it to bytes. Verification is different: `verify_signature` iterates `reversed(self.secret_keys)`, i.e. newest first, and returns `True` on the first match. Two consequences are test-visible. First, the iteration order is newest-to-oldest, so the common case (a token minted by the current key) costs one HMAC. Second, an undecodable signature never reaches that loop: the base64 decode happens once, before any key is looked at, and its `except Exception` returns `False` immediately, so no key is attempted and `unsign` reports an ordinary `BadSignature` with `payload` set to the value. That is the opposite of a signature that decodes but does not match, which does walk every key newest-to-oldest and only then fails.

Rotation is append-only in practice. Adding a key at the end changes what new tokens are signed with while old tokens keep verifying; removing a key from the list immediately invalidates every token it signed, which is how you expire a compromised key after its tokens age out. Reordering is harmless for verification but decisive for signing, since only the final element signs.

An empty key list is accepted at construction; nothing is validated up front. Only the paths that actually index `[-1]` fail: `sign`/`get_signature`, `derive_key()` called with no argument, and the `secret_key` property each raise `IndexError`. Verification is a separate path and does not raise: `verify_signature` loops over `reversed([])` zero times and returns `False`, so `unsign` raises a plain `BadSignature` carrying the value as `payload`, and `validate` returns `False`. A signer built from a filtered, accidentally empty key list therefore still constructs and still reports ordinary non-matches instead of crashing on load.

## Fallback signers in the serializer

`iter_unsigners` defines the exact trial sequence, and everything else follows from it. It yields the primary signer first, built by `make_signer` with the *whole* `secret_keys` list, so the primary alone handles rotation. Then, for each entry in `fallback_signers` in list order, it yields one signer per secret key, in oldest-to-newest order, each constructed with a *single* key rather than the list. The total is `1 + len(fallback_signers) * len(secret_keys)`. Tests assert this count and the per-signer digest methods, so both the arity and the ordering are load-bearing.

The three accepted fallback entry forms are resolved differently. A `dict` is used as the complete kwargs for the serializer's own `signer` class — it does not merge with `signer_kwargs`, it replaces them. A `(signer_class, kwargs)` tuple instantiates that class with that dict. A bare class instantiates it with the serializer's `signer_kwargs`. In every form the salt comes from the call (`salt` argument, else the serializer's `salt`), so a fallback never rescues a token signed under a different salt.

`loads` walks the iterator and returns the payload of the first signer whose `unsign` succeeds, then deserializes it. Only `BadSignature` advances the loop; the exception from the *last* attempt is re-raised, which may well come from a fallback rather than the primary — tests that check a `BadSignature` message after a failed multi-signer load are observing the final fallback's message, not the configured signer's. Two exceptions deliberately break out early: `BadPayload` from `load_payload` propagates immediately (fallbacks are not tried), and `TimedSerializer.loads` re-raises `SignatureExpired` without trying further signers, because the signature was mathematically valid and only time rejected it. A `BadTimeSignature` that is merely a signature mismatch is an ordinary `BadSignature` subclass and does advance the loop.

`default_fallback_signers` is an empty list — modern versions ship no implicit SHA-512 fallback. When the argument is `None` the class attribute is copied with `list(...)`, so mutating the instance list does not corrupt the class default; when an explicit list is passed it is stored by reference.

The same iterator backs `loads_unsafe`: after every signer fails, the surviving `BadSignature.payload` (the still-encoded value split off before the separator) is what gets deserialized for the `(False, payload)` result.

## `NoneAlgorithm`

A `SigningAlgorithm` whose `get_signature` returns `b""`, so the signed form is the value followed by a trailing separator with nothing after it (`b"hello."`). Verification inherits the base implementation, which compares digests against the expected empty signature, so any non-empty signature is a mismatch. It exists for trusted or externally authenticated contexts and for exercising the algorithm hook; because the signature carries no secret, it must never be used where tampering matters.

## Edge cases worth pinning down

Passing `salt=None` to a serializer is not the same as the default: the serializer stores `None` and the signer's own default salt applies, which differs from the serializer's default salt string. `dumps`, `loads`, `make_signer`, and `iter_unsigners` all take a per-call salt that overrides the stored one and is applied uniformly to primary and fallbacks. Because the derived signing key mixes the salt in, changing the salt invalidates tokens even when the secret keys are unchanged, and rotation cannot compensate for it.

#### Exact API Reference

#### `itsdangerous.signer.NoneAlgorithm`

- **Import Path**: `from itsdangerous.signer import NoneAlgorithm`
- **Required Test Import Paths**:
  - itsdangerous.signer.NoneAlgorithm
- **Exact Test Import Statements**:
  - from itsdangerous.signer import NoneAlgorithm
- **Kind**: class
- **Signature**:

```python
class NoneAlgorithm(SigningAlgorithm):
    def get_signature(self, key: bytes, value: bytes) -> bytes
    def verify_signature(self, key: bytes, value: bytes, sig: bytes) -> bool
```
- **Behavior**: Provides an algorithm that does not perform any signing and

### Capability: Object serialization into signed tokens

## Purpose and layering

`Serializer` is the object-to-token layer: it turns an arbitrary Python object into bytes with a pluggable data serializer, signs those bytes with a `Signer`, and reverses the process on the way in. It also owns everything between the two halves: salt threading, signer construction, key rotation, fallback signers, and the file-like convenience wrappers. Subclasses (`TimedSerializer`, `URLSafeSerializer`) only swap class defaults or override `dump_payload`/`load_payload`, so the invariants below hold for all of them.

## Round-trip state machine

Outbound: `dumps(obj, salt)` calls `dump_payload(obj)`, which returns `want_bytes(serializer.dumps(obj, **serializer_kwargs))` — always bytes, UTF-8 encoded when the serializer emits text. That byte string goes to `make_signer(salt).sign(...)`. The result is decoded back to `str` **only if** `is_text_serializer` is true; otherwise raw bytes are returned. The return type is fixed per instance, not per call, so callers that dump to a file must choose `StringIO` or `BytesIO` to match.

Inbound: `loads(s, salt)` coerces `s` to bytes, then loops over `iter_unsigners(salt)`. Each candidate unsigns and the recovered payload goes to `load_payload`. Only `BadSignature` is caught (the last one is re-raised); `BadPayload` escapes immediately, so a validly signed but undecodable token never falls through to later unsigners.

## Construction and defaults

`secret_keys` is materialized once by `_make_keys_list`: a bare `str`/`bytes` becomes a one-element list, any other iterable is consumed and each entry coerced to bytes — oldest first, newest last. `secret_key` is a property returning the newest entry. A generator passed here is exhausted at construction.

`salt` is `b"itsdangerous"` by default and coerced to bytes, unless the caller passes `None`, which is left alone so the signer's own default applies. Per-call `salt=` on `dumps`/`loads` overrides the instance salt for both signing and unsigning; that is the mechanism behind distinct signing contexts — `dumps(x, salt="other")` is unreadable without the matching `salt=`.

`serializer` defaults to the class attribute `default_serializer` (`json`), `signer` to `default_signer`; `signer_kwargs` and `serializer_kwargs` normalize from falsy values to `{}`. `serializer_kwargs` are forwarded to `dumps` only — never to `loads`. `fallback_signers` defaults to `list(default_fallback_signers)`, so the class-level list is copied, protecting it from instance mutation, but an explicitly supplied list is stored by reference.

`is_text_serializer` is computed eagerly at construction by calling `serializer.dumps({})` once and checking for `str`. That probe is a real call: a serializer that raises on an empty dict fails during `__init__`, and one with side effects fires them at construction.

## Signer ordering and fallbacks

`make_signer(salt)` returns `signer(secret_keys, salt=salt, **signer_kwargs)` — the whole list is handed over, so verification inside one signer already tries every key. `iter_unsigners` yields that configured signer first, then expands each fallback entry into one signer per secret key:

* a `dict` becomes the full kwargs set and the configured signer class is used — it **replaces** `signer_kwargs` rather than merging;
* a `(signer_cls, kwargs)` tuple supplies both;
* a bare `Signer` subclass reuses the instance's `signer_kwargs`.

Order is test-visible: the first yielded signer reflects the configured digest/derivation, all later ones the fallback. Fallbacks only accept tokens minted under older parameters; they never sign.

## Error semantics

`load_payload` catches `Exception`, not just decode errors, and re-raises `BadPayload` with `original_error` set and the exception chained. On the `BadSignature.payload` branch of `loads_unsafe`, that wrapper is what turns "bad signature, undecodable body" into `(False, None)` rather than an escaping exception; it plays no such role on the primary load path.

`Signer.unsign` attaches the pre-signature fragment as `BadSignature.payload` when verification fails, but leaves it `None` when the separator is absent entirely. Loading that payload is the documented way to inspect a tampered token without trusting it.

`loads_unsafe` never propagates `BadSignature`, but it is **not** exception-free. Its success path delegates to `loads`, so a token whose signature verifies while the body cannot be deserialized raises `BadPayload` straight through and out of `loads_unsafe` — reachable in practice when a token minted by a URL-safe serializer under the same key and salt verifies under a base `Serializer`, whose `json.loads` rejects the base64 body. Only the `BadSignature` branch is guarded: with a payload it returns `(False, load_payload(payload))`; if the payload is `None`, or the secondary `load_payload` raises `BadPayload`, it returns `(False, None)`. Subclasses reuse `_loads_unsafe_impl(s, salt, load_kwargs, load_payload_kwargs)` to forward extra unsign arguments, as `TimedSerializer` does with `max_age`.

The base `loads` accepts `**kwargs` and ignores them; the parameter exists only so subclass signatures such as `loads(s, max_age=..., return_timestamp=...)` stay compatible.

## Tests that pin exact behavior

Output is deterministic: the default digest and an explicit `sha1` produce byte-identical tokens, while `sha512` differs. Changing any character of a token — upper-casing, appending, shifting the first character, deleting dots — must raise `BadSignature` even when the body would still parse. A changed signer class (`default_key_derivation = "hmac"`) or a `key_derivation` in `signer_kwargs` must both alter the token. `serializer_kwargs={"skipkeys": True}` must round-trip `{(): 1}` as `{}`, and the raw serializer stays reachable as `serializer.serializer`.

`dump`/`load`/`load_unsafe` are thin wrappers: `dump` writes the `dumps` result, `load` reads the whole file and calls `loads`.

#### Exact API Reference

#### `itsdangerous.serializer.Serializer`

- **Import Path**: `from itsdangerous.serializer import Serializer`
- **Required Test Import Paths**:
  - itsdangerous.serializer.Serializer
- **Exact Test Import Statements**:
  - from itsdangerous.serializer import Serializer
- **Kind**: class
- **Signature**:

```python
class Serializer(t.Generic[_TSerialized]):
    default_serializer: _PDataSerializer[t.Any]
    default_signer: type[Signer]
    default_fallback_signers: list[dict[str, t.Any] | tuple[type[Signer], dict[str, t.Any]] | type[Signer]]
    @overload
    def __init__(self: Serializer[str], secret_key: str | bytes | cabc.Iterable[str] | cabc.Iterable[bytes], salt: str | bytes | None=b'itsdangerous', serializer: None | _PDataSerializer[str]=None, serializer_kwargs: dict[str, t.Any] | None=None, signer: type[Signer] | None=None, signer_kwargs: dict[str, t.Any] | None=None, fallback_signers: list[dict[str, t.Any] | tuple[type[Signer], dict[str, t.Any]] | type[Signer]] | None=None)
    @overload
    def __init__(self: Serializer[bytes], secret_key: str | bytes | cabc.Iterable[str] | cabc.Iterable[bytes], salt: str | bytes | None, serializer: _PDataSerializer[bytes], serializer_kwargs: dict[str, t.Any] | None=None, signer: type[Signer] | None=None, signer_kwargs: dict[str, t.Any] | None=None, fallback_signers: list[dict[str, t.Any] | tuple[type[Signer], dict[str, t.Any]] | type[Signer]] | None=None)
    @overload
    def __init__(self: Serializer[bytes], secret_key: str | bytes | cabc.Iterable[str] | cabc.Iterable[bytes], salt: str | bytes | None=b'itsdangerous', *, serializer: _PDataSerializer[bytes], serializer_kwargs: dict[str, t.Any] | None=None, signer: type[Signer] | None=None, signer_kwargs: dict[str, t.Any] | None=None, fallback_signers: list[dict[str, t.Any] | tuple[type[Signer], dict[str, t.Any]] | type[Signer]] | None=None)
    @overload
    def __init__(self, secret_key: str | bytes | cabc.Iterable[str] | cabc.Iterable[bytes], salt: str | bytes | None, serializer: t.Any, serializer_kwargs: dict[str, t.Any] | None=None, signer: type[Signer] | None=None, signer_kwargs: dict[str, t.Any] | None=None, fallback_signers: list[dict[str, t.Any] | tuple[type[Signer], dict[str, t.Any]] | type[Signer]] | None=None)
    @overload
    def __init__(self, secret_key: str | bytes | cabc.Iterable[str] | cabc.Iterable[bytes], salt: str | bytes | None=b'itsdangerous', *, serializer: t.Any, serializer_kwargs: dict[str, t.Any] | None=None, signer: type[Signer] | None=None, signer_kwargs: dict[str, t.Any] | None=None, fallback_signers: list[dict[str, t.Any] | tuple[type[Signer], dict[str, t.Any]] | type[Signer]] | None=None)
    def __init__(self, secret_key: str | bytes | cabc.Iterable[str] | cabc.Iterable[bytes], salt: str | bytes | None=b'itsdangerous', serializer: t.Any | None=None, serializer_kwargs: dict[str, t.Any] | None=None, signer: type[Signer] | None=None, signer_kwargs: dict[str, t.Any] | None=None, fallback_signers: list[dict[str, t.Any] | tuple[type[Signer], dict[str, t.Any]] | type[Signer]] | None=None)
    @property
    def secret_key(self) -> bytes
    def load_payload(self, payload: bytes, serializer: _PDataSerializer[t.Any] | None=None) -> t.Any
    def dump_payload(self, obj: t.Any) -> bytes
    def make_signer(self, salt: str | bytes | None=None) -> Signer
    def iter_unsigners(self, salt: str | bytes | None=None) -> cabc.Iterator[Signer]
    def dumps(self, obj: t.Any, salt: str | bytes | None=None) -> _TSerialized
    def dump(self, obj: t.Any, f: t.IO[t.Any], salt: str | bytes | None=None) -> None
    def loads(self, s: str | bytes, salt: str | bytes | None=None, **kwargs: t.Any) -> t.Any
    def load(self, f: t.IO[t.Any], salt: str | bytes | None=None) -> t.Any
    def loads_unsafe(self, s: str | bytes, salt: str | bytes | None=None) -> tuple[bool, t.Any]
    def load_unsafe(self, f: t.IO[t.Any], salt: str | bytes | None=None) -> tuple[bool, t.Any]
    secret_keys: list[bytes]
    salt: Any
    serializer: _PDataSerializer[_TSerialized]
    is_text_serializer: bool
    signer: type[Signer]
    signer_kwargs: dict[str, t.Any]
    fallback_signers: list[dict[str, t.Any] | tuple[type[Signer], dict[str, t.Any]] | type[Signer]]
    serializer_kwargs: dict[str, t.Any]
```
- **Raises** (implementation must reproduce these exact messages):
  - `Could not load the payload because an exception occurred on unserializing the data.`
- **Behavior**: A serializer wraps a :class:`~itsdangerous.signer.Signer` to

### Capability: Timestamped signing and token expiration

## Purpose and token shape

Timestamped signing adds a second field holding the integer signing time, so a verifier can decide that a token is too old even though its signature is genuine. `TimestampSigner.sign` reuses the base signer's layout and produces three separator-delimited segments:

```
value . base64(int_to_bytes(get_timestamp())) . signature
```

The signature is computed over everything before the *last* separator, which means the timestamp itself is tamper-evident: editing it invalidates the token. `get_timestamp()` returns `int(time.time())` (whole seconds); `timestamp_to_datetime` turns a raw timestamp into a timezone-aware UTC `datetime`. `sign` always returns `bytes`, even when handed `str`.

A plain `Signer` token has no timestamp segment, so feeding a genuine one to `TimestampSigner.unsign` fails with `BadTimeSignature("timestamp missing")` — the base signature verifies, but the payload holds no separator. Two neighbouring inputs land elsewhere: a plain token whose base signature does *not* verify re-raises the original `BadSignature` from the pre-split guard described below, and a genuine plain token whose payload itself contains the separator survives that guard, reaches `rsplit`, and ends as `BadTimeSignature("Malformed timestamp")`.

## Verification order in `unsign`

The sequence matters because each step decides which exception surfaces:

1. Call the inherited `unsign`. On `BadSignature`, keep the exception as `sig_error` and continue with `result = e.payload or b""` instead of raising at once.
2. Before splitting, guard on the separator: if `sep not in result`, raise the remembered `sig_error` when one exists, otherwise raise `BadTimeSignature("timestamp missing", payload=result)`. So a tampered token lacking a separator re-raises the original `BadSignature` (when `e.payload` was `None`, `result` is `b""`, which also lacks the separator, so the same branch fires), and the `"timestamp missing"` message appears only when the base signature verified.
3. Split off the timestamp with `rsplit(sep, 1)`. Values containing the separator are preserved because only the final segment is taken. A genuine plain token whose payload contains the separator is split here too; its tail fails decoding and the outcome, at step 6, is `BadTimeSignature("Malformed timestamp")` with `payload` truncated at the last separator. If the base signature had failed instead, step 5 produces `BadTimeSignature(str(sig_error), payload=value, date_signed=<datetime or None>)`.
4. Decode `bytes_to_int(base64_decode(ts_bytes))` inside a bare `except Exception`, so invalid base64 and wrong-length integers (the integer decoder unpacks exactly 8 big-endian bytes) both collapse to "timestamp is `None`".
5. If a signature error was recorded: raise `BadTimeSignature(str(sig_error))` with `payload=value` (timestamp stripped) and `date_signed` set when the timestamp decoded, `None` otherwise. If converting that integer to a datetime overflows (`ValueError`/`OSError`/`OverflowError`), raise `BadTimeSignature("Malformed timestamp", payload=value)` instead.
6. If the signature was fine but the timestamp is absent or undecodable, raise `BadTimeSignature("Malformed timestamp", payload=value)`.
7. Only then apply the age check.

Consequences worth testing: `date_signed` is a `datetime` on a *tampered* token whose timestamp still parses, and `None` for missing or malformed timestamps. `payload` on any `BadTimeSignature` from a timed token is the value without the timestamp field, which is why a serializer caller can pass `exc.payload` straight to `load_payload`.

## Age semantics

With `max_age` supplied, `age = get_timestamp() - ts_int` and:

- `age > max_age` raises `SignatureExpired("Signature age {age} > {max_age} seconds")`;
- `age < 0` raises `SignatureExpired("Signature age {age} < 0 seconds")` — future-dated tokens are rejected, not merely tolerated;
- `age == max_age` passes, so the boundary is inclusive.

Both comparisons are skipped when `max_age` is `None`, which means a future timestamp is accepted silently in that mode. `SignatureExpired` carries `payload=value` and `date_signed=self.timestamp_to_datetime(ts_int)`. Since the conversion uses `datetime.fromtimestamp(ts, tz=timezone.utc)`, the value is always aware, equals an aware UTC datetime in comparisons, and is never naive. Subclasses may override `get_timestamp` (or `timestamp_to_datetime`) to pin the clock in tests.

`unsign` returns `bytes` by default; `return_timestamp=True` switches the result to `(value, datetime)`. `validate(signed_value, max_age)` returns a bool and swallows `BadSignature`, so both a bad signature and an expired one yield `False`.

## `TimedSerializer`

Its only structural change is `default_signer = TimestampSigner`; `signer_kwargs` (salt, digest method, key derivation, separator) reach the timestamp signer unchanged, so every token carries a timestamp segment automatically. `loads` accepts `max_age` as the second positional parameter and `salt` last — the opposite of `Serializer.loads`, whose second positional is `salt`. A positional call written for the base serializer therefore binds the salt to `max_age`; since that value is then a `str`/`bytes` rather than `None`, `unsign` reaches `age = self.get_timestamp() - ts_int` and evaluates `age > max_age`, which raises `TypeError` (int versus str/bytes) on any token whose signature verifies. The mistake fails loudly at the age comparison instead of yielding a spurious `SignatureExpired` or a silent success; only an integer in that slot could be read as an age.

`loads` walks `iter_unsigners(salt)` (the newest key first, then each fallback signer against every key), calls `unsign(s, max_age=max_age, return_timestamp=True)`, then deserializes with `load_payload`. Rules:

- `SignatureExpired` is re-raised immediately; remaining keys are **not** tried once a signature verifies but is stale.
- Any other `BadSignature` is remembered and iteration continues.
- If every signer fails, the last `BadSignature` is raised.
- The age check runs before deserialization, so an expired token raises `SignatureExpired` even if its payload is also undecodable. The payload is still available via `exc.payload`.
- `return_timestamp=True` returns `(payload, datetime)` with the timestamp of the key that verified.

`loads_unsafe(s, max_age=None, salt=None)` returns `(bool, value)`: `(True, obj)` when everything validates; on `BadSignature` (which includes `SignatureExpired`) it returns `(False, load_payload(e.payload))`, or `(False, None)` when the exception has no payload or the payload fails to load. Expired tokens therefore come back as `(False, obj)` — the object is handed over although it failed validation, which is exactly what "unsafe" means, so callers must gate on the boolean. Only `BadSignature` is caught; `BadPayload` from a validly signed but undeserializable token propagates.

## Layered variants

`URLSafeTimedSerializer` inherits these rules untouched and merely base64/compression-wraps the serialized payload, giving `base64([zlib]payload).timestamp.signature`. An expired exception's `payload` is then the encoded payload, still acceptable to `load_payload`.

## Worked expectations (clock frozen at T)

| action | result |
| --- | --- |
| sign then `unsign(max_age=10)` at T+1 | value |
| same token at T+11, `max_age=10` | `SignatureExpired`, `date_signed == T`, message `Signature age 11 > 10 seconds` |
| `max_age` omitted on a future-dated token | accepted |
| genuine plain-Signer token, payload without `sep` | `BadTimeSignature("timestamp missing")` |
| plain-Signer token failing base signature, no `sep` in payload | the original `BadSignature`, re-raised unchanged |
| genuine plain-Signer token whose payload contains `sep` | `BadTimeSignature("Malformed timestamp")`, `payload` truncated at last `sep` |
| `TimedSerializer.loads_unsafe(expired)` | `(False, original_object)` |

#### Exact API Reference

#### `itsdangerous.timed.TimedSerializer`

- **Import Path**: `from itsdangerous.timed import TimedSerializer`
- **Required Test Import Paths**:
  - itsdangerous.timed.TimedSerializer
- **Exact Test Import Statements**:
  - from itsdangerous.timed import TimedSerializer
- **Kind**: class
- **Signature**:

```python
class TimedSerializer(Serializer[_TSerialized]):
    default_signer: type[TimestampSigner]
    def iter_unsigners(self, salt: str | bytes | None=None) -> cabc.Iterator[TimestampSigner]
    def loads(self, s: str | bytes, max_age: int | None=None, return_timestamp: bool=False, salt: str | bytes | None=None) -> t.Any
    def loads_unsafe(self, s: str | bytes, max_age: int | None=None, salt: str | bytes | None=None) -> tuple[bool, t.Any]
```
- **Behavior**: Uses :class:`TimestampSigner` instead of the default

#### `itsdangerous.exc.SignatureExpired`

- **Import Path**: `from itsdangerous.exc import SignatureExpired`
- **Required Test Import Paths**:
  - itsdangerous.exc.SignatureExpired
- **Exact Test Import Statements**:
  - from itsdangerous.exc import SignatureExpired
- **Kind**: class
- **Signature**:

```python
class SignatureExpired(BadTimeSignature):
    def __init__(self, message: str, payload: t.Any | None=None, date_signed: datetime | None=None)
    date_signed: Any
    payload: t.Any | None
    def __str__(self) -> str
    message: Any
```
- **Behavior**: Raised if a signature timestamp is older than ``max_age``. This

### Capability: Failure inspection and lenient loading

## Shape of the failure surface

Every exception ItsDangerous *defines* descends from `BadData`, so `except BadData` is the catch-all for the library's own failures, while callers who care about cause narrow to `BadSignature`, `BadTimeSignature`, `SignatureExpired`, or `BadPayload`. That scope is the important part: `BadData` is the base "for all exceptions that ItsDangerous defines", not a wrapper around anything that can escape the library. Errors raised below it are not converted. An object the JSON serializer cannot handle during `dumps`, or a non-str/bytes argument such as `None` passed to `loads`, propagates unchanged as `TypeError`/`ValueError`. Do not wrap an entire dumps/loads workflow in `except BadData` and assume nothing else can get out.

The hierarchy is single-inheritance and strictly layered:

- `BadData` stores the message it was constructed with, passes it to `Exception`, and its `__str__` returns that message verbatim. It therefore behaves like a plain exception for formatting and `repr`, but the text stays reachable as an attribute.
- `BadSignature` marks a value that did not verify. Its `payload` is the *still-serialized* payload extracted from the token, not a decoded Python object, and it defaults to `None`. It is deliberately exposed even for tampered input, because diagnostics and even recovery sometimes need the bytes.
- `BadTimeSignature` is `BadSignature` plus `date_signed`, a timezone-aware `datetime` for the moment the token claims to have been signed, or `None` when that moment could not be recovered — missing or non-integer timestamp bytes, or an integer outside the range of representable datetimes.
- `SignatureExpired` is the narrowest time error and is used both for tokens older than `max_age` and for tokens whose timestamp lies in the future; the message spells out the computed age and the bound, e.g. `Signature age 11 > 10 seconds` or `Signature age -3600 < 0 seconds`. Its `date_signed` may be `None`, so an expiry error does not always carry a date.
- `BadHeader` is `BadSignature` plus `header` and `original_error`. It is exported and constructible, but no serializer in this library sets a header, so nothing in a normal run raises it.
- `BadPayload` carries `original_error`, the exception thrown while unserializing. Crucially it is a sibling of `BadSignature`, **not** a subclass. That single fact drives most of the ordering behavior below: signature failures and payload failures take different paths through `loads`, rotation, and unsafe loading.

All optional attributes default to `None` and are plain writable instance attributes, so tests can overwrite `payload` (for example setting it to `None` before re-raising) and the change is observed by callers.

## Ordering inside a timed unsign

A timed token is checked in a fixed sequence, and which exception surfaces depends on how far parsing got:

1. The signature is verified first. If the separator is absent entirely, a recorded signature error is re-raised as-is; otherwise `BadTimeSignature("timestamp missing", payload=...)` is raised, and `date_signed` stays `None`.
2. If the value splits, the trailing timestamp is base64/`int` decoded. A signature failure at this point is re-raised as `BadTimeSignature` with `payload` set to the value part and `date_signed` filled in when the timestamp decoded to an in-range datetime. Two conversion branches must be told apart. If the timestamp bytes never decode to an integer (bad base64, non-numeric text), the caller sees `BadTimeSignature("Malformed timestamp", payload=value)` with `date_signed` `None`. If the bytes do decode to a valid integer that merely falls outside the representable datetime range (out-of-range epoch, 32-bit overflow, platform `OSError` converting), that is *not* malformed: `date_signed` is simply left `None` and the error surfacing is whatever the flow produces — the re-raised `BadTimeSignature` or a later `SignatureExpired` — still carrying `payload` but no date.
3. If the signature verified but no integer timestamp survived, `BadTimeSignature("Malformed timestamp")` is raised.
4. Only then is `max_age` applied: too old or negative age raises `SignatureExpired` carrying both `payload` and `date_signed`, the latter possibly `None`.

Because `payload` is populated only after a successful split, a `BadSignature` from a value that never contained a separator has `payload is None`, whereas a wrong-key or truncated token usually carries usable bytes.

## Rotation and expiry interaction

`Serializer.loads` walks every signer from `iter_unsigners`, remembers the most recent `BadSignature` and moves on, raising the last one only when all keys fail. `BadPayload` is not caught there: a correctly signed but undeserializable payload aborts the loop immediately, no fallback key is tried, and the `BadPayload` reaches the caller. `TimedSerializer.loads` adds one exception to the same loop: `SignatureExpired` is re-raised at once rather than remembered. An expired token therefore can never be rescued by an older key in the rotation list, which is exactly what makes expiry meaningful.

## Unsafe loading

`loads_unsafe` does not skip verification; it runs the strict path first and converts the outcome into a `(signature_valid, payload)` pair. Success yields `(True, obj)`. A `BadSignature` with a payload is re-deserialized and returns `(False, obj)` — the tampered value is still handed back, which is the debugging value and the security hazard. A `BadSignature` with `payload is None` returns `(False, None)`, and a `BadSignature` whose payload fails to re-deserialize also returns `(False, None)`, that inner `BadPayload` being swallowed.

Two consequences are easy to miss. First, a valid signature over a corrupt payload still raises `BadPayload` out of `loads_unsafe`, because that error is not a `BadSignature` and nothing catches it. Second, the timed override forwards `max_age` into the strict call, so an expired-but-authentic token comes back as `(False, obj)` with `obj` already loaded rather than raising — expiry degrades to a flag. Salt and signer selection are honored as in `loads`, including instance-level replacement of `serializer.signer`. The file-based counterparts read the handle and delegate to the string methods, so file position and handle type must match the serializer's text/bytes mode.

## URL-safe decoding failures

For URL-safe serializers, corruption downstream of a good signature surfaces as `BadPayload`, with messages about base64 decoding or zlib decompression and the underlying exception attached as `original_error`. Inside `load`/`loads`/`loads_unsafe` those decode and decompress failures are always wrapped this way, so catching `BadPayload` is sufficient there and nothing is missed. A bare `BadData` is different: it comes only from invoking the public `base64_decode` helper directly on bad input. No serializer loading path raises `BadData` itself, so a test expecting `loads` or `loads_unsafe` to surface it on a corrupt payload has the wrong type.

#### Exact API Reference

#### `itsdangerous.exc.BadData`

- **Import Path**: `from itsdangerous.exc import BadData`
- **Required Test Import Paths**:
  - itsdangerous.exc.BadData
- **Exact Test Import Statements**:
  - from itsdangerous.exc import BadData
- **Kind**: exception
- **Signature**:

```python
class BadData(Exception):
    def __init__(self, message: str)
    def __str__(self) -> str
    message: Any
```
- **Behavior**: Raised if bad data of any sort was encountered. This is the base

## Detailed Implementation Nodes

### Node: Byte coercion and URL-safe base64 encoding

- `want_bytes`: convert only `str` via `s.encode(encoding, errors)`; return `bytes` input as the identical object; let every other type pass through unchanged. Defaults UTF-8 / `strict`.
- `base64_encode`: coerce with UTF-8, apply urlsafe base64, then `rstrip(b'=')`. Always return `bytes`; never insert line breaks; empty input gives `b''`.
- `base64_decode`: coerce with ASCII and `errors='ignore'` (a non-ASCII character in `str` is dropped, so the result is usually silently different bytes rejected later as `BadSignature`, not `BadData`); append `b'=' * (-len(s) % 4)` measured after the drop; urlsafe-decode; translate `TypeError`/`ValueError` (covers `binascii.Error`) into `BadData` with the fixed message; allow both `-_` and `+/` alphabets and skip other characters; empty input gives `b''`; post-drop data-character count ≡ 1 mod 4 is the rejection case.
- `int_to_bytes`: pack `>Q`, strip leading `\x00`; minimal variable width (0-8 bytes); `0` → `b''`; range `[0, 2**64)`; out-of-range raises `struct.error`.
- `bytes_to_int`: `rjust(8, b'\x00')` then unpack `>Q`; accepts 0-8 bytes, including non-minimal encodings; longer input raises `struct.error`.
- `is_text_serializer`: return `isinstance(serializer.dumps({}), str)`; cached on `Serializer`, re-probed when `load_payload` receives an override.
- Payload bridge: `dump_payload` returns `want_bytes(serializer.dumps(obj, **serializer_kwargs))`; `dumps` decodes the signed token to `str` iff the serializer is textual.
- URL-safe dump order: serialize → `zlib.compress` → keep only if `len(compressed) < len(json) - 1` → base64url → prefix `b'.'` when compressed → sign.
- URL-safe load order: strip leading `b'.'` (sets the decompress flag) → base64url decode → `zlib.decompress` if flagged → decode UTF-8 when textual → `loads`. Wrap each stage in `BadPayload`, distinct messages, `original_error` preserved; it is not a `BadSignature`, so it escapes `loads`.
- `URLSafe*` use `_CompactJSON`: `separators=(',', ':')`, `ensure_ascii=False`.

```python
from itsdangerous.encoding import base64_encode, base64_decode, int_to_bytes, bytes_to_int
from itsdangerous.url_safe import URLSafeSerializer

assert base64_encode(b"\xfb\xff") == b"-_8"          # no trailing '='
assert base64_decode(b"-_8") == base64_decode("-_8=") == b"\xfb\xff"
assert base64_encode("") == b"" and base64_decode("") == b""
assert int_to_bytes(0) == b"" and int_to_bytes(192) == b"\xc0"
assert bytes_to_int(int_to_bytes(2**64 - 1)) == 2**64 - 1

s = URLSafeSerializer("secret-key")
token = s.dumps({"id": 42})            # 'eyJpZCI6NDJ9.<sig>', no leading dot
assert not token.startswith(".")
assert s.loads(s.dumps("a" * 1000)).startswith("a")   # zlib path, token begins '.'
```

### Node: Signing and verifying raw values

- `secret_keys` must be `list[bytes]` at all times; a scalar key is wrapped in a list, an iterable consumed in order. `secret_key` must return `secret_keys[-1]`.
- Signing always uses `secret_keys[-1]`; verification iterates `reversed(secret_keys)` and stops at the first success.
- `sep` must be bytes; raise `ValueError` in the constructor if it appears anywhere in `A-Za-z0-9-_=`.
- `salt=None` must substitute `b"itsdangerous.Signer"`; `key_derivation=None` must substitute the class attribute before storing.
- `derive_key` dispatches on four scheme strings; `django-concat` must include the literal `b"signer"` between salt and key. Any other string raises `TypeError` lazily on call, not at construction.
- `get_signature` must base64-encode (URL-safe, no padding) the raw bytes from `algorithm.get_signature`.
- `verify_signature` must catch all exceptions from base64 decode and return `False`, then loop over reversed keys.
- `unsign` must use `rsplit(sep, 1)`. Missing separator: `BadSignature` with no payload. Mismatch: `BadSignature` with `payload=value` (pre-separator bytes).
- `validate` must return `False` for any `BadSignature`, never re-raise.
- An explicit `algorithm` skips building `HMACAlgorithm` but `self.digest_method` is still set.
- `TimestampSigner.sign` stamps then signs: `timestamp = base64_encode(int_to_bytes(self.get_timestamp()))`, return `value + sep + timestamp + sep + self.get_signature(value + sep + timestamp)`.
- `TimestampSigner.unsign` calls `super().unsign(...)` inside a try; on `BadSignature` it stores `sig_error` and continues with `e.payload or b""`; otherwise `sig_error` is `None`.
- If `sep not in result`: `raise sig_error` when set, else `BadTimeSignature("timestamp missing", payload=result)`.
- Otherwise `value, ts_bytes = result.rsplit(sep, 1)`; decode `ts_int = bytes_to_int(base64_decode(ts_bytes))` under `except Exception: pass`, so a bad timestamp leaves `ts_int`/`ts_dt` as `None`.
- With `sig_error` set, build `ts_dt` via `timestamp_to_datetime`, raising `BadTimeSignature("Malformed timestamp", payload=value)` on `ValueError`/`OSError`/`OverflowError`; then raise `BadTimeSignature(str(sig_error), payload=value, date_signed=ts_dt)` -- never the base error.
- Signature verified but `ts_int is None`: raise `BadTimeSignature("Malformed timestamp", payload=value)`.
- `max_age` check: `age = get_timestamp() - ts_int`; raise `SignatureExpired(payload=value, date_signed=timestamp_to_datetime(ts_int))` for `age > max_age` and for `age < 0`.
- Return `(value, timestamp_to_datetime(ts_int))` when `return_timestamp`, else `value` alone.
- `timestamp_to_datetime` must pass `tz=timezone.utc`; `get_timestamp` must be the sole clock read so tests can override it.
- `TimestampSigner.validate(signed_value, max_age=None)` forwards `max_age` to `unsign` and returns `False` on any `BadSignature`, expiry included.

```python
from itsdangerous.signer import Signer

signer = Signer("secret-key", salt=b"unsubscribe")
token = signer.sign("user=42")          # b"user=42.<base64sig>"
assert signer.validate(token)
assert signer.unsign(token) == b"user=42"
assert not signer.validate(b"user=43.badsig")

rotated = Signer(["old-key", "new-key"])
assert rotated.unsign(Signer("old-key").sign("v")) == b"v"
```

### Node: Secret key rotation and fallback signers

## Functional constraints

- Normalize `secret_key`: `str`/`bytes` becomes a one-element `list[bytes]`; other iterables map element-wise through byte coercion. Expose `secret_key` as a read-only alias for `secret_keys[-1]`.
- Sign and derive from the last key only; `derive_key()` defaults to it, `derive_key(k)` accepts an override.
- Verify by iterating `reversed(secret_keys)` and returning `True` on the first match. Decode the signature once, before the loop: if the decode raises, return `False` straight away, so no key is consulted and `unsign` raises the usual `BadSignature` with `payload` set.
- Do not validate emptiness at construction. Only `sign`/`get_signature`, `derive_key()` with no argument, and the `secret_key` property raise `IndexError`; `verify_signature` iterates zero keys and returns `False`, so `unsign` and `validate` degrade to an ordinary non-match rather than raising.
- `iter_unsigners` order: primary signer carrying the full key list, then for each fallback entry in declaration order, one single-key signer per key from oldest to newest. Total = `1 + m*n`.
- Resolve fallback entries: `dict` → serializer's `signer` class with exactly that dict; `(class, kwargs)` tuple → that class with that dict; bare class → that class with the serializer's `signer_kwargs`. Never merge a dict with `signer_kwargs`. Always inject the effective salt.
- `loads` returns the first success; catch only `BadSignature` and re-raise the last one. Let `BadPayload` escape at once. In the timed variant, re-raise `SignatureExpired` without further attempts.
- Keep `default_fallback_signers` empty; copy it with `list()` when the argument is `None`, store an explicit list by reference.
- `NoneAlgorithm.get_signature` yields `b""`, and `sign` still builds `value + sep + signature`, so the separator is simply trailing: the signed value sits intact before it (`b"hello."`) and `unsign` returns it unchanged. Only the signature segment is empty, never the payload; any non-empty signature fails verification.

## Example

```python
import hashlib
from itsdangerous import Serializer

# Sign with the newest key and sha256; still accept sha1 tokens
# and anything signed by the retired "old-key".
s = Serializer(
    ["old-key", "new-key"],
    salt="activate",
    signer_kwargs={"digest_method": hashlib.sha256},
    fallback_signers=[{"digest_method": hashlib.sha1}],
)
token = s.dumps({"uid": 42})
assert s.loads(token) == {"uid": 42}
```

`len(list(s.iter_unsigners()))` is `3` here: one primary plus two fallback signers, one per key.

### Node: Object serialization into signed tokens

## Functional constraints

- Coerce `s` with `want_bytes` at the top of `loads`/`loads_unsafe`; accept `str` and `bytes` equally.
- `dumps` return type is decided once by `is_text_serializer` (probe `serializer.dumps({})` for `str` at construction); decode signed bytes as UTF-8 for text serializers, return bytes otherwise.
- Feed bytes into `sign`/`unsign`; `dump_payload` returns `want_bytes(serializer.dumps(obj, **serializer_kwargs))`.
- Materialize `secret_keys` at construction (bare `str`/`bytes` to a one-element list); signing uses the last key, verification tries all.
- Normalize `salt` to bytes unless it is `None`; `None` defers to the signer's default. Per-call `salt=` overrides the instance salt in both directions.
- `loads` catches only `BadSignature` and re-raises the last one. `BadPayload` propagates immediately.
- `iter_unsigners` yields the configured signer first, then one signer per secret key per fallback; a dict entry replaces `signer_kwargs`, a tuple supplies class and kwargs, a bare class reuses `signer_kwargs`.
- `load_payload` wraps every exception from `serializer.loads` in `BadPayload` with `original_error` and chaining; pass a decoded `str` only to a textual serializer.
- `loads_unsafe` never propagates `BadSignature`: on `BadSignature` it returns `(False, load_payload(e.payload))` when the attached payload loads, else `(False, None)`. A `BadPayload` raised by the initial `loads` attempt after the signature verified is **propagated**, not caught; the `(False, None)` fallback covers only `load_payload` failing on `BadSignature.payload`.
- `serializer_kwargs` reach `dumps` only. `fallback_signers=None` copies the class default; an explicit list is stored as given.
- `dump`/`load` delegate to `dumps`/`loads` on the handle, so the handle type must match the return type.

## Example

```python
from io import StringIO
from itsdangerous.serializer import Serializer

s = Serializer("secret-key", salt="ctx")
token = s.dumps({"id": 42})            # str, json default
assert s.loads(token) == {"id": 42}
assert s.loads_unsafe(token[:-1]) == (False, {"id": 42})

buf = StringIO(); s.dump({"id": 42}, buf); buf.seek(0)
assert s.load(buf) == {"id": 42}
```

### Node: Timestamped signing and token expiration

1. `sign`: bytes(value) + sep + base64(int_to_bytes(get_timestamp())) + sep + signature over the prefix — the HMAC must cover the timestamp field, and output is always `bytes`.
2. `get_timestamp` returns integer epoch seconds; `timestamp_to_datetime` must return an aware UTC datetime, never naive.
3. `unsign` verifies the signature first but defers `BadSignature` as `sig_error`, computing `result = e.payload or b""`; before any split, `sep not in result` raises the stored `sig_error` if present, else `BadTimeSignature("timestamp missing", payload=result)`.
4. Split with `rsplit(sep, 1)`; decode timestamp with base64 then 8-byte big-endian integer, swallowing all decode exceptions into a `None` timestamp.
5. Signature failed: raise `BadTimeSignature(str(sig_error), payload=value, date_signed=<datetime or None>)`; if the decoded integer cannot become a datetime, raise `BadTimeSignature("Malformed timestamp", payload=value)`.
6. Signature valid but timestamp `None` → `BadTimeSignature("Malformed timestamp", payload=value)`.
7. With `max_age`: raise `SignatureExpired(f"Signature age {age} > {max_age} seconds")` when strictly older, and `SignatureExpired(f"Signature age {age} < 0 seconds")` when the age is negative; equality passes; both carry `payload` (timestamp stripped) and `date_signed`.
8. `return_timestamp=True` returns `(value, datetime)`; `validate` returns `False` on any `BadSignature`, including expiry.
9. `TimedSerializer` uses `TimestampSigner` by default; `loads(s, max_age, return_timestamp, salt)` must re-raise `SignatureExpired` without trying further keys, keep the last `BadSignature` for the final raise, and deserialize only after the age check passes. A positional salt landing in `max_age` must not be treated as an age: the `age > max_age` comparison raises `TypeError` for str/bytes claims on any token whose signature verifies.
10. `loads_unsafe` returns `(True, obj)` on success and `(False, load_payload(e.payload))` on any `BadSignature` — `(False, None)` if payload is absent or unloadable; it must not raise on expiry.

```python
from itsdangerous import TimedSerializer
from itsdangerous.exc import SignatureExpired

s = TimedSerializer("secret-key")
token = s.dumps({"uid": 42})                    # str, has a timestamp segment
value, signed_at = s.loads(token, max_age=60, return_timestamp=True)

try:
    s.loads(token, max_age=-1)                  # any age exceeds -1
except SignatureExpired as e:
    print(e.date_signed, e.payload)             # aware UTC datetime, b'{"uid": 42}'

print(s.loads_unsafe(token, max_age=-1))        # (False, {'uid': 42})
```

### Node: Failure inspection and lenient loading

## Constraints

- `BadData` subclasses `Exception`, accepts one message, passes it to `super().__init__`, stores it as `.message`, and `__str__` returns it unchanged. `str(e)` must equal `e.message`.
- Hierarchy: `BadSignature(BadData)`; `BadTimeSignature(BadSignature)`; `SignatureExpired(BadTimeSignature)`; `BadHeader(BadSignature)`; `BadPayload(BadData)`. `BadPayload` must not be a `BadSignature` — rotation and unsafe-load branching rely on it.
- Optional attributes default to `None`: `payload` (`BadSignature`), `date_signed` (`BadTimeSignature`), `header` and `original_error` (`BadHeader`), `original_error` (`BadPayload`). Each constructor forwards to its parent, so `payload` survives on every timed error.
- `date_signed`, when set, is timezone-aware. Leave it `None` for missing timestamps, for bytes that never decode to an integer, and for a valid integer outside the representable datetime range.
- Reserve `"Malformed timestamp"` for timestamp bytes that do not decode to an integer. An integer that is merely out of datetime range is not malformed; the token still verifies and the resulting error carries `payload` with `date_signed is None`.
- Raise `SignatureExpired` for age greater than `max_age` **and** for negative age; include payload and `date_signed`, which may legitimately be `None`.
- In `loads`, a successful signature followed by a deserialization failure raises `BadPayload` with the original exception attached, and must not be caught by the signer-rotation loop. `SignatureExpired` must also escape the loop without trying fallback keys.
- `loads_unsafe` never raises for signature problems: `(True, obj)`, `(False, obj)`, `(False, None)` — the last also covering a `BadSignature` whose payload fails to re-deserialize. It must first attempt the strict load, then re-deserialize `BadSignature.payload` when present. A `BadPayload` under a valid signature is not a signature problem and propagates.
- Bad base64/zlib data inside URL-safe loading becomes `BadPayload` with `original_error` set; a bare `BadData` only comes from calling `base64_decode` directly.
- File variants delegate to the string variants after reading.

```python
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

s = URLSafeTimedSerializer("secret", salt="activate")
token = s.dumps({"uid": 7})

ok, value = s.loads_unsafe(token, max_age=60)
assert ok is True and value == {"uid": 7}

ok, value = s.loads_unsafe(token[:-1], max_age=60)   # tampered signature
assert ok is False and value == {"uid": 7}           # payload still readable

try:
    s.loads(token, max_age=-1)
except SignatureExpired as e:
    assert e.date_signed is not None and s.load_payload(e.payload) == {"uid": 7}
```
