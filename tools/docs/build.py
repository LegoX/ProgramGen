#!/usr/bin/env python3
"""Build bilingual landing pages and guides directly from repository Markdown."""
from __future__ import annotations

import argparse
import hashlib
import html
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import xml.etree.ElementTree as ET
from urllib.parse import quote, unquote, urlsplit

from markdown_it import MarkdownIt
try:
    from .facts import generated_errors, facts as policy_facts
    from . import home
    from .previews import load as load_previews, cards as preview_cards, web as preview_web, PREVIEW_FILES
except ImportError:
    from facts import generated_errors, facts as policy_facts
    import home
    from previews import load as load_previews, cards as preview_cards, web as preview_web, PREVIEW_FILES

REPO_URL = "https://github.com/LegoX/ProgramGen"
LANGUAGES = json.loads((Path(__file__).parent / "locales.json").read_text())


def escape(value):
    return html.escape(str(value), quote=True)


def slugify(value):
    value = re.sub(r"[^\w\-\s]", "", value.lower())
    return re.sub(r"\s", "-", value).strip("-") or "section"


def strip_markers(text):
    # Markdown keeps these legacy anchors; the website uses stable section IDs.
    text = re.sub(r'(?m)^<a id="(?:task-previews|\u4efb\u52a1\u6210\u54c1\u9884\u89c8)"></a>\n?', '', text)
    return re.sub(r"(?m)^<!-- (?:section:[a-z0-9-]+|generated:[a-z0-9-]+|endgenerated:[a-z0-9-]+) -->\n?", "", text)


def sections(text):
    pattern = re.compile(r"(?m)^<!-- section:([a-z0-9-]+) -->\n## ([^\n]+)\n")
    found = list(pattern.finditer(text))
    result = {}
    for index, match in enumerate(found):
        key, title = match.group(1, 2)
        if key in result:
            raise ValueError("duplicate section identifier: " + key)
        end = found[index + 1].start() if index + 1 < len(found) else len(text)
        result[key] = (title, text[match.end():end].strip())
    return text[:found[0].start()] if found else text, result


def declared_anchors(text):
    aliases, counts = {}, {}
    for match in re.finditer(r"(?m)^<!-- section:([a-z0-9-]+) -->\n#{2,4} ([^\n]+)$", text):
        key, title = match.group(1, 2)
        base = slugify(title.replace("`", ""))
        count = counts.get(base, 0)
        counts[base] = count + 1
        aliases[base + (f"-{count}" if count else "")] = key
    return aliases


def guide_sections(repo, language):
    _, result = sections((repo / LANGUAGES[language]["guide"]).read_text())
    return {key: value for key, value in result.items() if key != "contents"}


def anchors(text):
    used, result = {}, []
    tokens = MarkdownIt("commonmark").parse(strip_markers(text))
    for index, token in enumerate(tokens):
        if token.type != "heading_open":
            continue
        label = tokens[index + 1].content.replace("`", "")
        base = slugify(label)
        count = used.get(base, 0)
        used[base] = count + 1
        result.append((int(token.tag[1:]), label, base + (f"-{count}" if count else "")))
    return result


def render_markdown(md, text, source, mapping, repo):
    # READMEs use a responsive picture on GitHub. The site's diagram viewer
    # uses its desktop fallback, without enabling arbitrary Markdown HTML.
    text = re.sub(r'<picture>\s*<source media="\(max-width: 600px\)" srcset="docs/assets/programgen-overview[^"<>]*">\s*<img src="(docs/assets/programgen-overview[^"<>]*)" alt="([^"<>]*)" width="880">\s*</picture>',
                  lambda match: f'![{match[2]}]({match[1]})', text)
    # Preserve the GitHub logo size without enabling arbitrary Markdown HTML.
    for path in ('docs/assets/legorl_emblem.png', 'assets/legorl_emblem.png'):
        text = text.replace(f'<img src="{path}" alt="Lego-RL" width="32">', f'![Lego-RL]({path})')
        text = text.replace(f'<img src="{path}" alt="Lego-RL" width="48">', f'![Lego-RL]({path} "Lego-RL")')
    tokens, used, headings = md.parse(strip_markers(text)), {}, []
    aliases = declared_anchors(source.read_text())
    parent = None
    for index, token in enumerate(tokens):
        if token.type == "heading_open":
            label = tokens[index + 1].content.replace("`", "")
            base = slugify(label)
            count = used.get(base, 0)
            used[base] = count + 1
            native_id = base + (f"-{count}" if count else "")
            ident = aliases.get(native_id, native_id)
            token.attrSet("id", ident)
            if token.tag == "h2":
                parent = ident
            headings.append({"level": int(token.tag[1:]), "title": label, "id": ident, "parent": parent})
        for child in token.children or []:
            if child.type not in {"link_open", "image"}:
                continue
            key = "src" if child.type == "image" else "href"
            href = child.attrGet(key) or ""
            if href == "https://programgen-public-docs.pages.dev/assets/programgen-starter.zip":
                child.attrSet(key, "/assets/programgen-starter.zip")
                continue
            parsed = urlsplit(href)
            if parsed.scheme or parsed.netloc:
                continue
            if not parsed.path:
                fragment = unquote(parsed.fragment)
                if fragment in aliases:
                    child.attrSet(key, "#" + aliases[fragment])
                continue
            target = (source.parent / unquote(parsed.path)).resolve()
            if child.type == 'image' and target == (repo / 'docs/assets/legorl_emblem.png').resolve():
                is_card = child.attrGet('title') == 'Lego-RL'
                child.attrSet('class', 'lego-rl-logo')
                child.attrSet('width', '48' if is_card else '32')
                child.attrSet('height', '48' if is_card else '32')
                child.attrSet('loading', 'lazy')
                if is_card and index and tokens[index - 1].type == 'paragraph_open':
                    tokens[index - 1].attrSet('class', 'related-project')
            fragment_key = unquote(parsed.fragment)
            if target.suffix == ".md" and target.is_file():
                fragment_key = declared_anchors(target.read_text()).get(fragment_key, fragment_key)
            fragment = "#" + fragment_key if fragment_key else ""
            if target in mapping:
                child.attrSet(key, mapping[target] + fragment)
                if target.suffix in {".toml", ".jsonl"}:
                    child.attrSet("download", target.name)
            else:
                try:
                    relative = target.relative_to(repo)
                except ValueError:
                    continue
                child.attrSet(key, REPO_URL + "/blob/main/" + relative.as_posix() + fragment)
    rendered = md.renderer.render(tokens, md.options, {})
    rendered = re.sub(r'<p class="related-project">(<a [^>]+><img [^>]+></a>)\s*(.*?)</p>',
                      r'<aside class="related-project" aria-label="Lego-RL">\1<p>\2</p></aside>',
                      rendered, flags=re.S)
    labels = LANGUAGES['zh-CN' if source.name in {'README.zh-CN.md', 'zh-CN.md'} else 'en']
    def diagram(match):
        image = match.group(1)
        src = re.search(r'src="([^"]+)"', image)
        path = next((path for path, url in mapping.items() if src and url == src.group(1) and path.suffix == '.svg'), None)
        if path is None:
            return match.group(0)
        svg = ET.parse(path).getroot()
        sizes = [float(node.attrib['font-size']) for node in svg.iter() if 'font-size' in node.attrib]
        width = float(svg.attrib['viewBox'].split()[2])
        # Keep labels readable rather than shrinking the entire diagram to a phone.
        width = round(width * max(1, 16 / min(sizes))) if sizes else round(width)
        image = image.replace('<img ', f'<img style="width:{width}px;max-width:none" ')
        return (f'<details class="diagram-panel"><summary>{escape(labels["diagram_open"])}</summary>'
                f'<p>{escape(labels["diagram_hint"])}</p><div class="diagram-scroll" tabindex="0">{image}</div></details>')
    rendered = re.sub(r'<p>(<img [^>]+>)</p>', diagram, rendered)
    return rendered.replace("<table>", '<div class="table-wrap"><table>').replace("</table>", "</table></div>"), headings


def first_command(md, text):
    return next(t.content for t in md.parse(text) if t.type == "fence" and t.content.startswith("programgen create"))


def landing(md, repo, language, mapping, guide):
    labels = LANGUAGES[language]
    _, blocks = sections((repo / labels["readme"]).read_text())
    title = md.renderInline(labels['slogan'])
    if labels.get("hero_split"):
        title = "".join(f'<span class="slogan-line">{piece}</span>' for piece in re.split(labels["hero_split"], title) if piece)
    for phrase in labels.get('hero_keep', []):
        title = title.replace(escape(phrase), '<span class="keep-phrase">' + escape(phrase) + '</span>')
    quickstart = blocks["quickstart"][1]
    success = re.search(r'<!-- generated:success-output -->\n```json\n(.*?)\n```', quickstart, re.S)
    cases = {case["mode"]: case for case in load_previews(repo)["cases"]}
    advantages = [(name.rstrip(".。"), body) for name, body in
                  re.findall(r'(?m)^- \*\*(.+?)\*\* ?(.+)$', blocks["why-programgen"][1].split("<!-- endgenerated:advantages -->")[0])]
    table = {cells[0].strip(): cells[1:] for line in blocks["two-task-modes"][1].splitlines()
             if line.startswith("|") and (cells := line.strip().strip("|").split("|"))}
    mode_rows = {mode: [(labels[key], md.renderInline(table[labels[key]][column].strip()))
                        for key in ("mode_goal_row", "mode_context_row", "mode_input_row")]
                 for column, mode in enumerate(("reverse", "forward"))}
    bibtex = re.search(r'```bibtex\n(.*?)\n```', blocks["citation"][1], re.S).group(1)
    paper_url = re.search(r'(?m)^\s*url=\{(https://[^}]+)\}', bibtex).group(1)
    return home.render(language, labels, title, policy_facts(repo), cases,
                       first_command(md, quickstart), json.loads(success.group(1)), advantages, mode_rows,
                       bibtex, paper_url)


def shell(body, headings, language, is_guide, search, switches, anchor_aliases, require_login=False, mark_url='/assets/mark.svg', icon_url='/assets/favicon.png'):
    labels = LANGUAGES[language]
    other = LANGUAGES[labels["other"]]
    language_url = other["url"] if is_guide else other["home"]
    chapters = [h for h in headings if h['level'] == 2]
    nav, directory = '', ''
    for index, chapter in enumerate(chapters, 1):
        ident, title = escape(chapter['id']), escape(chapter['title'])
        children = ''.join(f'<a class="subsection level-{h["level"]}" href="#{escape(h["id"])}" data-reading-link="{escape(h["id"])}">{escape(h["title"])}</a>'
                           for h in headings if h['parent'] == chapter['id'] and h['level'] > 2)
        nav += f'<details class="chapter-group" data-chapter="{ident}" {"open" if index == 1 else ""}><summary><span class="chapter-number">{index:02}</span><a href="#{ident}" data-section-link="{ident}">{title}</a></summary><div class="chapter-children">{children}</div></details>'
        description = escape(labels['chapter_summaries'].get(chapter['id'], ''))
        directory += f'<a class="directory-entry" data-directory-chapter="{ident}" href="{labels["url"]}#{ident}"><span class="chapter-number">{index:02}</span><span><strong>{title}</strong><span class="directory-description">{description}</span></span></a>'
    menu = f'<details class="docs-menu"><summary data-menu-toggle aria-controls="documentation-directory"><span class="directory-label">{labels["directory_label"]}</span><span class="current-chapter" data-current-chapter hidden></span><span class="menu-chevron" aria-hidden="true">⌄</span></summary><div class="directory-panel" id="documentation-directory"><div class="directory-heading"><strong>{labels["guide_title"]}</strong><a href="{labels["url"]}">{labels["read_from_start"]} →</a></div><nav aria-label="{labels["directory_label"]}">{directory}</nav></div></details>'
    # Lucide icons, as used by Lego-RL; see assets/LICENSE-lucide.
    theme_icons = {'light': '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="currentColor" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="lucide lucide-sun size-full" aria-hidden="true"><circle cx="12" cy="12" r="4"></circle><path d="M12 2v2"></path><path d="M12 20v2"></path><path d="m4.93 4.93 1.41 1.41"></path><path d="m17.66 17.66 1.41 1.41"></path><path d="M2 12h2"></path><path d="M20 12h2"></path><path d="m6.34 17.66-1.41 1.41"></path><path d="m19.07 4.93-1.41 1.41"></path></svg>', 'dark': '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="currentColor" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="lucide lucide-moon size-full" aria-hidden="true"><path d="M20.985 12.486a9 9 0 1 1-9.473-9.472c.405-.022.617.46.402.803a6 6 0 0 0 8.268 8.268c.344-.215.825-.004.803.401"></path></svg>', 'system': '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="currentColor" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="lucide lucide-airplay size-full" aria-hidden="true"><path d="M5 17H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2h-1"></path><path d="m12 15 5 6H7Z"></path></svg>'}
    theme_switch = '<div class="theme-switch" role="group" aria-label="' + escape(labels["theme_label"]) + '" hidden>' + "".join(
        f'<button type="button" data-theme-option="{value}" aria-label="{escape(labels["themes"][value])}" title="{escape(labels["themes"][value])}" aria-pressed="{str(value == "light").lower()}">{icon}</button>'
        for value, icon in theme_icons.items()) + '</div>'
    description = escape(labels["slogan"] + ('。' if language == 'zh-CN' else '. ') + labels["description"])
    anchor_aliases = {**labels.get("legacy_anchors", {}), **anchor_aliases}
    payload = json.dumps({"search": search, "switches": switches, "aliases": anchor_aliases, "search_aliases": labels['search_aliases'], "labels": {key: labels[key] for key in ("copy", "copied", "select", "no_results", "copy_link", "expand_instruction", "collapse_instruction")}}, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    title = labels["guide_title"] + " · ProgramGen" if is_guide else "ProgramGen"
    canonical = 'https://programgen-public-docs.pages.dev' + (labels['url'] if is_guide else labels['home'])
    alternates = ''.join(f'<link rel="alternate" hreflang="{lang}" href="https://programgen-public-docs.pages.dev{item["url"] if is_guide else item["home"]}">'
                         for lang, item in LANGUAGES.items())
    indexing = '<meta name="robots" content="noindex,nofollow">' if require_login else ''
    content = f'<div class="docs-layout"><aside class="sidebar" id="sidebar" aria-label="{labels["directory_label"]}"><p class="sidebar-title">{labels["guide_title"]}</p><nav>{nav}</nav><a class="sidebar-home" href="{labels["home"]}">← ProgramGen</a></aside><main id="main-content" class="prose guide"><h1>{labels["guide_title"]}</h1><p class="guide-intro">{labels["guide_intro"]}</p>{body}</main></div>' if is_guide else body
    return f'''<!doctype html>
<html lang="{language}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>{escape(title)}</title><meta name="description" content="{description}"><meta property="og:title" content="ProgramGen · {escape(labels['slogan'])}"><meta property="og:description" content="{description}"><link rel="canonical" href="{canonical}">{alternates}{indexing}<meta name="theme-color" content="#ffffff"><script src="/assets/theme.js"></script><link rel="icon" href="{escape(icon_url)}" type="image/png" sizes="64x64"><link rel="icon" href="{escape(mark_url)}" type="image/svg+xml"><link rel="apple-touch-icon" href="{escape(mark_url.replace('mark.svg', 'apple-touch-icon.png'))}"><link rel="stylesheet" href="/assets/theme.css">{'' if is_guide else '<link rel="stylesheet" href="/assets/home.css">'}<script src="/assets/site.js" defer></script></head>
<body class="{'guide-page' if is_guide else 'home-page'}"><a class="skip" href="#main-content">{labels['skip']}</a>
<header class="site-header"><a class="brand" href="{labels['home']}"><img class="brand-mark" src="{escape(mark_url)}" width="36" height="36" alt="">ProgramGen</a>{menu}<div class="header-tools"><button class="search-button" data-search aria-label="{labels['search']}"><span>{labels['search']}</span><kbd>⌘ K</kbd></button><a class="language-switch" href="{language_url}" data-language-link lang="{labels['other']}">{labels['language']}</a><a class="github-link" href="{REPO_URL}">GitHub ↗</a></div>{theme_switch}</header>
<button class="scrim" data-scrim aria-label="{labels['close_menu']}" tabindex="-1"></button>{content}
<footer class="site-footer"><a class="brand" href="{labels['home']}">ProgramGen</a><span>{escape(labels['slogan'])}</span><a href="{REPO_URL}">GitHub ↗</a></footer>
<dialog class="search-dialog" id="search-dialog" aria-label="{labels['search']}"><form method="dialog" class="search-top"><input type="search" aria-label="{labels['search']}" placeholder="{labels['placeholder']}" autocomplete="off"><button aria-label="{labels['close_search']}">Esc</button></form><div class="search-results" data-results></div></dialog><script id="site-data" type="application/json">{payload}</script></body></html>'''


def build(repo, output, require_login=False):
    repo, output = repo.resolve(), output.resolve()
    errors = generated_errors(repo)
    if errors:
        raise ValueError("documentation facts are stale: " + "; ".join(errors))
    if output == repo or repo in output.parents or output in repo.parents:
        raise ValueError("choose an output directory outside the source checkout")
    output.mkdir(parents=True, exist_ok=True)
    # Rebuild only known generated files; never mix an old site into new output.
    if any(output.iterdir()):
        raise ValueError("output must be empty; use a fresh build directory")
    assets = output / "assets"
    assets.mkdir()
    tools = Path(__file__).resolve().parent
    for name in ("theme.css", "home.css", "site.js", "theme.js", "LICENSE-lucide"):
        shutil.copy2(tools / name, assets / name)
    for name in ("reverse.toml", "forward.toml"):
        shutil.copy2(repo / "configs" / name, assets / name)
    shutil.copy2(repo / 'LICENSE', assets / 'LICENSE')
    if (repo / 'docs/previews.json').exists():
        shutil.copy2(repo / 'docs/previews.json', assets / 'previews.json')
    snapshots = load_previews(repo)
    preview_files = [repo / 'docs' / case[field] for case in (snapshots or {}).get('cases', [])
                     for field in PREVIEW_FILES if field in case]
    for path in preview_files:
        destination = assets / path.relative_to(repo / 'docs')
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, destination)
    shutil.copy2(repo / "examples/candidate.jsonl", assets / "candidate.jsonl")
    runpy.run_path(str(repo / "tools/build_starter.py"))["build_starter"](repo, assets / "programgen-starter.zip")
    figures = sorted(path for path in (repo / 'docs/assets').iterdir() if path.suffix in {'.svg', '.png'})
    for figure in figures:
        shutil.copy2(figure, assets / figure.name)
    mapping = {}
    for labels in LANGUAGES.values():
        mapping[(repo / labels["readme"]).resolve()] = labels["home"]
        mapping[(repo / labels["guide"]).resolve()] = labels["url"]
    for path in figures + list((repo / "configs").glob("*.toml")) + [repo / "examples/candidate.jsonl"]:
        mapping[path.resolve()] = "/assets/" + path.name
    mapping.update({path.resolve(): '/assets/' + path.relative_to(repo / 'docs').as_posix() for path in preview_files})
    mapping[(repo / 'LICENSE').resolve()] = '/assets/LICENSE'
    md = MarkdownIt("commonmark", {"html": False}).enable("table")
    mark_url = '/assets/mark.svg?v=' + hashlib.sha256((repo / 'docs/assets/mark.svg').read_bytes()).hexdigest()[:12]
    icon_url = mark_url.replace('mark.svg', 'favicon.png')
    guides = {language: guide_sections(repo, language) for language in LANGUAGES}
    if len(guides["en"]) != len(guides["zh-CN"]):
        raise ValueError("both guides must have matching top-level sections")
    pages = []
    for language, labels in LANGUAGES.items():
        guide = guides[language]
        text = "\n\n".join("## " + title + "\n\n" + body for title, body in guide.values())
        rendered, headings = render_markdown(md, text, repo / labels["guide"], mapping, repo)
        if snapshots and snapshots.get('schema_version', 1) >= 2:
            rendered, count = re.subn(r'(<h2 id="task-previews">.*?</h2>).*?(?=<h2 |\Z)',
                lambda match: match.group(1) + preview_web(snapshots, language, repo, md), rendered, count=1, flags=re.S)
            if count != 1:
                raise ValueError('missing stable task preview section')
        search = []
        original = (repo / labels['guide']).read_text()
        entries = list(re.finditer(r'(?m)^<!-- section:([a-z0-9-]+) -->\n#{2,4} ([^\n]+)\n', original))
        for index, entry in enumerate(entries):
            if entry[1] == 'contents':
                continue
            end = entries[index + 1].start() if index + 1 < len(entries) else len(original)
            search.append({'title': entry[2], 'url': labels['url'] + '#' + entry[1],
                           'text': re.sub(r'\[<img [^>]+>\]\([^)]+\)\s*', '',
                                          strip_markers(original[entry.end():end]))})
        own_ids = set(declared_anchors((repo / labels["guide"]).read_text()).values())
        other_ids = set(declared_anchors((repo / LANGUAGES[labels["other"]]["guide"]).read_text()).values())
        if own_ids != other_ids:
            raise ValueError("both guides must declare the same stable identifiers")
        switches = {ident: LANGUAGES[labels["other"]]["url"] + "#" + ident for ident in own_ids}
        for case in (snapshots or {}).get("cases", []):
            for suffix in ("instruction", "verification"):
                ident = case["mode"] + "-" + suffix
                switches[ident] = LANGUAGES[labels["other"]]["url"] + "#" + ident
        for is_guide, route in [(False, labels["home"]), (True, labels["url"])]:
            body = rendered if is_guide else landing(md, repo, language, mapping, guide)
            target = output / route.lstrip("/") / "index.html"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(shell(body, headings, language, is_guide, search, switches,
                                    declared_anchors((repo / labels["guide"]).read_text()), require_login, mark_url, icon_url))
            pages.append(target.relative_to(output).as_posix())
    aliases = {"quickstart": "your-first-task", "configuration": "configuration-and-budgets",
               "budgets": "configuration-and-budgets", "verification": "quality-and-verification",
               "recovery": "outputs-and-recovery", "integration": "use-and-extend-tasks",
               "development": "use-and-extend-tasks", "validation": "quality-and-verification",
               "sources": "understand-programgen"}
    redirects = [f"/{name}{suffix} /guide/#{anchor} 301" for name, anchor in aliases.items() for suffix in ("", ".html")]
    redirects += [f"/quickstart-zh{suffix} /zh/guide/#your-first-task 301" for suffix in ("", ".html")]
    redirects += ["/zh.html /zh/guide/ 301"]
    (output / "_redirects").write_text("\n".join(redirects) + "\n")
    if require_login:
        shutil.copy2(tools / "auth-worker.js", output / "_worker.js")
        (output / "_routes.json").write_text(json.dumps({"version": 1, "include": ["/*"], "exclude": []}) + "\n")
    (output / 'robots.txt').write_text('User-agent: *\nDisallow: /\n' if require_login else
        'User-agent: *\nAllow: /\nSitemap: https://programgen-public-docs.pages.dev/sitemap.xml\n')
    if not require_login:
        urls = ['https://programgen-public-docs.pages.dev' + labels[key]
                for labels in LANGUAGES.values() for key in ('home', 'url')]
        (output / 'sitemap.xml').write_text('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            + ''.join(f'<url><loc>{url}</loc></url>' for url in urls) + '</urlset>\n')
    try:
        revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        revision = "local-source"
    inputs = ["README.md", "README.zh-CN.md", "docs/en.md", "docs/zh-CN.md", "pyproject.toml", "LICENSE"]
    inputs += [path.relative_to(repo).as_posix() for path in (repo / "tools/docs").iterdir() if path.is_file()]
    inputs += [path.relative_to(repo).as_posix() for path in figures]
    inputs += ["configs/reverse.toml", "configs/forward.toml", "examples/candidate.jsonl",
               "tools/build_starter.py", "tools/tested-constraints.txt", "tools/images/Dockerfile", "src/artifacts/harbor.py", "src/artifacts/formats.py"]
    inputs += ["src/verification/policy.py", "src/models.py", "src/modes/reverse/behavior_tests.py"]
    if (repo / "docs/previews.json").exists():
        inputs.append("docs/previews.json")
    inputs += [path.relative_to(repo).as_posix() for path in preview_files]
    manifest = {"schema": "programgen.docs-build.v3", "documentation_commit": revision, "require_login": require_login,
                "source_files": {name: hashlib.sha256((repo / name).read_bytes()).hexdigest() for name in sorted(inputs)}, "pages": pages}
    (output / "build-info.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--require-login", action="store_true", help="Include a Pages worker requiring PROGRAMGEN_DOCS_AUTH_SHA256.")
    args = parser.parse_args()
    result = build(args.source_root, args.output, args.require_login)
    print(json.dumps({"pages": len(result["pages"]), "output": str(args.output.resolve())}))


if __name__ == "__main__":
    main()
