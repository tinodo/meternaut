#!/usr/bin/env python3
"""Builds the public site of Meternaut (GitHub Pages) from site/ into _site/. Standard library only.

    python tools/build-site.py [--out _site] [--commit <sha>]

site/layout.html is the one template: the header, the navigation and the footer of every page. Its placeholders are $title, $description, $base, $nav, $main_attrs, $content and $built.
A page is a file of site/src/ that starts with lines of `key: value`, then a line `---`, then the HTML that goes inside <main>. The header needs `title` and `description`; `wide: yes` gives
the page the wide column and `base: /path/` sets <base href> (the page 404 needs it, because GitHub serves it at any depth). NAV below lists the pages and their order. The stylesheet of the app,
docs/ui/meternaut-ui.css, is copied to assets/ next to site/assets/site.css, so that the site looks like the product and the tokens exist once.

The build fails (exit 1) when a page breaks a rule, because strangers read a public site and a broken link is read once:
  - one <h1>, headings that never skip a level, a language, a title, a description and the target of the skip link;
  - no script, no style attribute, no event attribute, no frame, no form: a page is a document (AGENTS.md rule 36);
  - every link and every image resolves inside the site, and every #fragment exists; a link to another site is https; nothing is loaded from another site (no font, image or stylesheet);
  - every image has an alt text and every drawing a role and a title, or is hidden from readers of the screen;
  - a table and a block of code can be wider than the screen, so each is a named region that a keyboard can scroll: the build gives every table the role, the tabindex and the name of its caption, and the page gives a block of code
    its own aria-label.
  - the words that the owner threw out of the pages (AGENTS.md rule 43): the dash that marks text written by a model, the filler of marketing, the sentences that only fill space and the sentences that say that nothing changes.
"""
from __future__ import annotations

import argparse
import html
import re
import shutil
import sys
from html.parser import HTMLParser
from pathlib import Path
from string import Template
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
MARKER = ".meternaut-site"
NAV = (("index", "Home"), ("how-it-works", "How it works"), ("features", "What it does"), ("example", "Example"), ("install", "Install"), ("operate", "Operate"), ("security", "Security"),
       ("status", "Status"), ("docs", "Documents"))
OTHER_PAGES = ("404",)
COPIES = {"docs/ui/meternaut-ui.css": "assets/meternaut-ui.css"}
FORBIDDEN_TAGS = {"script": "a script", "iframe": "a frame", "object": "an object", "embed": "an embed", "form": "a form", "input": "an input", "button": "a button", "textarea": "a text area",
                  "select": "a select"}
# Words and sentences that mark text that nobody read: marketing filler and the openers of a model. A plain hyphen and the en dash of a range (07:45–18:30) are fine.
FILLER = re.compile(r"\b(?:seamless(?:ly)?|robust|leverag\w+|powerful|cutting[- ]edge|comprehensive|delve|unlock\w*|empower\w*|game[- ]chang\w+|supercharg\w+|revolutionar\w+|revolutionis\w+|"
                    r"revolutioniz\w+|state[- ]of[- ]the[- ]art|best[- ]in[- ]class|world[- ]class|effortless\w*|streamlin\w+|holistic|synerg\w+|next[- ]generation|turnkey|"
                    r"it is important to note|it's important to note|worth noting|in today's|in the world of|dive into|at the end of the day)\b", re.I)
# The sentences that the owner threw out of the pages of a request (AGENTS.md rule 43, and src/case-functions/tests/test_facts_only.py, which holds the same patterns for the app). A site that says what
# Meternaut holds and whose rights make a change has to say it as a fact, so only the sentences that say that nothing changes are shared; the rest of the rule is about the page of a request.
THROWN_OUT = {
    "says that nothing else changes": r"nothing else (changes|is changed|will change)",
    "says that nothing was changed": r"\bnothing (was|is|has been|will be|has) (changed|approved|recorded|saved|started|sent)\b",
    "says that nothing changes": r"\b(nothing changes|changes nothing|changed nothing|nothing has changed)\b",
    "says that an answer approves nothing": r"\bapproves nothing\b",
    "sets the AI against Meternaut": r"\bwhat the (second )?ai says( you could do)?\.?$",
}
EM_DASH = "\u2014"
TABLE = re.compile(r'<div class="table-wrap">(\s*)<table>(\s*)<caption>')


class Reader(HTMLParser):
    """What the checks need of one page: its ids, its links, the resources it loads, its headings and the text that a reader sees."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.ids: list[str] = []
        self.links: list[tuple[int, str]] = []
        self.resources: list[tuple[int, str, str]] = []
        self.headings: list[tuple[int, int]] = []
        self.problems: list[tuple[int, str]] = []
        self.regions: list[tuple[int, str, dict[str, str]]] = []
        self.text: list[tuple[int, str]] = []
        self.lang = ""
        self.title = ""
        self.description = ""
        self._in_title = False
        self._svg = 0

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag == "svg":
            self._svg -= 1

    def handle_starttag(self, tag, attrs):
        line = self.getpos()[0]
        found = {name: (value or "") for name, value in attrs}
        if "id" in found:
            self.ids.append(found["id"])
        if tag == "html":
            self.lang = found.get("lang", "")
        if tag == "svg":
            self._svg += 1
        if tag == "title" and not self._svg:
            self._in_title = True
        if tag == "meta" and found.get("name") == "description":
            self.description = found.get("content", "")
        if tag in FORBIDDEN_TAGS:
            self.problems.append((line, f"{FORBIDDEN_TAGS[tag]} (<{tag}>): a page is a document"))
        for name in found:
            if name == "style":
                self.problems.append((line, "a style attribute: a page uses the classes of the stylesheet (AGENTS.md rule 36)"))
            if name.startswith("on"):
                self.problems.append((line, f"the event attribute {name}"))
            if name == "target":
                self.problems.append((line, "a target attribute: a link opens where the reader chose"))
        if re.fullmatch(r"h[1-6]", tag):
            self.headings.append((line, int(tag[1])))
        if tag == "a" and "href" in found:
            self.links.append((line, found["href"]))
        if tag == "img":
            if "alt" not in found:
                self.problems.append((line, "an image without alt text"))
            self.resources.append((line, "img", found.get("src", "")))
        if tag == "link":
            self.resources.append((line, "link", found.get("href", "")))
        if tag == "svg" and found.get("role") != "img" and found.get("aria-hidden") != "true":
            self.problems.append((line, "a drawing with no role=img (and a title) and not aria-hidden"))
        if tag == "div" and "table-wrap" in found.get("class", "").split():
            self.regions.append((line, "a table", found))
        if tag == "pre":
            self.regions.append((line, "a block of code", found))
        if tag == "base":
            self.resources.append((line, "base", found.get("href", "")))

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if tag == "svg":
            self._svg -= 1

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif data.strip():
            self.text.append((self.getpos()[0], data))


def read_page(path: Path) -> tuple[dict[str, str], str]:
    """The header and the body of a page of site/src/."""
    head, found, body = path.read_text(encoding="utf-8").replace("\r\n", "\n").partition("\n---\n")
    if not found:
        raise ValueError(f"{path.name}: there is no line --- after the header")
    meta: dict[str, str] = {}
    for line in head.splitlines():
        key, colon, value = line.partition(":")
        if not colon or not key.strip():
            raise ValueError(f"{path.name}: the header line {line!r} is not key: value")
        meta[key.strip()] = value.strip()
    for key in ("title", "description"):
        if not meta.get(key):
            raise ValueError(f"{path.name}: the header has no {key}")
    return meta, body.strip("\n") + "\n"


def regions(body: str) -> str:
    """Makes each table a named region that a keyboard can scroll. A table that is wider than the screen scrolls inside its wrapper, and a wrapper that holds nothing to focus cannot be scrolled with a keyboard, so
    the wrapper gets the role region, tabindex 0 and the caption as its name. A table with no caption is left as it is, and the check refuses it."""
    count = 0

    def wrap(match: re.Match) -> str:
        nonlocal count
        count += 1
        return (f'<div class="table-wrap" role="region" aria-labelledby="table-{count}" tabindex="0">{match.group(1)}<table>{match.group(2)}<caption id="table-{count}">')

    return TABLE.sub(wrap, body)


def nav_of(current: str, nav: tuple = NAV) -> str:
    """The items of the navigation, with the current page marked."""
    items = []
    for name, label in nav:
        mark = ' aria-current="page"' if name == current else ""
        items.append(f'<li><a href="{name}.html"{mark}>{label}</a></li>')
    return "".join(items)


def build(out: Path, commit: str = "", site: Path = SITE, copies: dict[str, str] | None = None, root: Path = ROOT, nav: tuple = NAV, others: tuple = OTHER_PAGES) -> None:
    """Writes the site into `out`. A folder that holds something that this tool did not make is never emptied."""
    if out.exists():
        if any(out.iterdir()) and not (out / MARKER).exists():
            raise SystemExit(f"{out} is not empty and was not made by this tool, so nothing was removed")
        shutil.rmtree(out)
    out.mkdir(parents=True)
    (out / MARKER).write_text("made by tools/build-site.py\n", encoding="utf-8")
    layout = Template((site / "layout.html").read_text(encoding="utf-8"))
    for name in [name for name, _ in nav] + list(others):
        meta, body = read_page(site / "src" / f"{name}.html")
        page = layout.substitute(
            title=html.escape(meta["title"], quote=False), description=html.escape(meta["description"], quote=True),
            base=f'<base href="{html.escape(meta["base"], quote=True)}">\n' if meta.get("base") else "",
            nav=nav_of(name, nav), main_attrs=' class="wide"' if meta.get("wide") == "yes" else "", content=regions(body), built=f" Built from commit {html.escape(commit[:7])}." if commit else "")
        (out / f"{name}.html").write_text(page, encoding="utf-8", newline="\n")
    if (site / "assets").is_dir():
        shutil.copytree(site / "assets", out / "assets")
    for source, target in (COPIES if copies is None else copies).items():
        (out / target).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / source, out / target)


def local_target(page: Path, link: str) -> tuple[Path | None, str]:
    """The file that a link names inside the site, and its fragment. None for a link to another site, a mail address or a link with no path."""
    parts = urlsplit(link)
    if parts.scheme or parts.netloc:
        return None, parts.fragment
    if not parts.path:
        return page, parts.fragment
    return (page.parent / parts.path).resolve(), parts.fragment


def check(out: Path, nav: tuple = NAV, others: tuple = OTHER_PAGES) -> list[str]:
    """Every problem of the built site, as `file:line: message`. Empty when the site follows the rules in the docstring of this tool."""
    problems: list[str] = []
    readers: dict[Path, Reader] = {}
    out = out.resolve()
    for path in sorted(out.glob("*.html")):
        reader = Reader()
        reader.feed(path.read_text(encoding="utf-8"))
        readers[path] = reader
    for path, reader in readers.items():
        name = path.name

        def add(line: int, message: str) -> None:
            problems.append(f"{name}:{line}: {message}")

        for line, message in reader.problems:
            add(line, message)
        h1s = [line for line, level in reader.headings if level == 1]
        if len(h1s) != 1:
            add(h1s[1] if len(h1s) > 1 else 1, f"{len(h1s)} headings of level 1 (one is needed)")
        previous = 0
        for line, level in reader.headings:
            if previous and level > previous + 1:
                add(line, f"a heading of level {level} follows one of level {previous}")
            previous = level
        if reader.lang != "en":
            add(1, "the language of the page is not set to en")
        if not reader.title.strip():
            add(1, "no title")
        if not reader.description.strip():
            add(1, "no description")
        if "main" not in reader.ids:
            add(1, "no element with id main, the target of the skip link")
        if len(reader.ids) != len(set(reader.ids)):
            add(1, "an id that is used twice: " + ", ".join(sorted({i for i in reader.ids if reader.ids.count(i) > 1})))
        for line, kind, found in reader.regions:
            if found.get("role") != "region" or found.get("tabindex") != "0":
                add(line, f"{kind} needs role=region and tabindex=0, so that a keyboard can scroll it")
            label = found.get("aria-labelledby")
            if not (found.get("aria-label") or (label and label in reader.ids)):
                add(line, f"{kind} has no name: give it an aria-label, or an aria-labelledby that names an id of the page (a table needs a caption)")
        for line, link in reader.links:
            parts = urlsplit(link)
            if parts.scheme == "http":
                add(line, f"{link}: a link that is not https")
            elif parts.scheme not in ("", "https", "mailto"):
                add(line, f"{link}: a link of the kind {parts.scheme}")
            target, fragment = local_target(path, link)
            if target is None:
                continue
            if not target.is_file() or out not in target.parents:
                add(line, f"{link}: no such file in the site")
            elif fragment and target.suffix == ".html" and fragment not in readers[target].ids:
                add(line, f"{link}: no element with the id {fragment}")
        for line, kind, source in reader.resources:
            parts = urlsplit(source)
            if kind == "base":
                continue
            if parts.scheme or parts.netloc:
                add(line, f"{source}: {kind} loads something from another site")
            elif not source:
                add(line, f"a {kind} with no address")
            else:
                target = (path.parent / parts.path).resolve()
                if not target.is_file():
                    add(line, f"{source}: no such file in the site")
        for line, text in reader.text:
            if EM_DASH in text:
                add(line, "the dash U+2014 marks text that a model wrote: use a full stop, a colon or a comma")
            found = FILLER.search(text)
            if found:
                add(line, f"'{found.group(0)}' is filler: say the fact")
            for message, pattern in THROWN_OUT.items():
                if re.search(pattern, text, re.I):
                    add(line, f"{message}: AGENTS.md rule 43")
    for name in [n for n, _ in nav] + list(others):
        if not (out / f"{name}.html").is_file():
            problems.append(f"{name}.html: the page is not in the site")
    css = out / "assets" / "site.css"
    if css.is_file():
        text = css.read_text(encoding="utf-8")
        if re.search(r"@import|url\(\s*[\"']?(?:https?:)?//", text):
            problems.append("assets/site.css: it loads something from another site")
    return problems


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default=str(ROOT / "_site"))
    parser.add_argument("--commit", default="", help="the commit that the site is built from; the footer says it")
    args = parser.parse_args(argv)
    out = Path(args.out)
    try:
        build(out, args.commit)
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    found = check(out)
    for problem in found:
        print(problem)
    pages = len(list(out.glob("*.html")))
    print(f"{pages} pages built into {out}, {len(found)} problem(s).")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
