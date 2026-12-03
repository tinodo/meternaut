"""The public site of Meternaut (GitHub Pages) and the README that points at it.

tools/build-site.py checks every page when it builds the site. These tests check that the checker catches what it says that it catches, that what a page names (a Hub action, a secret, a path, a setting, a family
of change, an agent, a tool, a file of the repository) is what the repository has, that the README stays a README, and that the workflow that publishes the site builds with the tool and is started by what the tool reads.
"""
import contextlib
import importlib.util
import io
import json
import re
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "site" / "src"
LAYOUT = (ROOT / "site" / "layout.html").read_text(encoding="utf-8")
PAGES = ("index", "how-it-works", "features", "example", "install", "operate", "security", "status", "docs", "404")


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bs = load("build_site", "build-site.py")
wl = load("workflow_lint", "workflow-lint.py")


class Marked(HTMLParser):
    """The text of each <code class="..."> of a page, by class: the markers that tie a page to the repository (action, secret, path, setting, family, agent, tool)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found = {}
        self.classes = set()
        self._marker = None
        self._text = ""

    def handle_starttag(self, tag, attrs):
        found = dict(attrs)
        self.classes.update((found.get("class") or "").split())
        if tag == "code" and found.get("class"):
            self._marker = found["class"]
            self._text = ""

    def handle_data(self, data):
        if self._marker:
            self._text += data

    def handle_endtag(self, tag):
        if tag == "code" and self._marker:
            self.found.setdefault(self._marker, []).append(self._text.strip())
            self._marker = None


def read(page):
    reader = Marked()
    reader.feed((SRC / f"{page}.html").read_text(encoding="utf-8"))
    return reader


def named(marker):
    """What the pages name with one marker, with the page of each name."""
    found = {}
    for page in PAGES:
        for name in read(page).found.get(marker, []):
            found.setdefault(name, set()).add(page)
    return found


class Checker(unittest.TestCase):
    """The checker on sites of one page, each with one defect."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def make_site(self, body, header="title: A page\ndescription: What the page says.\n", css="body { margin: 0 }\n"):
        site = self.dir / "site"
        (site / "src").mkdir(parents=True, exist_ok=True)
        (site / "assets").mkdir(exist_ok=True)
        (site / "assets" / "site.css").write_text(css, encoding="utf-8")
        (site / "assets" / "meternaut-ui.css").write_text("", encoding="utf-8")
        (site / "layout.html").write_text(LAYOUT, encoding="utf-8")
        (site / "src" / "index.html").write_text(f"{header}---\n{body}", encoding="utf-8")
        (site / "src" / "404.html").write_text("title: Gone\ndescription: Not here.\n---\n<h1>Gone</h1>\n<p>Not here.</p>\n", encoding="utf-8")
        return site

    def build(self, site, out=None):
        out = out or self.dir / "out"
        bs.build(out, site=site, copies={}, nav=(("index", "Home"),), others=("404",))
        return out

    def problems(self, body, **kwargs):
        out = self.build(self.make_site(body, **kwargs))
        return bs.check(out, nav=(("index", "Home"),), others=("404",))

    def assertFound(self, body, text, **kwargs):
        found = self.problems(body, **kwargs)
        self.assertTrue(any(text in problem for problem in found), f"{text!r} is not in {found}")

    def test_a_page_that_follows_the_rules_has_no_problem(self):
        body = '<h1>A page</h1>\n<h2 id="part">A part</h2>\n<p>A <a href="#part">link</a> and <a href="https://example.com/">another site</a>.</p>\n<svg role="img" viewBox="0 0 1 1"><title>A drawing</title><rect width="1" height="1"/></svg>\n'
        self.assertEqual(self.problems(body), [])

    def test_the_title_of_a_drawing_is_not_the_title_of_the_page(self):
        reader = bs.Reader()
        reader.feed('<html lang="en"><head><title>The page</title></head><body><svg role="img"><title>A drawing</title></svg></body></html>')
        self.assertEqual(reader.title, "The page")

    def test_the_headings_make_one_outline(self):
        self.assertFound("<h2>No first level</h2>\n", "0 headings of level 1")
        self.assertFound("<h1>One</h1>\n<h1>Two</h1>\n", "2 headings of level 1")
        self.assertFound("<h1>One</h1>\n<h3>Three</h3>\n", "a heading of level 3 follows one of level 1")
        self.assertEqual(self.problems("<h1>One</h1>\n<h2>Two</h2>\n<h3>Three</h3>\n<h2>Two again</h2>\n"), [])

    def test_a_page_is_a_document(self):
        for body, text in (("<script>run()</script>", "a script"), ("<iframe src='index.html'></iframe>", "a frame"), ("<form action='index.html'></form>", "a form"), ("<button>Go</button>", "a button"),
                           ("<input name='a'>", "an input"), ("<object data='index.html'></object>", "an object"), ("<p style='color: red'>x</p>", "a style attribute"),
                           ("<p onclick='run()'>x</p>", "the event attribute onclick"), ("<a href='index.html' target='_blank'>x</a>", "a target attribute")):
            with self.subTest(body=body):
                self.assertFound(f"<h1>A page</h1>\n{body}\n", text)

    def test_a_link_has_to_land(self):
        self.assertFound('<h1>A page</h1>\n<a href="nowhere.html">x</a>\n', "nowhere.html: no such file in the site")
        self.assertFound('<h1>A page</h1>\n<a href="index.html#nowhere">x</a>\n', "no element with the id nowhere")
        self.assertFound('<h1>A page</h1>\n<a href="#nowhere">x</a>\n', "no element with the id nowhere")
        self.assertFound('<h1>A page</h1>\n<a href="../../etc/passwd">x</a>\n', "no such file in the site")
        self.assertFound('<h1>A page</h1>\n<a href="http://example.com/">x</a>\n', "a link that is not https")
        self.assertFound('<h1>A page</h1>\n<a href="javascript:run()">x</a>\n', "a link of the kind javascript")
        self.assertEqual(self.problems('<h1 id="top">A page</h1>\n<a href="index.html#top">x</a>\n<a href="mailto:a@example.com">mail</a>\n'), [])

    def test_nothing_is_loaded_from_another_site(self):
        self.assertFound('<h1>A page</h1>\n<link rel="stylesheet" href="https://example.com/a.css">\n', "loads something from another site")
        self.assertFound('<h1>A page</h1>\n<img src="https://example.com/a.png" alt="A picture">\n', "loads something from another site")
        self.assertFound('<h1>A page</h1>\n<img src="assets/missing.png" alt="A picture">\n', "no such file in the site")
        self.assertFound("<h1>A page</h1>\n", "it loads something from another site", css='@import url("https://example.com/a.css");\n')
        self.assertFound("<h1>A page</h1>\n", "it loads something from another site", css="body { background: url(//example.com/a.png) }\n")
        self.assertEqual(self.problems('<h1>A page</h1>\n<img src="assets/site.css" alt="A file that exists">\n', css="body { background: url(assets/a.png) }\n"), [])

    def test_a_picture_and_a_drawing_say_what_they_show(self):
        self.assertFound('<h1>A page</h1>\n<img src="assets/site.css">\n', "an image without alt text")
        self.assertFound('<h1>A page</h1>\n<svg viewBox="0 0 1 1"><rect width="1" height="1"/></svg>\n', "a drawing with no role=img")
        self.assertEqual(self.problems('<h1>A page</h1>\n<svg aria-hidden="true" viewBox="0 0 1 1"><rect width="1" height="1"/></svg>\n'), [])

    def test_an_id_is_used_once(self):
        self.assertFound('<h1 id="a">A page</h1>\n<h2 id="a">A part</h2>\n', "an id that is used twice: a")

    def test_a_table_and_a_block_of_code_are_regions_that_a_keyboard_can_scroll(self):
        table = '<div class="table-wrap">\n<table>\n<caption>The rows</caption>\n<tbody><tr><th scope="row">A</th><td>B</td></tr></tbody></table></div>\n'
        out = self.build(self.make_site(f"<h1>A page</h1>\n{table}{table}"))
        page = (out / "index.html").read_text(encoding="utf-8")
        for number in (1, 2):
            self.assertIn(f'<div class="table-wrap" role="region" aria-labelledby="table-{number}" tabindex="0">', page)
            self.assertIn(f'<caption id="table-{number}">The rows</caption>', page)
        self.assertEqual(bs.check(out, nav=(("index", "Home"),), others=("404",)), [])
        self.assertFound('<h1>A page</h1>\n<div class="table-wrap"><table><tbody><tr><td>No caption</td></tr></tbody></table></div>\n', "a table needs role=region and tabindex=0")
        self.assertFound('<h1>A page</h1>\n<div class="table-wrap" role="region" aria-labelledby="nowhere" tabindex="0"><table></table></div>\n', "a table has no name")
        self.assertFound('<h1>A page</h1>\n<pre class="file"><code>run</code></pre>\n', "a block of code needs role=region and tabindex=0")
        self.assertFound('<h1>A page</h1>\n<pre class="file" role="region" tabindex="0"><code>run</code></pre>\n', "a block of code has no name")
        self.assertEqual(self.problems('<h1>A page</h1>\n<pre class="file" role="region" aria-label="A command" tabindex="0"><code>run</code></pre>\n'), [])

    def test_the_words_that_the_owner_threw_out_are_found(self):
        for text in ("A seamless and robust tool.", "It leverages the cloud.", "It is important to note that this works.", "A comprehensive and powerful tool.", "This unlocks savings.",
                     "A text with a dash \u2014 in it.", "Nothing else changes.", "Nothing was changed.", "It changes nothing in Azure.", "It approves nothing.", "What the AI says."):
            with self.subTest(text=text):
                found = self.problems(f"<h1>A page</h1>\n<p>{text}</p>\n")
                self.assertTrue(found, text)
        self.assertEqual(self.problems("<h1>A page</h1>\n<p>The range is 07:45\u201318:30, and a hyphen-ated word is fine.</p>\n"), [])

    def test_a_page_of_a_site_that_is_not_built_is_found(self):
        out = self.build(self.make_site("<h1>A page</h1>\n"))
        found = bs.check(out, nav=(("index", "Home"), ("gone-missing", "Missing")), others=("404",))
        self.assertIn("gone-missing.html: the page is not in the site", found)

    def test_the_language_the_title_and_the_target_of_the_skip_link_are_needed(self):
        out = self.build(self.make_site("<h1>A page</h1>\n"))
        page = out / "index.html"
        original = page.read_text(encoding="utf-8")
        for broken, text in ((original.replace('lang="en"', 'lang="de"'), "not set to en"), (re.sub(r"<title>.*?</title>", "<title></title>", original), "no title"),
                             (original.replace('id="main"', 'id="other"'), "no element with id main"), (original.replace('name="description"', 'name="other"'), "no description")):
            with self.subTest(text=text):
                page.write_text(broken, encoding="utf-8")
                found = bs.check(out, nav=(("index", "Home"),), others=("404",))
                self.assertTrue(any(text in problem for problem in found), f"{text!r} is not in {found}")

    def test_a_page_without_a_header_is_refused(self):
        for header, text in (("title: A page\n", "no description"), ("description: What the page says.\n", "no title"), ("title: A page\nthe description\n", "is not key: value")):
            with self.subTest(header=header):
                with self.assertRaises(ValueError) as error:
                    self.build(self.make_site("<h1>A page</h1>\n", header=header))
                self.assertIn(text, str(error.exception))
        site = self.make_site("<h1>A page</h1>\n")
        (site / "src" / "index.html").write_text("title: A page\ndescription: What the page says.\n<h1>A page</h1>\n", encoding="utf-8")
        with self.assertRaises(ValueError) as error:
            self.build(site)
        self.assertIn("there is no line ---", str(error.exception))

    def test_a_folder_that_the_tool_did_not_make_is_never_emptied(self):
        site = self.make_site("<h1>A page</h1>\n")
        out = self.dir / "mine"
        out.mkdir()
        (out / "keep.txt").write_text("keep", encoding="utf-8")
        with self.assertRaises(SystemExit):
            self.build(site, out)
        self.assertEqual((out / "keep.txt").read_text(encoding="utf-8"), "keep")
        self.build(site, self.dir / "made")
        self.build(site, self.dir / "made")
        self.assertTrue((self.dir / "made" / bs.MARKER).is_file())

    def test_the_title_and_the_description_of_a_page_are_escaped(self):
        site = self.make_site("<h1>A page</h1>\n", header='title: A <b> & "page"\ndescription: Says "a" & <b>.\n')
        out = self.build(site)
        page = (out / "index.html").read_text(encoding="utf-8")
        self.assertIn("<title>A &lt;b&gt; &amp; \"page\" - Meternaut</title>", page)
        self.assertIn('content="Says &quot;a&quot; &amp; &lt;b&gt;."', page)
        self.assertEqual(bs.check(out, nav=(("index", "Home"),), others=("404",)), [])

    def test_the_current_page_is_marked_in_the_navigation(self):
        self.assertEqual(bs.nav_of("b", (("a", "A"), ("b", "B"))), '<li><a href="a.html">A</a></li><li><a href="b.html" aria-current="page">B</a></li>')


class RealSite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "site"
        bs.build(cls.out, commit="0123456789abcdef")
        cls.problems = bs.check(cls.out)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_the_site_builds_and_has_no_problem(self):
        self.assertEqual(self.problems, [])
        self.assertEqual(sorted(path.stem for path in self.out.glob("*.html")), sorted(PAGES))

    def test_every_source_is_a_page_of_the_navigation_and_every_page_has_its_source(self):
        self.assertEqual({path.stem for path in SRC.glob("*.html")}, {name for name, _ in bs.NAV} | set(bs.OTHER_PAGES))
        self.assertEqual(set(PAGES), {name for name, _ in bs.NAV} | set(bs.OTHER_PAGES))

    def test_the_footer_says_the_commit_and_the_stylesheet_of_the_app_is_published_as_it_is(self):
        self.assertIn("Built from commit 0123456.", (self.out / "index.html").read_text(encoding="utf-8"))
        for source, target in bs.COPIES.items():
            self.assertEqual((self.out / target).read_bytes(), (ROOT / source).read_bytes())
        self.assertTrue((self.out / "assets" / "site.css").is_file())

    def test_the_page_that_github_serves_for_any_address_has_a_base(self):
        self.assertIn('<base href="/meternaut/">', (self.out / "404.html").read_text(encoding="utf-8"))
        self.assertNotIn("<base", (self.out / "index.html").read_text(encoding="utf-8"))

    def test_the_policy_of_every_page_allows_a_stylesheet_and_a_picture_of_the_site_and_nothing_else(self):
        policy = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', LAYOUT).group(1)
        self.assertIn("default-src 'none'", policy)
        self.assertIn("style-src 'self'", policy)
        self.assertNotIn("unsafe", policy)
        self.assertNotIn("script-src", policy)

    def test_the_tool_exits_with_0_for_a_site_without_a_problem(self):
        out = Path(self.tmp.name) / "again"
        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(bs.main(["--out", str(out), "--commit", "abcdef0123"]), 0)
        self.assertIn("0 problem(s)", stdout.getvalue())
        self.assertIn("Built from commit abcdef0.", (out / "index.html").read_text(encoding="utf-8"))

    def test_every_class_that_a_page_uses_is_in_a_stylesheet(self):
        css = (ROOT / "docs" / "ui" / "meternaut-ui.css").read_text(encoding="utf-8") + (ROOT / "site" / "assets" / "site.css").read_text(encoding="utf-8")
        defined = set(re.findall(r"\.([A-Za-z_][\w-]*)", css))
        markers = {"action", "secret", "path", "setting", "family", "agent", "tool"}
        used = set(read("index").classes)
        for page in PAGES:
            used |= read(page).classes
        reader = Marked()
        reader.feed(LAYOUT)
        used |= reader.classes
        self.assertEqual(sorted(used - defined - markers), [])


def hub_actions():
    text = (ROOT / ".github" / "workflows" / "deploy-hub.yml").read_text(encoding="utf-8")
    block = re.search(r"^ {6}action:\n(.*?)^ {6}[a-z_]+:", text, re.M | re.S).group(1)
    return set(re.findall(r"^\s+- ([a-z0-9-]+)\s*$", block, re.M))


def slugs(markdown):
    """The anchors that GitHub makes of the headings of a Markdown file."""
    found = set()
    for heading in re.findall(r"^#{1,6} +(.+?) *#*$", markdown, re.M):
        heading = re.sub(r"[`*_]", "", heading).lower()
        found.add(re.sub(r"\s", "-", re.sub(r"[^\w\s-]", "", heading)))
    return found


class FactsOfThePages(unittest.TestCase):
    def test_the_markers_are_used(self):
        for marker in ("action", "secret", "path", "setting", "family", "agent", "tool"):
            with self.subTest(marker=marker):
                self.assertTrue(named(marker), f"no page names a {marker}")

    def test_every_hub_action_that_a_page_names_is_an_action_of_the_hub(self):
        actions = hub_actions()
        self.assertGreater(len(actions), 20)
        self.assertEqual({name: pages for name, pages in named("action").items() if name not in actions}, {})

    def test_every_secret_that_a_page_names_is_one_of_the_hub_and_the_install_page_names_all(self):
        self.assertEqual({name: pages for name, pages in named("secret").items() if name not in wl.ESTATE_SECRETS}, {})
        self.assertEqual(set(read("install").found["secret"]), set(wl.ESTATE_SECRETS))

    def test_every_path_that_a_page_names_exists(self):
        missing = {name: pages for name, pages in named("path").items() if not (ROOT / name.rstrip("/")).exists()}
        self.assertEqual(missing, {})

    def test_every_setting_that_a_page_names_is_in_the_code_of_the_app_or_the_builder_of_its_parameters(self):
        files = [*(ROOT / "src" / "case-functions" / "cases").rglob("*.py"), ROOT / "environment" / "cases" / "main.bicep", ROOT / "tools" / "environment-params.py"]
        code = "\n".join(path.read_text(encoding="utf-8") for path in files)
        self.assertEqual({name: pages for name, pages in named("setting").items() if not re.search(rf"\b{name}\b", code)}, {})

    def test_the_families_of_the_features_page_are_the_families_of_the_code(self):
        families = set()
        for path in (ROOT / "src" / "case-functions" / "cases" / "families").glob("*.py"):
            families |= set(re.findall(r'^    name = "([a-z]+(?:-[a-z]+)+)"', path.read_text(encoding="utf-8"), re.M))
        self.assertEqual(len(families), 9)
        self.assertEqual(set(read("features").found["family"]), families)

    def test_the_agents_and_the_tools_of_the_page_how_it_works_are_those_of_the_lock_file(self):
        lock = json.loads((ROOT / "src" / "case-functions" / "cases" / "agents.lock.json").read_text(encoding="utf-8"))
        agents = lock["agents"]
        page = read("how-it-works")
        self.assertEqual(set(page.found["agent"]), set(agents))
        self.assertEqual(agents["meternaut-skeptic"]["tools"], [])
        investigator, scholar = set(agents["meternaut-investigator"]["tools"]), set(agents["meternaut-scholar"]["tools"])
        self.assertEqual(sorted(page.found["tool"]), sorted(investigator | scholar))
        self.assertEqual(scholar, {"fetch_doc"})
        text = (SRC / "how-it-works.html").read_text(encoding="utf-8")
        self.assertIn(f"The toolbox has {len(investigator)} read-only tools.", text)

    def test_every_link_to_the_repository_lands_on_a_file_or_a_folder_and_on_a_heading(self):
        broken = []
        pattern = re.compile(r'href="https://github\.com/tinodo/meternaut/(?:blob|tree)/main/([^"#?]+)(?:#([^"]+))?"')
        for page in PAGES:
            for path, fragment in pattern.findall((SRC / f"{page}.html").read_text(encoding="utf-8")):
                target = ROOT / path.rstrip("/")
                if not target.exists():
                    broken.append(f"{page}: {path} does not exist")
                elif fragment and target.suffix == ".md" and fragment not in slugs(target.read_text(encoding="utf-8")):
                    broken.append(f"{page}: {path} has no heading {fragment}")
        self.assertEqual(broken, [])

    def test_the_status_page_says_that_the_claim_about_learning_is_withdrawn(self):
        text = re.sub(r"\s+", " ", (SRC / "status.html").read_text(encoding="utf-8"))
        self.assertIn("the claim that learning improves proposals is withdrawn", text)


class Readme(unittest.TestCase):
    TEXT = (ROOT / "README.md").read_text(encoding="utf-8")

    def test_the_readme_is_a_readme_and_not_a_diary(self):
        self.assertLess(len(self.TEXT.encode("utf-8")), 10_000)
        self.assertLess(len(self.TEXT.splitlines()), 120)
        self.assertEqual(len(re.findall(r"^# ", self.TEXT, re.M)), 1)

    def test_the_readme_points_at_the_site_the_documents_and_the_rules(self):
        for link in ("https://tinodo.github.io/meternaut/", "docs/README.md", "CHANGELOG.md", "AGENTS.md", "SECURITY.md", "environment/BOOTSTRAP.md", "LICENSE"):
            with self.subTest(link=link):
                self.assertIn(f"]({link}", self.TEXT)
                if not link.startswith("https:"):
                    self.assertTrue((ROOT / link).is_file(), link)

    def test_the_readme_and_the_status_page_say_the_same_date(self):
        date = re.search(r"\bOn (\d{1,2} [A-Z][a-z]+ \d{4})\b", self.TEXT).group(1)
        self.assertIn(date, (SRC / "status.html").read_text(encoding="utf-8"))

    def test_the_readme_has_no_filler_and_no_sentence_that_the_owner_threw_out(self):
        text = self.TEXT.replace("\r\n", "\n")
        self.assertIsNone(bs.FILLER.search(text), bs.FILLER.search(text))
        self.assertNotIn(bs.EM_DASH, text)
        for message, pattern in bs.THROWN_OUT.items():
            self.assertIsNone(re.search(pattern, text, re.I | re.M), message)

    def test_the_old_readme_is_kept_with_its_history(self):
        old = ROOT / "docs" / "_archive" / "readme-2026-12-02" / "README.md"
        self.assertGreater(old.stat().st_size, 50_000)


class PagesWorkflow(unittest.TestCase):
    TEXT = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")

    def test_it_builds_the_site_with_the_tool_and_publishes_the_folder_that_the_tool_made(self):
        self.assertIn('run: python tools/build-site.py --out _site --commit "$SITE_COMMIT"', self.TEXT)
        self.assertIn("SITE_COMMIT: ${{ github.sha }}", self.TEXT)
        self.assertRegex(self.TEXT, r"(?m)^\s+path: _site$")
        self.assertRegex(self.TEXT, r"(?m)^\s+- uses: actions/upload-pages-artifact@[0-9a-f]{40} ")
        self.assertRegex(self.TEXT, r"(?m)^\s+- uses: actions/deploy-pages@[0-9a-f]{40} ")

    def test_the_folder_of_the_build_is_ignored_by_git(self):
        self.assertIn("/_site/", (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines())

    def test_a_change_to_anything_that_the_build_reads_starts_it(self):
        for path in ("site/**", "tools/build-site.py", ".github/workflows/pages.yml", *bs.COPIES):
            with self.subTest(path=path):
                self.assertIn(f'- "{path}"', self.TEXT)

    def test_the_lint_accepts_it_and_names_it(self):
        self.assertEqual(wl.lint_file(ROOT / ".github" / "workflows" / "pages.yml"), [])
        self.assertEqual(wl.PAGES, "pages.yml")
        self.assertEqual(wl.ALLOWED_WRITES[wl.PAGES], {"pages", "id-token"})


if __name__ == "__main__":
    unittest.main()
