"""Home page layout. Copy lives in home.json; numbers come from the repository."""
from __future__ import annotations

import html
import json
from pathlib import Path
import re

COPY = json.loads((Path(__file__).parent / "home.json").read_text())

# Lucide icons; see assets/LICENSE-lucide.
ICONS = {
    "arrow": '<path d="M5 12h14"/><path d="m12 5 7 7-7 7"/>',
    "check": '<path d="M20 6 9 17l-5-5"/>',
    "x": '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
    "lock": '<rect width="18" height="11" x="3" y="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
    "commit": '<circle cx="12" cy="12" r="3"/><line x1="3" x2="9" y1="12" y2="12"/><line x1="15" x2="21" y1="12" y2="12"/>',
    "repeat": '<path d="m17 2 4 4-4 4"/><path d="M3 11v-1a4 4 0 0 1 4-4h14"/><path d="m7 22-4-4 4-4"/><path d="M21 13v1a4 4 0 0 1-4 4H3"/>',
    "branch": '<line x1="6" x2="6" y1="3" y2="15"/><circle cx="18" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="M18 9a9 9 0 0 1-9 9"/>',
    "verified": '<circle cx="12" cy="12" r="10"/><path d="m9 12 2 2 4-4"/>',
    "refresh": '<path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/><path d="M8 16H3v5"/>',
    "download": '<path d="M12 15V3"/><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m7 10 5 5 5-5"/>',
}


def icon(name):
    return ('<svg class="hp-icon" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
            f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{ICONS[name]}</svg>')


def esc(value):
    return html.escape(str(value), quote=True)


def rich(text):
    """Escape, then show `code` spans."""
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", esc(text))


def items(rows):
    return "<ul>" + "".join(f"<li>{esc(row)}</li>" for row in rows) + "</ul>"


def head(number, copy, title=None):
    intro = f'<p class="hp-intro">{rich(copy["intro"])}</p>' if copy.get("intro") else ''
    return (f'<header class="hp-head"><p class="hp-kicker"><span>{number:02}</span>{esc(copy["kicker"])}</p>'
            f'<h2>{esc(title or copy["title"])}</h2>{intro}</header>')


def highlight(record):
    lines = []
    for key, value in record.items():
        shown = json.dumps(value, ensure_ascii=False)
        kind = "b" if isinstance(value, bool) else "s"
        lines.append(f'  <span class="k">{esc(json.dumps(key))}</span>: <span class="{kind}">{esc(shown)}</span>')
    return "{\n" + ",\n".join(lines) + "\n}"


def render(language, labels, title, facts, cases, command, success, advantages, mode_rows, bibtex, paper_url):
    copy = COPY[language]
    link = lambda key: labels["url"] + "#" + key
    forward, reverse = cases["forward"], cases["reverse"]
    figure = copy["figure"]
    branches = ""
    for mode, short in (("reverse", "rev"), ("forward", "fwd")):
        text = figure[mode]
        branches += f'''<div class="hp-arm {short}" aria-hidden="true"></div>
<article class="hp-card {short}"><header><span class="hp-tag {short}">{mode}</span><b>{esc(text["title"])}</b></header>
<div class="hp-split"><div><p class="hp-label">{esc(figure["gets"])}</p>{items(text["gets"])}</div>
<div class="hp-hidden"><p class="hp-label">{icon("lock")}{esc(figure["hidden"])}</p>{items(text["hidden"])}</div></div></article>'''
    hero = f'''<section class="hp-hero"><div class="hp-wrap">
<h1>{title}</h1>
<p class="hp-lead">{esc(copy["lead"])}</p>
<div class="hp-actions"><a class="hp-btn primary" href="{link("your-first-task")}">{esc(labels["start"])}{icon("arrow")}</a><a class="hp-btn" href="#modes">{esc(copy["cta_how"])}</a><a class="hp-btn" href="{esc(paper_url)}">{esc(copy["cite"]["paper"])}{icon("arrow")}</a></div>
<figure class="hp-plate" aria-label="{esc(figure["aria"])}">
<div class="hp-fork">
<div class="hp-src"><header>{icon("commit")}<b>{esc(figure["repo_title"])}</b><span>{esc(figure["repo_note"])}</span></header>{items(figure["repo_rows"])}</div>
{branches}
</div>
<figcaption>{esc(figure["caption"])}</figcaption>
</figure>
</div></section>'''

    points = "".join(f'<article>{icon(mark)}<h3>{esc(name)}</h3><p>{esc(body)}</p></article>'
                     for mark, (name, body) in zip(("branch", "verified", "lock", "refresh"), advantages))
    why_html = f'''<section class="hp-section hp-why-section" id="why"><div class="hp-wrap">{head(1, copy["why"], labels["why"])}
<div class="hp-why">{points}</div></div></section>'''

    modes = copy["modes"]
    panels = ""
    for mode, case, short in (("reverse", reverse, "rev"), ("forward", forward, "fwd")):
        text = modes[mode]
        meta = text["meta"].format(tests=case["test_count"], categories=case.get("category_count"),
                                   words=f'{case["spec_words"]:,}' if case.get("spec_words") else "")
        # the three rows of the README's mode table, in its own words
        rail = "".join(f'<li><b>{esc(label)}</b><p>{body}</p></li>' for label, body in mode_rows[mode])
        instruction = labels["preview_labels"]["open_template" if case.get("instruction_kind") == "template" else "open_instruction"]
        panels += f'''<article class="hp-mode {short}">
<p class="hp-tag {short}">{mode}</p><h3>{esc(labels["mode_names"][mode])}</h3><p class="hp-mode-line">{esc(text["title"])}</p>
<ol class="hp-rail">{rail}</ol>
<dl class="hp-facts"><div><dt>{esc(modes["graded"])}</dt><dd>{esc(text["graded"])}</dd></div></dl>
<div class="hp-specimen"><p class="hp-specimen-label">{esc(modes["example"])}</p>
<p class="hp-specimen-name"><a href="{link(mode + "-task-example")}">{esc(case["repo"])}</a><span>{esc(meta)}</span></p>
<p class="hp-specimen-links"><a href="{link(mode + "-instruction")}">{esc(instruction)}{icon("arrow")}</a><a href="{link(mode + "-verification")}">{esc(labels["preview_labels"]["open_checks"])}{icon("arrow")}</a></p></div>
</article>'''
    modes_html = f'''<section class="hp-section hp-band" id="modes"><div class="hp-wrap">{head(2, modes, labels["mode_heading"])}
<div class="hp-modes">{panels}</div>
<a class="hp-more" href="{link("choose-a-mode")}">{esc(modes["more"])}{icon("arrow")}</a></div></section>'''

    cert = copy["cert"]
    steps = "".join(f'<li><span class="hp-step-n">{index}</span><b>{esc(name)}</b><p>{rich(body)}</p></li>'
                    for index, (name, body) in enumerate(cert["steps"], 1))
    controls = "".join(f'<article><span class="hp-mark">{icon(mark)}</span><h3>{esc(name)}</h3><p>{esc(body)}</p></article>'
                       for mark, (name, body) in zip(("check", "x", "lock"), cert["controls"]))
    gates = "".join(f'<div class="{short}"><dt class="hp-tag {short}">{mode}</dt>'
                    + "".join(f'<dd>{esc(item.format_map(facts))}</dd>' for item in cert["gates"][mode]) + '</div>'
                    for mode, short in (("reverse", "rev"), ("forward", "fwd")))
    cert_html = f'''<section class="hp-section" id="certification"><div class="hp-wrap">{head(3, cert)}
<ol class="hp-steps">{steps}</ol>
<p class="hp-loop">{icon("repeat")}<span>{esc(cert["loop"])}</span></p>
<div class="hp-controls">{controls}</div>
<div class="hp-gates"><p class="hp-gates-label">{esc(cert["gates_label"])}</p><dl>{gates}</dl></div>
<a class="hp-more" href="{link("quality-and-verification")}">{esc(cert["more"])}{icon("arrow")}</a></div></section>'''

    quick = copy["quick"]
    quick_steps = "".join(f'<li><b>{esc(name)}</b><p>{rich(body)}</p><a href="{link(anchor)}">{esc(label)}{icon("arrow")}</a></li>'
                          for name, body, label, anchor in quick["steps"])
    quick_html = f'''<section class="hp-section hp-band" id="quickstart"><div class="hp-wrap hp-quick">
<div>{head(4, quick)}<ol class="hp-rail numbered">{quick_steps}</ol></div>
<div class="hp-term"><div class="hp-term-bar"><i></i><i></i><i></i><span>{esc(quick["cwd"])}</span></div>
<pre><code class="language-bash">{esc(command.rstrip())}</code></pre>
<div class="hp-term-out"><span class="c"># {esc(quick["printed"])}</span>
{highlight(success)}</div></div>
</div></section>'''

    following = copy["next"]
    cards = "".join(f'<a class="hp-next-item" href="{esc(card.get("url") or link(card["anchor"]))}"><h3>{esc(card["title"])}</h3>'
                    f'<p>{esc(card["text"])}</p><span>{esc(card["link"])}{icon("arrow")}</span></a>' for card in labels["handoff_cards"])
    downloads = "".join(f'<a class="hp-file" download href="/assets/{name}">{icon("download")}<code>{name}</code></a>'
                        for name in ("reverse.toml", "forward.toml", "candidate.jsonl"))
    next_html = f'''<section class="hp-section" id="next"><div class="hp-wrap">{head(5, following)}
<div class="hp-next">{cards}</div>
<div class="hp-resources"><div><p class="hp-resources-label">{esc(following["files"])}</p><div class="hp-file-row">{downloads}</div></div>
<div class="hp-batch"><p><b>{esc(labels["batch"])}</b>{esc(labels["batch_note"])}</p><a class="hp-more" href="{link("batch-generation")}">{esc(labels["batch_link"])}{icon("arrow")}</a></div></div>
</div></section>'''

    cite = copy["cite"]
    cite_html = f'''<section class="hp-section hp-band" id="citation"><div class="hp-wrap">{head(6, cite)}
<div class="hp-term hp-cite"><pre><code class="language-bibtex">{esc(bibtex)}</code></pre></div>
<a class="hp-more" href="{esc(paper_url)}">{esc(cite["paper"])}{icon("arrow")}</a></div></section>'''

    return f'<main id="main-content" class="hp">\n{hero}\n{why_html}\n{modes_html}\n{cert_html}\n{quick_html}\n{next_html}\n{cite_html}\n</main>'
