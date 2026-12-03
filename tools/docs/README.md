# Documentation website

A static bilingual site built from the repository's two READMEs, two complete
user guides, SVG diagrams and public example configurations. No application
backend, external fonts or JavaScript framework is required.

## Build and preview

From the repository root, with Python 3.11+:

```bash
python -m pip install -r tools/docs/requirements.txt
python tools/docs/build.py --output /tmp/programgen-docs
python tools/docs/check.py --site /tmp/programgen-docs
python -m http.server 8000 --bind 127.0.0.1 --directory /tmp/programgen-docs
```

Choose an empty output directory outside the checkout for each build. The routes
are `/`, `/zh/`, `/guide/` and `/zh/guide/`. A single expandable Documentation menu
lists all main chapters on every page. The guide has a two-column layout: a
hierarchical chapter sidebar and the complete article. Mobile screens use the same
full contents list; the expandable navigation also works without JavaScript. Both guides declare matching stable
section identifiers; language switching follows the current reading section. Edit Markdown for content,
`build.py` for templates, `locales.json` for translated interface text, `theme.css`
for layout, `home.py`, `home.json` and `home.css` for the landing page, `theme.js` for the persisted light/dark/system preference, and `site.js` for other interactions.
The default theme is light, including on dark-mode systems. The theme bootstrap runs before
the stylesheet to avoid flashing the wrong saved theme. The controls use the same Lucide
Sun, Moon and Airplay icons as Lego-RL; their license is shipped in `assets/LICENSE-lucide`.
The builder creates `assets/programgen-starter.zip` from `tools/build_starter.py`;
its templates, inputs, image recipe and tested constraints are hashed in build-info.json.
Its bilingual README templates live in `locales.json`, independently of guide chapters.
The ZIP contains no wheel or credentials and is not part of the public quickstart.
The builder copies the two configuration files and small candidate input directly
from their repository sources. It also writes redirects for previous guide URLs.

## Maintain content and run browser checks

Each guide heading declares a stable identifier, for example:

```markdown
<!-- section:quality-and-verification -->
## Quality and verification
```

Keep identifiers when translating, renaming or moving headings. Landing-page
sections are selected by their identifiers, not their positions. New guide sections
need matching identifiers in both languages. Existing translated anchors are
normalized to the stable website anchors. Retired heading links resolve through
`legacy_anchors` in `locales.json` to the closest retained section.

Quality requirements and default budget blocks are derived from policy constants,
model defaults and the two public TOML presets. The opening advantages and extension summary each share one
translated template across READMEs and guides; the extension table is shared by both
guides. The number of Reverse dummy controls is read from its source declaration.
The build manifest also records hashes of the source files used for these values. Local starter instructions follow
the version in `pyproject.toml`. Update translated templates
in `locales.json`, then regenerate and check the Markdown blocks:

```bash
python tools/docs/check.py --write
python tools/docs/check.py
```

The checker validates complete generated blocks, so swapping a pass-rate and a
coverage percentage is an error even if both numbers still appear elsewhere.
The checker compares installation and first-generation commands across both
READMEs and guides. Model setup follows the public configurations, and all four
documents share the same success-output example. Review other prose and advanced
examples manually for clarity and accuracy.

The README header centers the existing ProgramGen logo, title, slogan and navigation.
Both READMEs, the website header and favicon share `docs/assets/mark.svg`, the
Twin modules design in rust and blue. `favicon.png` (64 px) and `apple-touch-icon.png` in the same
folder are renderings of that mark for browsers that do not use SVG icons; regenerate them
when the mark changes. On a login-protected build every file,
icons included, is behind the login, so some browsers show a placeholder letter in the tab
until the site is public. Keep `_routes.json` without exclusions: an excluded route also
matches its trailing-slash form, which Pages answers with the site's `index.html`, outside
the login. The landing pages' browser-tab title is just "ProgramGen".
The README overview uses a `<picture>` with desktop and mobile SVGs in both
languages. The mobile SVGs mirror the home page figure in `home.py`, `home.css`
and `home.json`. Update the mobile SVGs when the figure changes. The website
diagram viewer uses the desktop fallback. The checker validates raw HTML
image paths as well as Markdown links. Website logo URLs include its content hash so
browsers refresh the image when the shared asset changes.
Keep the `project-intro` block around the descriptive paragraph of the READMEs.

The landing page is laid out by `home.py`, with its own bilingual copy in `home.json`
and its styles in `home.css`, which only the two landing pages load. Its sections are
the hero with a figure of both modes, Why ProgramGen, the mode choice, certification,
the quickstart, next steps and the citation. The four advantages, the three rows of the mode table,
the first command, the success output and the example tasks are read from the READMEs
and `docs/previews.json`; the minimum requirements are read from the policy code.
The BibTeX entry and the paper link come from the citation section of the READMEs.
The landing page does not name related benchmarks. The accent colour is the rust of
the LegoX mark (`#B3431F`) on white and neutral greys; Forward uses blue.

The Lego-RL introduction and training links share translated blocks across the
READMEs and guides. Keep its compact logo card at the end of the ProgramGen
overview, after both modes; the later training section uses a small inline logo.
The card uses the site's accent colour. Its logo in `docs/assets/legorl_emblem.png` is the original
[Lego-RL asset](https://github.com/LegoX/Lego-RL/blob/main/img/legorl_emblem.png).
The site serves this copy locally and records its hash in the build manifest.
The renderer preserves its small README display size without enabling arbitrary HTML.

The confirmed slogan and its translation live in `locales.json`. The same command
regenerates the slogan blocks in both READMEs and guides; page descriptions and
footers read the same values. The checker also checks the English package description.
Keep the public package metadata synchronized when changing the slogan.

`docs/previews.json` holds bilingual task goals, source commits, core output trees
and recorded checks. Files live under `docs/previews/<mode>/`, with hashes checked
before rendering and downloading. The Reverse `instruction.md` is the shared
export template and must exactly match `src/artifacts/formats.py`;
`certified-instruction.md` preserves the instruction associated with the recorded
checks. Forward retains its original instruction. Example `task.toml` files
describe the recorded tasks, not a complete runnable task download.
The landing page shows each task example inside its mode panel. Each preview links to its
instruction or verification record; deep links open the corresponding details and
preserve that target when switching languages. File viewers keep bounded scrolling
and identical download bytes. The same regeneration command updates README tables and guide
sections. Internal provenance retains the generating version, certification date,
policy and certificate digest; these versions are not release labels in the UI.
Replace recorded checks only with reviewed output evidence. Keep the shared
`reverse-contract` block consistent across READMEs, guides and landing pages.

Diagram viewers preserve readable label sizes inside a scrollable panel. Ordinary
text, navigation, captions and code use a minimum 16 px font; guide prose is 17 px.
Guide paragraphs use a narrower reading measure than code and tables. The mobile
directory shows the current chapter. Instructions have a local contents list and an
optional full-height view; their original downloads remain unchanged. The hero
heading is the slogan, which is the paper title without its "ProgramGen:" prefix, on two
lines on wide screens, broken before "for Long-Horizon" as in the paper; it flows on small ones. The page metadata uses "ProgramGen" and the
same title.

Install the optional development dependencies for real-browser regression:

```bash
python -m pip install -e '.[dev,docs-test]'
python -m playwright install chromium
PROGRAMGEN_DOCS_BROWSER=1 python -m pytest -q tests/test_docs_browser.py
```

These tests use a local static server and do not need Cloudflare or model
credentials. They cover responsive pages, cross-language search, code copy, mobile navigation,
old links, language switching after scrolling, instruction contents, full-height
reading and section-link copying. Standard documentation
unit checks live in `tests/test_docs.py`.

## Deploy to Cloudflare Pages

The current site uses the `programgen-public-docs` Pages project. Build the desired
Git commit, check the output, then upload that exact directory with Wrangler:

```bash
python tools/docs/build.py --output /tmp/programgen-docs-release
python tools/docs/check.py --site /tmp/programgen-docs-release
npx wrangler pages deploy /tmp/programgen-docs-release --project-name programgen-public-docs --branch main
```

The production command above builds a public site with a four-page sitemap.
Both languages have canonical and alternate-language links. `build-info.json`
records source hashes for deployment checks. Set Cloudflare credentials through
environment variables.

For deployments that require login, `--require-login` packages `auth-worker.js`
as an all-routes Pages worker. Set `PROGRAMGEN_DOCS_AUTH_SHA256` in the target
Pages environment to the SHA-256 hex digest of the UTF-8 `username:password`
credential. Missing bindings fail closed. Protected builds declare
`noindex,nofollow` and disallow indexing in `robots.txt`.
