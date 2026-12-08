import argparse
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET
from zipfile import ZipFile


SPEC = importlib.util.spec_from_file_location(
    "programme_review", Path(__file__).parents[1] / "tools" / "programme_review.py")
assert SPEC and SPEC.loader
workflow = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(workflow)


class WorkflowTests(unittest.TestCase):
    def test_inventory_preserves_repeated_pathway_occurrences(self):
        page = workflow.parse_page("""
        <main><h3>Fellesemne</h3><h4>Obligatoriske emner</h4>
        <a href="/studier/studieprogram/emne/GE406">GE406 Grunnkurs
        <span>Semester: 1</span> <span>10 sp</span></a>
        <h3>Valfag</h3><h4>Path A</h4><h5>Obligatoriske emner</h5>
        <a href="/studier/studieprogram/emne/PL433">PL433 Plan Semester: 5 10 sp</a>
        <h4>Path B</h4><h5>Obligatoriske emner</h5>
        <a href="/studier/studieprogram/emne/PL433">PL433 Plan Semester: 6 10 sp</a>
        </main>""", "https://www.hvl.no/")
        courses = workflow.inventory(page, "2026h")
        self.assertEqual(len(courses), 2)
        self.assertEqual(len(courses[1]["occurrences"]), 2)
        self.assertIn("Path B", courses[1]["occurrences"][1]["context"])
        self.assertEqual(courses[1]["occurrences"][0]["expected_academic_year"], "2028/2029")
        self.assertEqual(workflow.expected_year("2026v", 1), "2025/2026")
        self.assertEqual(workflow.expected_year("2026v", 2), "2026/2027")
        with self.assertRaisesRegex(ValueError, "No courses"):
            workflow.inventory({"links": []}, "2026h")

    def test_page_excludes_navigation_but_keeps_hidden_descriptors(self):
        page = workflow.parse_page("""
        <body><nav>Navigation</nav><main><h1>Title</h1>
        <script>ignore()</script><aside><p>Undervisningsspråk: Norsk</p></aside>
        <section hidden><h2>Nivå 6.2</h2><ul><li>har brei kunnskap</li></ul></section>
        <footer><p>Programme contact</p></footer>
        </main><footer>Footer</footer></body>""", "https://www.nokut.no/")
        self.assertEqual(page["text"],
                         "Title\nUndervisningsspråk: Norsk\nNivå 6.2\n"
                         "- har brei kunnskap\nProgramme contact")
        for url in ("http://www.hvl.no/", "https://evil.example/", "https://www.hvl.no:8443/"):
            with self.assertRaises(ValueError):
                workflow.public_url(url)

    def fixture(self, folder):
        template = folder / "template.docx"
        xml = f"""<w:document xmlns:w="{workflow.W}"
        xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"
        xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml"
        mc:Ignorable="w14"><w:body><w:tbl>
        <w:tr><w:tc><w:p><w:r><w:t>Felt</w:t></w:r></w:p></w:tc>
        <w:tc/><w:tc/></w:tr><w:tr>
        <w:tc><w:p><w:r><w:t>Name</w:t></w:r></w:p></w:tc>
        <w:tc><w:tcPr><w:tcW w:w="4000"/></w:tcPr><w:p/></w:tc>
        <w:tc><w:p/></w:tc></w:tr></w:tbl><w:sectPr/></w:body></w:document>"""
        with ZipFile(template, "w") as archive:
            archive.writestr("word/document.xml", xml)
            archive.writestr("word/styles.xml", b"unchanged styles")
        cite = {"source": "GE406", "quote": "No permitted aids"}
        bundle = {"cohort": "2026h", "warnings": ["generic URL"],
                  "courses": [{"code": "GE406", "occurrences": [{
                      "context": ["Common"], "label": "GE406",
                      "version_note": "Expected 2026/2027; published 2025/2026. YEAR MISMATCH."}]}],
                  "sources": [
                      {"id": "study", "text": "Læringsutbytte\n- can map\nInnhald\nOther",
                       "status": "ok", "url": "https://www.hvl.no/study",
                       "retrieved_at": "today"},
                      {"id": "GE406", "text": "can map. No permitted aids",
                       "status": "ok", "url": "https://www.hvl.no/course",
                       "retrieved_at": "today"}]}
        review = {"summary": "Draft summary", "rows": [
            {"id": 1, "field": "Name", "status": "documented",
             "evidence": "Extracted text", "comment": "Human review", "citations": [cite]}],
            "courses": [{"code": "GE406", "comment": "Reviewed", "citations": [cite]}],
            "outcome_mapping": [{"outcome": {"source": "study", "quote": "can map"},
                                 "coverage": "direct", "comment": "Supports mapping",
                                 "support": [{"source": "GE406", "course": "GE406",
                                              "quote": "can map"}]}]}
        return template, bundle, review

    def test_validation_rejects_missing_courses_fabricated_quotes_and_outcomes(self):
        with tempfile.TemporaryDirectory() as directory:
            template, bundle, review = self.fixture(Path(directory))
            _, rows = workflow.template_rows(template)
            self.assertTrue(workflow.validate(bundle, review, rows)["valid"])
            broken = deepcopy(review)
            broken["courses"] = []
            broken["rows"][0]["citations"][0]["quote"] = "invented"
            broken["outcome_mapping"] = []
            report = workflow.validate(bundle, broken, rows)
            self.assertFalse(report["valid"])
            self.assertEqual(len(report["errors"]), 3)

    def test_routine_rows_can_have_no_comment_but_issues_need_one(self):
        with tempfile.TemporaryDirectory() as directory:
            template, bundle, review = self.fixture(Path(directory))
            _, rows = workflow.template_rows(template)
            review["rows"][0]["comment"] = ""
            self.assertTrue(workflow.validate(bundle, review, rows)["valid"])
            review["rows"][0]["status"] = "partial"
            self.assertIn("Row 1: unresolved finding needs a comment",
                          workflow.validate(bundle, review, rows)["errors"])

    def test_compact_review_preparation_validation_and_rendering(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            template, bundle, detailed = self.fixture(folder)
            bundle_path = folder / "bundle.json"
            workflow.save_json(bundle_path, bundle)
            workflow.prepare(argparse.Namespace(bundle=bundle_path, template=template))
            review_path = folder / "review.json"
            prepared = json.loads(review_path.read_text(encoding="utf-8"))
            self.assertEqual(prepared["reviewed_courses"], [])
            self.assertNotIn("courses", prepared)
            self.assertNotIn("outcome_mapping", prepared)
            compact = {"summary": detailed["summary"], "rows": detailed["rows"],
                       "reviewed_courses": ["GE406"]}
            _, rows = workflow.template_rows(template)
            self.assertTrue(workflow.validate(bundle, compact, rows)["valid"])
            for codes in ([], ["GE406", "GE406"], ["UNKNOWN"]):
                compact["reviewed_courses"] = codes
                self.assertIn("Course reviews must cover every discovered course exactly once",
                              workflow.validate(bundle, compact, rows)["errors"])
            compact["reviewed_courses"] = ["GE406"]
            compact["rows"][0]["citations"][0]["quote"] = "invented"
            self.assertFalse(workflow.validate(bundle, compact, rows)["valid"])
            compact["rows"][0]["citations"][0]["quote"] = "No permitted aids"
            workflow.save_json(review_path, compact)
            workflow.render(argparse.Namespace(bundle=bundle_path, review=review_path,
                                              template=template, output=None))
            with ZipFile(folder / "draft.docx") as archive:
                root = ET.fromstring(archive.read("word/document.xml"))
                self.assertIn("Human review", " ".join(
                    t.text or "" for t in root.findall(".//w:t", workflow.NS)))
            evidence = (folder / "draft-evidence.txt").read_text(encoding="utf-8")
            for text in ("YEAR MISMATCH", "https://www.hvl.no/course", "No permitted aids"):
                self.assertIn(text, evidence)
            self.assertNotIn("direct: can map", evidence)

    def test_renderer_preserves_package_template_properties_and_namespace(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            template, bundle, review = self.fixture(folder)
            original = template.read_bytes()
            workflow.save_json(folder / "bundle.json", bundle)
            workflow.save_json(folder / "review.json", review)
            args = argparse.Namespace(bundle=folder / "bundle.json",
                                      review=folder / "review.json",
                                      template=template, output=None)
            workflow.render(args)
            self.assertEqual(template.read_bytes(), original)
            with ZipFile(folder / "draft.docx") as archive:
                self.assertEqual(archive.read("word/styles.xml"), b"unchanged styles")
                xml = archive.read("word/document.xml")
                self.assertIn(b"xmlns:w14=", xml)
                root = ET.fromstring(xml)
                self.assertIsNotNone(root.find(".//w:tcW", workflow.NS))
                content = " ".join(t.text or "" for t in root.findall(".//w:t", workflow.NS))
                for expected in ("AI-UTKAST", "Extracted text", "Human review"):
                    self.assertIn(expected, content)
                for omitted in ("YEAR MISMATCH", "https://www.hvl.no/course",
                                "No permitted aids", "direct: can map",
                                "documented", "EMNEVIS GJENNOMGANG"):
                    self.assertNotIn(omitted, content)
                self.assertEqual(content.count("AI-UTKAST"), 1)
            evidence = (folder / "draft-evidence.txt").read_text(encoding="utf-8")
            for expected in ("YEAR MISMATCH", "https://www.hvl.no/course",
                             "No permitted aids", "direct: can map",
                             "1. [documented] Name"):
                self.assertIn(expected, evidence)
            with self.assertRaisesRegex(ValueError, "overwrite"):
                workflow.render(args)
            validation = json.loads((folder / "validation.json").read_text())
            self.assertEqual(validation["template_rows"], 1)


if __name__ == "__main__":
    unittest.main()
