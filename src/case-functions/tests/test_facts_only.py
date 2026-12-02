"""AGENTS.md rule 43: every sentence that a person reads states a fact, and none says what Meternaut does or does not do.

The phrases below are the ones that the owner threw out on 2026-12-02, reading the page of a request to delete a disconnected private endpoint ("No [expletive] truth statements. Just facts."), and the
sentences of the same kinds. The scan reads every string of `cases/` (the docstrings and the comments are not read, and neither are the instructions of the AI agents, which are no text of a page) and
fails when one of them is there. A phrase that is named here is never added to a page, a card, a letter or a message again; a sentence of another shape that does the same is a reason to add its phrase.
"""
import ast
import re
import unittest

from support import APP_ROOT

CASES = APP_ROOT / "cases"
NOT_TEXT = {"agents.py"}  # the instructions of the AI agents are no words of a page

BANNED = {
    "says that nothing else changes": r"nothing else (changes|is changed|will change)",
    "says that nothing was changed": r"\bnothing (was|is|has been|will be|has) (changed|approved|recorded|saved|started|sent)\b",
    "says that nothing changes": r"\b(nothing changes|changes nothing|changed nothing|nothing has changed)\b",
    "says that an answer approves nothing": r"\bapproves nothing\b",
    "says that nothing is asked of you": r"\bnothing is asked of you\b",
    "says that Meternaut holds no right": r"\bholds? no (right|permission)\b|\bno right of its own\b",
    "says whose rights make the change": r"\b(your|their|the person's) own (azure )?(permissions|rights)\b",
    "narrates what happens right before the change": r"\bright before it (acts|deletes|changes|makes|writes)\b",
    "says that the wording was not checked": r"\bdid not check the wording\b|\bchecked the wording\b",
    "says what Meternaut did or did not check": r"\bmeternaut (did not|does not|has not|never|only) check\b|\bmeternaut checked\b",
    "says that an answer is recorded with a name": r"\brecorded with your name\b|\brecords it with your name\b",
    "says who was asked first": r"\bwho were asked\b|\basked first\b|\bwas asked first\b",
    "says who makes the change": r"\bmeternaut makes (the|this|that|one|a) change\b|\bmeternaut makes the change\b",
    "sets the AI against Meternaut": r"\bwhat the (second )?ai says( you could do)?\.?$|\bwhat the second ai doubts\b",
}


def strings(path) -> list[tuple[int, str]]:
    """The strings of a module that are not docstrings, with their line: an f-string is one string, with `{}` where a value goes, and each piece of it and each string inside its braces is one too."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docstrings = {id(node.body[0].value) for node in ast.walk(tree)
                  if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)) and node.body and isinstance(node.body[0], ast.Expr)}
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
            found.append((node.lineno, " ".join(node.value.split())))
        elif isinstance(node, ast.JoinedStr):
            found.append((node.lineno, " ".join("".join(part.value if isinstance(part, ast.Constant) and isinstance(part.value, str) else "{}" for part in node.values).split())))
    return found


class FactsOnly(unittest.TestCase):
    def test_no_string_of_the_app_says_what_the_owner_threw_out(self):
        hits = set()
        for path in sorted(CASES.rglob("*.py")):
            if path.name in NOT_TEXT:
                continue
            for line, text in strings(path):
                for name, pattern in BANNED.items():
                    if re.search(pattern, text, re.IGNORECASE):
                        hits.add(f"{path.relative_to(CASES)}:{line}: {name}: {text[:140]}")
        self.assertEqual([], sorted(hits), "rule 43: a sentence states a fact. Say the outcome, the source or what is assumed, and no more")

    def test_each_phrase_catches_the_sentence_that_it_is_for(self):
        sentences = {
            "says that nothing else changes": "Nothing else changes.",
            "says that nothing was changed": "Nothing was changed. The request is closed.",
            "says that nothing changes": "Meternaut changes nothing in Azure.",
            "says that an answer approves nothing": "It approves nothing, and Meternaut does not answer yet.",
            "says that nothing is asked of you": "These findings are held back, so nothing is asked of you.",
            "says that Meternaut holds no right": "Meternaut holds no right of its own to change anything.",
            "says whose rights make the change": "Meternaut makes the change, with your own permissions.",
            "narrates what happens right before the change": "Right before it acts, Meternaut reads the private endpoint again.",
            "says that the wording was not checked": "What the AI says. Meternaut did not check the wording.",
            "says what Meternaut did or did not check": "The bill shows 1,440 hours, and Meternaut checked that number.",
            "says that an answer is recorded with a name": "Your answer is recorded with your name.",
            "says who was asked first": "It is with the people who were asked first.",
            "says who makes the change": "Meternaut makes the change.",
            "sets the AI against Meternaut": "What the AI says you could do.",
        }
        self.assertEqual(set(sentences), set(BANNED), "every phrase has a sentence here")
        for name, sentence in sentences.items():
            with self.subTest(name):
                self.assertRegex(sentence, re.compile(BANNED[name], re.IGNORECASE))

    def test_the_scan_reads_an_f_string_and_the_strings_in_its_braces_and_not_a_docstring(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as folder:
            sample = Path(folder) / "sample.py"
            sample.write_text('"""Nothing was changed."""\n\n\ndef say(x):\n    """Nothing else changes."""\n    return f"{x}. {\'Nothing has changed.\' if x else \'\'}"\n', encoding="utf-8")
            texts = [text for _, text in strings(sample)]
        self.assertIn("{}. {}", texts, "the f-string is read, with a mark where a value goes")
        self.assertIn("Nothing has changed.", texts, "and the string in its braces")
        self.assertNotIn("Nothing was changed.", texts, "the docstring of the module is not read")
        self.assertNotIn("Nothing else changes.", texts, "and neither is the docstring of a function")
