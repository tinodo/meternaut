import dataclasses
import re
import unittest

from test_web_activity import record
from test_web_card_buttons import token_for
from test_web_look_before_approve import ScriptedChecker
from test_web_pages import busy
from test_web_support import (MAYA, NOW, STRANGER, TINO, Console, FailingStore, ScriptedDecider, ScriptedDelegate, at, make_action, make_advice, make_advice_case, make_case,
                              make_decision, make_plan, make_run)

from cases.models import READY, REFUSED, UNKNOWN, Begun, DecideResult, NoteRecord, Readiness, SwitchRecord
from cases.web import approval, layout

APPROVE = "Delete the disk"  # what the button of the planted disk says: the words of its change (cardlinks.label)
KINDS = ("declined", "asked", "later", "acknowledged", "confirmed", "not_mine", "ran", "ran_unconfirmed", "running", "unchanged", "stopped", "azure_refused", "failed", "signin_failed",
         "step_up_failed", "refused_code", "refused_state", "refused_role", "refused_paused", "expired", "duplicate", "error")
SUCCESSES = ("declined", "asked", "later", "acknowledged", "confirmed", "not_mine", "ran", "ran_unconfirmed", "running", "unchanged")
# The pages that show text that an AI wrote, or a list of requests: their footer says that an AI wrote them. The others (the settings, the notes, Operations, the permissions and the
# kill switch) hold no AI text and their footer has no such sentence.
NOT_AI = ("GET /me/settings", "GET /me/notes", "GET /ops", "GET /ops/permissions", "GET /ops/pause", "settings with problems", "settings saved", "notes with problems",
          "kill switch paused", "pause degraded", "ops degraded", "store down case", "store down plan", "GET wrong role", "no such note", "no token", "413", "415", "405",
          "GET /nothing", "denied")
# What each step says in practice, for the kinds whose page shows the message of the result.
MESSAGES = {
    "ran": "Deleted. Azure no longer lists the resource.",
    "ran_unconfirmed": "Azure accepted the delete and still lists the resource. The next check will look again.",
    "running": "Azure accepted the change and is still making it. The resource is read again in a few minutes. If it does not work, a new try is a new approval by a person.",
    "unchanged": "The machine was already stopped and released. Nothing to change.",
    "stopped": "The disk was not changed: it is not unattached any more.",
    "azure_refused": "Azure refused to delete the resource (403, AuthorizationFailed): your account has no right to do this here.",
    "failed": "The delete was refused or failed (500 InternalError). Check the resource before anything is tried again.",
    "signin_failed": "The sign-in to Azure was cancelled or refused.",
    "step_up_failed": "The extra sign-in check that Azure asked for was not completed. It was cancelled or refused. The change was not made. The request is closed.",
    "refused_state": "This sign-in is not valid any more: it was used already, it ran out of time, or somebody else started it.",
    "error": "This form is no longer valid. Open the link in the message again.",
}
RETURN = {"code": "0.AbCdEfGhIjKlMnOpQrSt-code-from-the-sign-in", "state": "state-of-the-sign-in_0123456789"}
LIGHT_DARK_PAIRS = (
    ("colorNeutralForeground1", "colorNeutralBackground1", 4.5), ("colorNeutralForeground2", "colorNeutralBackground1", 4.5), ("colorNeutralForeground3", "colorNeutralBackground1", 4.5),
    ("colorNeutralForeground1", "colorNeutralBackground2", 4.5), ("colorNeutralForeground2", "colorNeutralBackground2", 4.5), ("colorNeutralForeground1", "colorNeutralBackground3", 4.5),
    ("colorNeutralForeground2", "colorNeutralBackground3", 4.5), ("colorNeutralForegroundOnBrand", "colorBrandBackground", 4.5),
    ("colorNeutralForegroundOnBrand", "colorBrandBackgroundHover", 4.5), ("colorBrandForegroundLink", "colorNeutralBackground1", 4.5),
    ("colorBrandForegroundLink", "colorNeutralBackground3", 4.5), ("colorNeutralForeground1", "colorPaletteBlueBackground1", 4.5),
    ("colorNeutralForeground1", "colorPaletteGreenBackground1", 4.5), ("colorNeutralForeground1", "colorPaletteYellowBackground1", 4.5),
    ("colorNeutralForeground1", "colorPaletteRedBackground1", 4.5), ("colorPaletteRedForeground1", "colorNeutralBackground1", 4.5),
    ("colorPaletteRedForeground1", "colorNeutralBackground3", 4.5),
    # parts of a control or a state, which need 3 to 1
    ("colorNeutralStrokeAccessible", "colorNeutralBackground1", 3.0), ("colorStrokeFocus2", "colorNeutralBackground1", 3.0), ("colorBrandStroke1", "colorNeutralBackground1", 3.0),
    ("colorPaletteRedBorder1", "colorNeutralBackground1", 3.0), ("colorBrandStroke1", "colorNeutralBackground2", 3.0),
    # the chart of use: the line that it is read against (a dashed stroke) and its name, over the page and over the tint under the line of the chart
    ("colorPaletteDarkOrangeBorder1", "colorNeutralBackground1", 3.0), ("colorPaletteDarkOrangeForeground1", "colorNeutralBackground1", 4.5),
    ("colorPaletteDarkOrangeForeground1", "colorBrandBackground2", 4.5),
)


def luminance(colour: str) -> float:
    colour = colour.lstrip("#")
    channels = [int(colour[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(first: str, second: str) -> float:
    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def tokens(block: str) -> dict[str, str]:
    return dict(re.findall(r"--([A-Za-z0-9]+):(#[0-9a-fA-F]{6})", block))


def style_blocks() -> tuple[dict[str, str], dict[str, str]]:
    """The tokens of the light theme and of the dark theme (which is the light one with the dark values over it)."""
    style = layout.STYLE
    dark_block = style[style.index("@media (prefers-color-scheme:dark)"):style.index("*,*::before")]
    light_block = style[:style.index("@media (prefers-color-scheme:dark)")]
    light = tokens(light_block)
    dark = {**light, **tokens(dark_block)}
    return light, dark


def gallery() -> dict:
    """Pages of every kind: every page of the console, an approval in each state, every kind of answer, forms with problems, and the errors."""
    pages = {}
    console = Console(decider=ScriptedDecider(), delegate=ScriptedDelegate())
    console.seed()
    console.store.action_put(make_action())
    console.store.decision_put(make_decision())
    console.store.note_put(NoteRecord("n1", TINO, "note", "A note", f"/subscriptions/{'1' * 8}-1111-1111-1111-{'1' * 12}/resourceGroups/g/providers/p.q/t/n", "x", "you", at(days=-1), at(days=9), 1))
    console.store.case_put(make_case(case_id="case0002", status="error", summary="a reason", models={}, run_id="run00001"))
    console.store.run_put(make_run(run_id="run00002", ok=False, reason="a reason", finished_at=None))
    console.store.investigation_put(record())  # what the AI looked at: tiles, findings, the money by kind and the earlier runs
    console.store.case_put(make_advice_case(case_id="case0005", plan_id="plan0005", use_series=[round(0.6 + 0.1 * (n % 4), 1) for n in range(29)] + [None], use_series_end="2026-11-04",
                                            use_kind="vm-cpu"))  # a machine: its request page shows the chart of its use, with a gap on the last day
    console.store.plan_put(make_advice(plan_id="plan0005", case_id="case0005"))
    for path in ("/", "/ok/plan0001", "/ok/plan0005", "/why/case0001", "/why/case0002", "/why/case0005", "/history", "/me/decisions", "/me/activity", "/me/settings",
                 "/me/notes", "/ops", "/ops/runs", "/ops/runs?run=run00001", "/ops/runs?run=%3C", "/ops/permissions", "/ops/savings", "/ops/activity", "/ops/pause", "/nothing", "/ok/nothing",
                 "/why/nothing"):
        pages[f"GET {path}"] = console.get(path)
    # The pages that a button on a Teams card opens: the one that sends the answer by itself, for a delete that the card asked about, for a decline and for advice, and the one for a button that
    # cannot be used.
    for name, plan_id, answer, sure in (("button approve", "plan0001", "approve", True), ("button decline", "plan0001", "decline", False), ("button advice", "plan0005", "approve", False)):
        pages[f"GET {name}"] = console.get(f"/ok/{plan_id}/{answer}", query=token_for(console, plan_id, answer, sure=sure))
    pages["GET button used"] = console.get("/ok/plan0001/approve", query={"code": "7F3K92QD", "token": "x" * 24})
    pages["busy decisions"] = busy().get("/")
    pages["confirm"] = console.submit(console.get("/ok/plan0001").form("/ok/plan0001", has_button=APPROVE), APPROVE, confirm=False, note="Go on")
    pages["GET refused"] = console.get("/ok/plan0001", oid=MAYA)
    pages["GET wrong role"] = console.get("/ops/pause", oid=MAYA)
    pages["denied"] = console.get("/", oid=STRANGER)
    pages["405"] = console.post("/", {})
    pages["413"] = console.post("/me/notes", body=b"x" * 20000)
    pages["415"] = console.send("POST", "/me/notes", body="x", content_type="text/plain")
    pages["no token"] = console.post("/me/settings", {})
    pages["no such note"] = console.post("/me/notes/none/delete", {"nonce": "x"})
    for kind in KINDS:
        result = DecideResult(kind in SUCCESSES, kind, MESSAGES.get(kind, "a message of the result"), make_plan())
        console.decider.result = result
        console.delegate.begun = Begun(refusal=result)
        console.delegate.finished = result
        main = console.get("/ok/plan0001").form("/ok/plan0001", has_button=APPROVE)
        pages[f"answer {kind}"] = console.submit(main, "Do not delete it")
        pages[f"begin {kind}"] = console.submit(main, APPROVE)
        pages[f"return {kind}"] = console.get("/arm/return", query=RETURN)
    form = console.get("/ok/plan0001").form("/ok/plan0001")
    pages["ask too long"] = console.submit(form, "Ask or tell: record my note", note="x" * 400)
    pages["ask empty"] = console.submit(form, "Ask or tell: record my note", note="")
    form = console.get("/ok/plan0005").form("/ok/plan0005")
    pages["advice ask too long"] = console.submit(form, "Ask or tell: record my note", note="x" * 400)
    form = console.get("/me/settings").form("/me/settings", has_button="Save settings")
    pages["settings with problems"] = console.post("/me/settings", {**form.fields, "channel": "x", "weekly_budget": "99"})
    pages["settings saved"] = console.post("/me/settings", console.get("/me/settings").form("/me/settings", has_button="Save settings").fields)
    form = console.get("/me/notes").form("/me/notes", has_button="Save")
    pages["notes with problems"] = console.post("/me/notes", {**form.fields, "kind": "x"})
    console.store.switch_put(SwitchRecord("changes", True, "Otto", at(minutes=-5), "drill"))
    pages["paused plan"] = console.get("/ok/plan0001")
    pages["kill switch paused"] = console.get("/ops/pause")
    console.store.switch_put(SwitchRecord("all", True, "Otto", at(minutes=-5), "drill"))
    pages["paused advice"] = console.get("/ok/plan0005")
    console.store.switch_put(SwitchRecord("all"))
    console.store.plan_put(make_advice(plan_id="plan0005", case_id="case0005", state="consumed"))
    pages["answered advice"] = console.get("/ok/plan0005")
    console.store.plan_put(make_advice(plan_id="plan0005", case_id="case0005", state="declined"))
    pages["declined advice"] = console.get("/ok/plan0005")
    console.store.plan_put(make_advice(plan_id="plan0005", case_id="case0005", expires_at=at(minutes=-1)))
    pages["expired advice"] = console.get("/ok/plan0005")
    console.store.plan_put(make_plan(state="approved"))
    pages["approved plan"] = console.get("/ok/plan0001")
    console.store.plan_put(make_plan(expires_at=at(minutes=-1)))
    pages["expired plan"] = console.get("/ok/plan0001")
    console.store.plan_put(make_plan(state="consumed"))
    console.store.action_put(make_action(state="done", finished_at=at(), result="Deleted.", verification={"gone": True}))
    pages["consumed plan"] = console.get("/ok/plan0001")
    console.store.plan_put(make_plan(state="failed"))
    console.store.action_put(make_action(state="failed", finished_at=at(), result=MESSAGES["azure_refused"], error=MESSAGES["azure_refused"]))
    pages["failed plan"] = console.get("/ok/plan0001")
    # A request that is open again after a check refused its change before anything was written, with what a look at the resource found (a box, one line, or no look at all).
    console.store.switch_put(SwitchRecord("changes"))
    console.store.plan_put(make_plan())
    console.store.action_put(make_action(state="withdrawn", finished_at=at(), result=MESSAGES["stopped"]))
    why = "it no longer carries the test tag meternaut-planted, so it cannot be told apart from a real disk"
    for name, look in (("refused by a look", Readiness(REFUSED, why)), ("unknown to a look", Readiness(UNKNOWN)), ("refused before and not looked at", None)):
        console.services = dataclasses.replace(console.services, checker=None if look is None else ScriptedChecker(look))
        pages[name] = console.get("/ok/plan0001")
    console.services = dataclasses.replace(console.services, checker=ScriptedChecker(Readiness(READY)))
    form = console.get("/ok/plan0001").form("/ok/plan0001", has_button=APPROVE)
    console.services = dataclasses.replace(console.services, checker=ScriptedChecker(Readiness(REFUSED, why)))
    pages["approve pressed on an old page"] = console.submit(form, APPROVE, confirm=False)
    console.services = dataclasses.replace(console.services, checker=None)
    broken = Console(store=FailingStore(fail={"case_get", "plan_get"}, clock=lambda: NOW))
    broken.seed(case=False, plan=False, run=False)
    pages["store down case"] = broken.get("/why/x")
    pages["store down plan"] = broken.get("/ok/x")
    degraded = Console(store=FailingStore(fail={"plans_open", "runs_recent", "cases_recent", "switch_get"}, clock=lambda: NOW))
    pages["home degraded"] = degraded.get("/")
    pages["history degraded"] = degraded.get("/history")
    pages["ops degraded"] = degraded.get("/ops")
    pages["runs degraded"] = degraded.get("/ops/runs")
    pages["savings degraded"] = degraded.get("/ops/savings")
    degraded.store.investigation_put(record())
    pages["activity degraded"] = degraded.get("/ops/activity")
    pages["pause degraded"] = degraded.get("/ops/pause")
    return pages


class EveryPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pages = gallery()

    def each(self):
        for name, reply in self.pages.items():
            with self.subTest(page=name):
                yield name, reply

    def test_the_gallery_has_every_kind_of_page(self):
        self.assertGreaterEqual(len(self.pages), 85)
        statuses = {reply.status for reply in self.pages.values()}
        for status in (200, 400, 403, 404, 405, 409, 410, 413, 415, 500, 502, 503):
            self.assertIn(status, statuses)

    def test_the_gallery_has_the_page_of_every_kind_of_result_after_each_of_the_three_steps(self):
        self.assertEqual(set(KINDS), set(approval.STATUS), "the kinds of the tests are the kinds that the pages know")
        for kind in KINDS:
            for step in ("answer", "begin", "return"):
                with self.subTest(step=step, kind=kind):
                    self.assertIn(f"{step} {kind}", self.pages)

    def test_the_language_and_direction_are_set_and_the_page_has_a_title_and_a_viewport(self):
        for name, reply in self.each():
            html = reply.root.find("html")
            self.assertEqual((html.attrs["lang"], html.attrs["dir"]), ("en", "ltr"))
            title = reply.root.find("title").text()
            self.assertTrue(title)
            if name != "denied":
                self.assertTrue(title.endswith(" - Meternaut"), title)
            self.assertEqual(reply.root.find("meta", name="viewport").attrs["content"], "width=device-width, initial-scale=1")
            self.assertEqual(reply.root.find("meta", charset="utf-8").attrs["charset"], "utf-8")

    def test_one_h1_and_headings_that_do_not_skip_a_level(self):
        for name, reply in self.each():
            self.assertEqual(len(reply.headings(1)), 1, f"{name}: {reply.headings()}")
            levels = [int(n.tag[1]) for n in reply.root.walk() if re.fullmatch(r"h[1-6]", n.tag)]
            self.assertEqual(levels[0], 1)
            for before, after in zip(levels, levels[1:]):
                self.assertLessEqual(after, before + 1, f"{name}: h{before} then h{after}")

    def test_the_landmarks_are_there_once_each_and_the_skip_link_leads_to_the_main_part(self):
        for name, reply in self.each():
            counts = {tag: len(reply.root.find_all(tag)) for tag in ("header", "nav", "main", "footer")}
            if name == "denied":
                self.assertEqual(counts, {"header": 0, "nav": 0, "main": 1, "footer": 0})
                continue
            self.assertEqual(counts, {"header": 1, "nav": 1, "main": 1, "footer": 1}, name)
            self.assertEqual(reply.root.find("nav").attrs["aria-label"], "Pages")
            skip = reply.root.find("a", class_="skip")
            self.assertEqual(skip.attrs["href"], "#main")
            self.assertEqual(reply.root.find("main").attrs["id"], "main")
            self.assertEqual(reply.root.find("body").children[1].tag, "a", "the skip link comes first")

    def test_every_control_has_a_label_and_every_group_a_legend(self):
        for name, reply in self.each():
            labels = {}
            for label in reply.root.find_all("label"):
                self.assertIn("for", label.attrs, f"{name}: a label without for")
                labels[label.attrs["for"]] = label
            ids = [n.attrs["id"] for n in reply.root.walk() if "id" in n.attrs]
            self.assertEqual(len(ids), len(set(ids)), f"{name}: an id is used twice: {sorted(i for i in ids if ids.count(i) > 1)}")
            for control in reply.root.walk():
                if control.tag in ("input", "select", "textarea") and control.attrs.get("type") != "hidden":
                    self.assertIn(control.attrs.get("id"), labels, f"{name}: a {control.tag} without a label")
            for fieldset in reply.root.find_all("fieldset"):
                self.assertEqual(fieldset.children[0].tag, "legend", f"{name}: a fieldset without a legend first")
            for label_for in labels:
                self.assertIn(label_for, ids, f"{name}: a label for something that is not there")

    def test_every_reference_in_the_page_points_at_something_that_is_there(self):
        for name, reply in self.each():
            ids = {n.attrs["id"] for n in reply.root.walk() if "id" in n.attrs}
            for node in reply.root.walk():
                for reference in (node.attrs.get("aria-describedby", "") + " " + node.attrs.get("aria-labelledby", "")).split():
                    self.assertIn(reference, ids, f"{name}: {reference}")
                href = node.attrs.get("href", "")
                if node.tag == "a" and href.startswith("#"):
                    self.assertIn(href[1:], ids, f"{name}: {href}")

    def test_tables_have_a_caption_header_cells_with_a_scope_and_a_region_that_can_be_scrolled_with_the_keyboard(self):
        for name, reply in self.each():
            for table in reply.root.find_all("table"):
                caption = table.find("caption")
                self.assertTrue(caption.text() and caption.attrs["id"], name)
                region = table.parent
                self.assertEqual((region.attrs["role"], region.attrs["tabindex"], region.attrs["aria-labelledby"]), ("region", "0", caption.attrs["id"]), name)
                headers = table.find("thead").find_all("th")
                for th in table.find_all("th"):
                    self.assertIn(th.attrs.get("scope"), ("col", "row"), f"{name}: a th without scope")
                for row in table.find("tbody").find_all("tr"):
                    self.assertEqual(len([c for c in row.children if hasattr(c, "tag")]), len(headers), f"{name}: a row with a cell too many or too few")

    def test_every_page_is_well_formed(self):
        for name, reply in self.each():
            reply.root
            self.assertEqual(reply.problems, [], name)

    def test_every_form_is_a_post_with_a_token_and_every_button_has_a_type_and_a_name_for_a_person(self):
        for name, reply in self.each():
            for form in reply.root.find_all("form"):
                self.assertEqual(form.attrs.get("method"), "post", name)
                self.assertTrue(form.attrs.get("action", "").startswith("/"), name)
                self.assertTrue(any(i.attrs.get("name") == "nonce" and i.attrs.get("type") == "hidden" and len(i.attrs.get("value", "")) >= 16 for i in form.find_all("input")),
                                f"{name}: a form without a token")
            for button in reply.root.find_all("button"):
                self.assertEqual(button.attrs.get("type"), "submit")
                self.assertTrue(button.text())
            self.assertEqual(reply.root.find_all("form", method="get"), [])

    def test_links_have_words_and_tab_order_is_the_page_order(self):
        for name, reply in self.each():
            for link in reply.root.find_all("a"):
                self.assertTrue(link.text(), f"{name}: a link with no words: {link.attrs}")
            for node in reply.root.walk():
                self.assertIn(node.attrs.get("tabindex", "0"), ("0", "-1"), "no positive tabindex")

    def test_no_button_link_or_label_says_sign_in(self):
        # The person signs in when Azure asks, and that is no part of what a button or a link is called ("Approve", "Yes, delete it").
        for name, reply in self.each():
            for node in reply.root.walk():
                if node.tag in ("button", "a", "label", "legend", "summary"):
                    self.assertNotRegex(node.text(), r"(?i)\bsign(?:s|ed|ing)?[ -]?in\b", f"{name}: {node.tag} {node.text()!r}")

    def test_nothing_changes_or_moves_by_itself(self):
        for name, reply in self.each():
            self.assertEqual([n for n in reply.root.walk() if n.tag == "meta" and n.attrs.get("http-equiv")], [], "no refresh")
            self.assertNotIn("autofocus", reply.text)
            self.assertNotIn("autoplay", reply.text)

    def test_what_is_in_the_text_and_not_in_colour_alone(self):
        for name, reply in self.each():
            for notice in reply.root.find_all("div"):
                classes = notice.classes()
                if "notice" in classes:
                    first = notice.children[0]
                    self.assertTrue(first.text(), f"{name}: a notice has a title in words")

    def test_every_chart_is_an_image_with_a_sentence_that_says_what_it_shows_and_the_dashed_line_has_a_name(self):
        charts = 0
        for name, reply in self.each():
            for figure in reply.root.find_all("figure"):
                if "chart" not in figure.classes():
                    continue
                self.assertEqual(figure.children[0].tag, "figcaption", f"{name}: a chart is named first")
                svg = figure.find("svg")
                if svg is None:
                    self.assertTrue(figure.find("p", class_="m").text(), f"{name}: a chart with nothing to draw says why")
                    continue
                charts += 1
                self.assertEqual(svg.attrs["role"], "img")
                words = svg.attrs["aria-label"]
                self.assertRegex(words, r"^[A-Z][^<>]{30,}\.$", f"{name}: a sentence")
                self.assertNotRegex(words, r"(?i)^chart\b")
                self.assertEqual(len(svg.find_all("line", class_="thr")), len(svg.find_all("text", class_="thr-t")), f"{name}: a dashed line is named")
        self.assertGreaterEqual(charts, 3, "the gallery has the charts of cost and of use")
        busy = self.pages["busy decisions"].main.find("article", class_="focus")
        self.assertEqual([figure.find("figcaption").text().split(" ")[0] for figure in busy.find_all("figure")], ["Cost", "CPU"], "the card in focus has both charts, the cost first")
        self.assertEqual(len(busy.find_all("line", class_="thr")), 1, "the machine's chart has its idle line")


class TheStyle(unittest.TestCase):
    def test_the_fluent_2_tokens_are_custom_properties_with_a_light_and_a_dark_theme(self):
        light, dark = style_blocks()
        for token in ("colorNeutralBackground1", "colorNeutralForeground1", "colorNeutralStroke1", "colorNeutralStrokeAccessible", "colorBrandBackground", "colorBrandForegroundLink",
                      "colorStrokeFocus1", "colorStrokeFocus2", "colorPaletteRedBackground1", "colorPaletteRedForeground1", "colorPaletteGreenBackground1"):
            self.assertIn(token, light)
            self.assertNotEqual(light[token], dark[token], f"{token} has a dark value")
        for token in ("fontFamilyBase", "fontSizeBase300", "borderRadiusMedium", "strokeWidthThin"):
            self.assertRegex(layout.STYLE, rf"--{token}:")
        self.assertIn("@media (prefers-color-scheme:dark)", layout.STYLE)
        self.assertIn("color-scheme:light dark", layout.STYLE)
        self.assertEqual(set(tokens(layout.STYLE[layout.STYLE.index("@media (prefers-color-scheme:dark)"):layout.STYLE.index("*,*::before")])) - set(light), set())

    def test_the_text_and_the_parts_of_controls_have_enough_contrast_in_both_themes(self):
        light, dark = style_blocks()
        for theme, values in (("light", light), ("dark", dark)):
            for foreground, background, wanted in LIGHT_DARK_PAIRS:
                with self.subTest(theme=theme, foreground=foreground, background=background):
                    self.assertGreaterEqual(contrast(values[foreground], values[background]), wanted)

    def test_there_is_a_block_for_forced_colors_that_uses_the_persons_own_colours(self):
        block = layout.STYLE[layout.STYLE.index("@media (forced-colors:active)"):]
        for word in ("LinkText", "ButtonText", "ButtonFace", "Highlight", "CanvasText"):
            self.assertIn(word, block)

    def test_the_focus_is_visible_and_not_hidden_behind_anything_that_sticks(self):
        self.assertRegex(layout.STYLE, r":focus-visible\{outline:3px solid var\(--colorStrokeFocus2\)")
        self.assertNotIn("position:sticky", layout.STYLE)
        self.assertNotIn("position:fixed", layout.STYLE)
        self.assertNotIn("outline:none", layout.STYLE)
        self.assertNotIn("outline:0", layout.STYLE)

    def test_the_buttons_stack_on_a_narrow_screen(self):
        narrow = layout.STYLE[layout.STYLE.index("@media (max-width:40em)"):layout.STYLE.index("@media (forced-colors")]
        self.assertIn(".actions{flex-direction:column}", narrow)
        self.assertIn(".actions>*{flex:none;width:100%;max-width:none}", narrow)
        self.assertIn("dl.summary{grid-template-columns:1fr}", narrow)

    def test_controls_are_at_least_24_by_24_css_pixels(self):
        for selector, minimum in ((r"\.btn,button\{[^}]*min-height:([0-9.]+)rem", 1.5), (r"input\[type=text\][^{]*\{[^}]*min-height:([0-9.]+)rem", 1.5),
                                  (r"\.choice input\{[^}]*width:([0-9.]+)rem;height:([0-9.]+)rem", 1.5), (r"nav a\{[^}]*min-height:([0-9.]+)rem", 1.5)):
            match = re.search(selector, layout.STYLE)
            self.assertIsNotNone(match, selector)
            for value in match.groups():
                self.assertGreaterEqual(float(value), minimum, selector)

    def test_the_style_has_no_motion_and_loads_nothing(self):
        for word in ("animation", "transition", "@keyframes", "url(", "@import", "@font-face"):
            self.assertNotIn(word, layout.STYLE)

    def test_text_is_sized_in_relative_units(self):
        for size in re.findall(r"font-size:([^;}]+)", layout.STYLE):
            self.assertTrue(size.strip().endswith(("rem", "em", "%")) or size.startswith(("var(", "inherit", ".9em")), size)
        self.assertNotRegex(layout.STYLE, r"font-size:\d+px")


class TheWords(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pages = {name: reply for name, reply in gallery().items() if name != "denied"}

    def test_a_page_asks_the_reader_nothing(self):
        for name, reply in self.pages.items():
            with self.subTest(page=name):
                self.assertNotIn("?", reply.root.find("main").text())

    def test_nothing_is_called_saved_where_money_is_in_question_and_money_is_in_us_dollars(self):
        names = ["GET /history", "GET /me/decisions", "GET /me/activity"] + [name for name in self.pages if name.startswith(("answer ", "begin ", "return "))]
        for name in names:
            with self.subTest(page=name):
                content = self.pages[name].content
                self.assertNotRegex(content, r"\b(?:saved|saves|savings|save)\b", name)
                self.assertNotRegex(content, r"[$€£]|\bEUR\b|\bUSD\b", name)
                self.assertNotRegex(content.replace("US dollars", ""), r"\bdollars?\b", name)

    def test_a_request_page_has_no_note_about_the_currency_and_says_a_saving_only_as_an_estimate(self):
        names = ["GET /ok/plan0001", "GET /ok/plan0005", "GET /why/case0001", "GET /why/case0005", "paused plan", "paused advice", "approved plan", "expired plan", "consumed plan",
                 "failed plan", "answered advice"]
        for name in names:
            with self.subTest(page=name):
                content = self.pages[name].content
                self.assertNotIn("Money is in US dollars", content, name)
                self.assertNotRegex(content, r"[€£]|\bEUR\b|\bUSD\b", name)
                self.assertNotRegex(content, r"(?<!could be )\bsaved\b|\bsaves\b|\bsavings\b", name)
                for found in re.findall(r"\bcould save\b[^.]*", content):
                    self.assertRegex(found, r"^could save about \$", name)

    def test_no_figure_of_speech_and_no_fake_politeness(self):
        for name, reply in self.pages.items():
            text = reply.content.lower()
            for word in ("journey", "magic", "seamless", "supercharge", "unlock", "leverage", "game-changer", "robust", "delight", "oops", "uh-oh", "sorry", "please", "thank you",
                         "happy to help", "great question", "awesome", "simply", "just click", "dive into"):
                self.assertNotIn(word, text, f"{name}: {word}")

    def test_no_page_uses_a_word_that_the_guide_forbids(self):
        """The guide (section 7) says kind, request, finding and "checked again", never family, plan, case, lead, gate, digest or re-check, and never "No figure" or "Talk to a person"."""
        forbidden = re.compile(r"(?<![\w-])(?:family|families|plans?|cases?|leads?|gates?|digests?|re-check(?:s|ed)?|no figure|talk to a person)(?![\w-])", re.I)
        for name, reply in self.pages.items():
            with self.subTest(page=name):
                text = re.sub(r"App Service plans?", "", reply.content)  # the name of an Azure product
                self.assertEqual(forbidden.findall(text), [], name)

    def test_no_page_names_a_runner_a_start_time_or_a_way_to_cancel_an_approval(self):
        for name, reply in self.pages.items():
            with self.subTest(page=name):
                text = reply.content.lower()
                for word in ("runner", "cancel my ok", "the change starts at", "start time", "120 seconds"):
                    self.assertNotIn(word, text)
                self.assertNotIn("/withdraw", reply.text)

    def test_the_footer_has_about_this_page_with_why_the_person_sees_it_and_who_is_responsible_as_plain_text_on_every_page_that_has_a_footer(self):
        for name, reply in self.pages.items():
            with self.subTest(page=name):
                footer = reply.root.find("footer")
                (about,) = footer.find_all("details")
                self.assertEqual(about.find("summary").text(), "About this page")
                text = about.find("p").text()
                self.assertIn("You see this because ", text)
                self.assertRegex(text, r" [A-Z][a-z]+ \([a-z]+@example\.com\) answers for Meternaut\.$")
                self.assertEqual(footer.find_all("a"), [], "no link in the footer")
                self.assertNotIn("Talk to a person", footer.text())

    def test_the_pages_that_show_ai_text_say_so_in_one_quiet_line_and_name_the_models_and_the_others_do_not(self):
        line = "An AI wrote the recommendations on this page, and a person approves every change."
        for name, reply in self.pages.items():
            with self.subTest(page=name):
                footer = reply.root.find("footer")
                paragraphs = [p.text() for p in footer.find_all("p")]
                about = paragraphs[-1]
                if name in NOT_AI:
                    self.assertEqual(len(paragraphs), 1, paragraphs)
                    self.assertNotIn("An AI wrote", footer.text())
                    self.assertTrue(about.startswith("You see this because "), about)
                else:
                    self.assertEqual(paragraphs[0], line)
                    self.assertTrue(about.startswith("The AIs that wrote this are model-detective-x and model-skeptic-y. You see this because "), about)

    def test_a_page_that_refuses_says_what_was_refused_and_never_that_nothing_changed(self):
        refusing = {"refused_code": approval.CHANGED, "refused_state": MESSAGES["refused_state"], "refused_paused": approval.PAUSED, "expired": "It cannot be answered any more.",
                    "duplicate": "You answered this request already. Your first answer stands.", "stopped": MESSAGES["stopped"], "azure_refused": MESSAGES["azure_refused"],
                    "signin_failed": MESSAGES["signin_failed"], "step_up_failed": MESSAGES["step_up_failed"]}
        said = {f"{step} {kind}": text for step in ("answer", "begin", "return") for kind, text in refusing.items()}
        said.update({"no token": "The form is out of date, was used already or has no token.", "413": "A form may hold at most 16 KB.", "415": "A form must be sent as form data.",
                     "405": "Pages are opened with GET and answered with POST.", "GET /nothing": "No page has this address.", "GET /why/nothing": "No finding has this address."})
        for name, sentence in said.items():
            with self.subTest(page=name):
                content = self.pages[name].content
                self.assertIn(sentence, content)
                for phrase in ("nothing has changed", "nothing was changed", "nothing was sent", "nothing is approved"):
                    self.assertNotIn(phrase, content.lower())

    def test_a_request_of_advice_never_talks_of_signing_in_and_never_says_that_it_changes_nothing(self):
        page = self.pages["GET /ok/plan0005"]
        for gone in ("changes nothing in Azure", "Your answer is recorded with your name"):
            self.assertNotIn(gone, page.content)
        self.assertIn("If you answer", page.headings(2))
        for gone in ("sign in to Azure", "Approve and sign in"):
            self.assertNotIn(gone, page.main.text())
        self.assertEqual([b[2] for f in page.forms() for b in f.buttons], ["Worth acting on: show me what to do", "Not worth it: close this request", "Not mine: pass it on", "Ask or tell: record my note", "Decide later: leave it in the list"])


if __name__ == "__main__":
    unittest.main()
