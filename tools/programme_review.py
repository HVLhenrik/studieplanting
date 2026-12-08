"""Collect public HVL evidence and render an assistant-authored programme review."""

from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timezone
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sys
import time
from urllib.error import URLError
from urllib.parse import quote, unquote, urldefrag, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import xml.etree.ElementTree as ET
from zipfile import ZipFile


NKR = ("https://www.nokut.no/norsk-utdanning/"
       "nasjonalt-kvalifikasjonsrammeverk-for-livslang-laring/"
       "nivaa-i-kvalifikasjonsrammeverket/")
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": W}
STATUSES = {"documented", "partial", "not_found", "conflict",
            "not_applicable", "requires_judgement"}
SKIP = {"script", "style", "nav", "noscript"}
BLOCK = {"p", "div", "section", "article", "li", "tr", "dt", "dd", "br",
         "h1", "h2", "h3", "h4", "h5", "h6"}
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input",
        "link", "meta", "param", "source", "track", "wbr"}


def normal(text: str) -> str:
    return " ".join(text.split())


def save_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")


class Node:
    def __init__(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tag = tag
        self.attrs = dict(attrs)
        self.children: list[Node | str] = []

    def nodes(self):
        yield self
        for child in self.children:
            if isinstance(child, Node):
                yield from child.nodes()

    def text(self) -> str:
        if self.tag in SKIP:
            return ""
        return "".join(c.text() if isinstance(c, Node) else c
                       for c in self.children)


class PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("root", [])
        self.stack = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = Node(tag, attrs)
        self.stack[-1].children.append(node)
        if tag not in VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data: str) -> None:
        self.stack[-1].children.append(data)


def parse_page(html: str, url: str) -> dict:
    parser = PageParser()
    parser.feed(html)
    roots = list(parser.root.nodes())
    main = next((n for n in roots if n.tag == "main"), None)
    if main is None:
        main = next((n for n in roots if n.tag == "body"), parser.root)
    parts: list[str] = []
    links: list[dict] = []
    headings: dict[int, str] = {}

    def walk(node: Node) -> None:
        if node.tag in SKIP:
            return
        if re.fullmatch(r"h[1-6]", node.tag):
            level = int(node.tag[1])
            for key in list(headings):
                if key >= level:
                    del headings[key]
            headings[level] = normal(node.text())
        if node.tag == "a" and node.attrs.get("href"):
            links.append({"url": urljoin(url, node.attrs["href"]),
                          "text": normal(node.text()),
                          "context": list(headings.values())})
        if node.tag in BLOCK:
            parts.append("\n")
        if node.tag == "li":
            parts.append("- ")
        for child in node.children:
            if isinstance(child, Node):
                walk(child)
            else:
                parts.append(child)
        if node.tag in BLOCK:
            parts.append("\n")

    walk(main)
    lines = [normal(line) for line in "".join(parts).splitlines() if normal(line)]
    return {"text": "\n".join(lines), "links": links}


def public_url(url: str) -> str:
    url = urldefrag(url)[0]
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or parsed.hostname not in
            {"www.hvl.no", "www.nokut.no"} or parsed.username or parsed.password
            or parsed.port not in {None, 443}):
        raise ValueError(f"Only public HTTPS HVL/NOKUT URLs are supported: {url}")
    return url


class PublicRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        public_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url: str, source_id: str, folder: Path) -> dict:
    source = {"id": source_id, "url": public_url(url),
              "retrieved_at": datetime.now(timezone.utc).isoformat(),
              "status": "error", "text": "", "links": []}
    try:
        request = Request(quote(url, safe=":/%?&=#~@!$'()*+,;-._"),
                          headers={"User-Agent": "HVL-Programme-Review/1.0"})
        with build_opener(PublicRedirects()).open(request, timeout=45) as response:
            source["resolved_url"] = public_url(response.url)
            if response.headers.get_content_type() != "text/html":
                raise ValueError("Expected an HTML webpage")
            raw = response.read(8_000_001)
            if len(raw) > 8_000_000:
                raise ValueError("Page exceeds the 8 MB collection limit")
            html = raw.decode(response.headers.get_content_charset() or "utf-8")
        source.update(parse_page(html, source["resolved_url"]))
        if len(source["text"]) < 100:
            raise ValueError("Page has too little readable content; inspect manually")
        (folder / f"{source_id}.html").write_text(html, encoding="utf-8")
        (folder / f"{source_id}.txt").write_text(source["text"], encoding="utf-8")
        source["status"] = "ok"
        match = re.search(r"Emneplan for studieåret\s+(\d{4}/\d{4})", source["text"])
        source["academic_year"] = match.group(1) if match else None
    except (URLError, TimeoutError, OSError, UnicodeError, ValueError) as error:
        source["error"] = f"{type(error).__name__}: {error}"
        print(f"FETCH ERROR {source_id}: {source['error']}", file=sys.stderr)
    return source


def expected_year(cohort: str, semester: int) -> str:
    term = int(cohort[:4]) * 2 + (cohort[-1] == "h") + semester - 1
    start = term // 2 if term % 2 else term // 2 - 1
    return f"{start}/{start + 1}"


def inventory(source: dict, cohort: str) -> list[dict]:
    courses: dict[str, dict] = {}
    for link in source["links"]:
        match = re.search(r"/studier/studieprogram/emne/([\w-]+)/?$",
                          unquote(urlsplit(link["url"]).path))
        if not match:
            continue
        code = match.group(1)
        semester = re.search(r"Semester:\s*(\d+)", link["text"])
        credits = re.search(r"(\d+(?:[.,]\d+)?)\s*sp\b", link["text"])
        occurrence = {
            "context": link["context"], "label": link["text"],
            "semester": int(semester.group(1)) if semester else None,
            "credits": float(credits.group(1).replace(",", ".")) if credits else None,
        }
        occurrence["expected_academic_year"] = (
            expected_year(cohort, occurrence["semester"]) if semester else None)
        if code not in courses:
            courses[code] = {"code": code, "url": public_url(link["url"]),
                             "occurrences": []}
        courses[code]["occurrences"].append(occurrence)
    if not courses:
        raise ValueError("No courses discovered. Inspect the education plan manually.")
    return list(courses.values())


def collect(args: argparse.Namespace) -> None:
    programme = public_url(args.programme).rstrip("/") + "/"
    if not re.fullmatch(r"\d{4}[hv]", args.cohort):
        raise ValueError("Cohort must look like 2026h or 2026v")
    if not re.fullmatch(r"/studier/studieprogram/[^/]+/", urlsplit(programme).path):
        raise ValueError("Provide the top-level HVL programme URL")
    args.out.mkdir(parents=True, exist_ok=False)
    snapshots = args.out / "sources"
    snapshots.mkdir()
    bundle = {"programme": programme, "cohort": args.cohort, "sources": [],
              "courses": [], "warnings": [
                  "AI draft: internal regulations/guidance not supplied; no legal compliance certification.",
                  "Generic course URLs are current pages, not cohort-pinned versions.",
                  "Public programme page is current marketing information, not a cohort archive.",
              ]}
    urls = [("programme", programme),
            ("study", f"{programme}{args.cohort}/studieplan/"),
            ("education", f"{programme}{args.cohort}/utdanningsplan/"),
            ("nkr", NKR)]
    for source_id, url in urls:
        bundle["sources"].append(fetch(url, source_id, snapshots))
        time.sleep(0.25)
    try:
        education = next(s for s in bundle["sources"] if s["id"] == "education")
        bundle["courses"] = inventory(education, args.cohort)
        for course in bundle["courses"]:
            source = fetch(course["url"], course["code"], snapshots)
            bundle["sources"].append(source)
            for occurrence in course["occurrences"]:
                expected = occurrence["expected_academic_year"]
                actual = source.get("academic_year")
                occurrence["version_note"] = (
                    f"Expected {expected}; published {actual or 'unknown'}. "
                    + ("YEAR MISMATCH." if expected and actual and expected != actual
                       else "Generic URL: cohort version must be confirmed."))
            time.sleep(0.25)
    finally:
        save_json(args.out / "bundle.json", bundle)
    failures = [s["id"] for s in bundle["sources"] if s["status"] != "ok"]
    print(f"Collected {len(bundle['courses'])} unique courses into {args.out}")
    if failures:
        raise ValueError(f"Partial collection; failed sources: {', '.join(failures)}")


def cell_text(cell: ET.Element) -> str:
    return normal(" ".join("".join(t.text or "" for t in p.findall(".//w:t", NS))
                           for p in cell.findall(".//w:p", NS)))


def template_rows(template: Path) -> tuple[ET.Element, list[ET.Element]]:
    with ZipFile(template) as package:
        root = ET.fromstring(package.read("word/document.xml"))
    for table in root.findall(".//w:tbl", NS):
        rows = table.findall("w:tr", NS)
        if rows and [cell_text(c) for c in rows[0].findall("w:tc", NS)][:1] == ["Felt"]:
            if any(len(r.findall("w:tc", NS)) != 3 for r in rows):
                raise ValueError("Expected exactly three cells in each evaluation row")
            return root, rows[1:]
    raise ValueError("Cannot locate the template's three-column evaluation table")


def row_label(row: ET.Element) -> str:
    cells = row.findall("w:tc", NS)
    return cell_text(cells[0]) or cell_text(cells[1])


def outcomes(bundle: dict) -> list[str]:
    study = next(s for s in bundle["sources"] if s["id"] == "study")
    section = re.search(r"Læringsutbytte\s*\n(.*?)(?:\nInnhald(?: og oppbygging)?\s*\n|\Z)",
                        study["text"], re.S)
    return [line[2:] for line in section.group(1).splitlines()
            if line.startswith("- ")] if section else []


def prepare(args: argparse.Namespace) -> None:
    bundle = json.loads(args.bundle.read_text(encoding="utf-8"))
    _, rows = template_rows(args.template)
    path = args.bundle.parent / "review.json"
    if path.exists():
        raise ValueError(f"Refusing to overwrite {path}")
    data = {"summary": "", "rows": [
        {"id": index, "field": row_label(row), "status": "requires_judgement",
         "evidence": "", "comment": "", "citations": []}
        for index, row in enumerate(rows, 1)],
        "reviewed_courses": []}
    save_json(path, data)
    print(f"Prepared {len(rows)} rows: {path}. "
          f"Read and record all {len(bundle['courses'])} course codes in reviewed_courses.")


def validate(bundle: dict, review: dict, rows: list[ET.Element]) -> dict:
    sources = {s["id"]: s for s in bundle["sources"]}
    errors: list[str] = []

    def citation(cite: dict) -> None:
        source = sources.get(cite.get("source"))
        quote = normal(cite.get("quote", ""))
        if not source or source["status"] != "ok":
            errors.append(f"Unavailable citation source: {cite.get('source')}")
        elif not quote or quote not in normal(source["text"]):
            errors.append(f"Quote not found in {source['id']}: {quote[:100]}")

    if not review.get("summary", "").strip():
        errors.append("Review summary is empty")
    actual_rows = review.get("rows", [])
    if [r.get("id") for r in actual_rows] != list(range(1, len(rows) + 1)):
        errors.append("Review rows must match all template row IDs in order")
    for index, row in enumerate(actual_rows):
        label = f"Row {row.get('id')}"
        if index < len(rows) and row.get("field") != row_label(rows[index]):
            errors.append(f"{label}: field label changed")
        if row.get("status") not in STATUSES:
            errors.append(f"{label}: invalid status")
        if not row.get("evidence", "").strip():
            errors.append(f"{label}: evidence is empty")
        if (row.get("status") not in {"documented", "not_applicable"}
                and not row.get("comment", "").strip()):
            errors.append(f"{label}: unresolved finding needs a comment")
        if row.get("status") in {"documented", "partial", "conflict"} and not row.get("citations"):
            errors.append(f"{label}: positive findings require citations")
        for cite in row.get("citations", []):
            citation(cite)
    codes = [c["code"] for c in bundle["courses"]]
    reviews = review.get("courses", [])
    compact = "reviewed_courses" in review
    reviewed_codes = (review["reviewed_courses"] if compact
                      else [c.get("code", "") for c in reviews])
    if sorted(reviewed_codes) != sorted(codes):
        errors.append("Course reviews must cover every discovered course exactly once")
    for course in reviews:
        source = sources.get(course.get("code"))
        if not course.get("comment", "").strip():
            errors.append(f"Empty course review: {course.get('code')}")
        if source and source["status"] == "ok" and not course.get("citations"):
            errors.append(f"Missing course citations: {course.get('code')}")
        for cite in course.get("citations", []):
            citation(cite)
    mapping = review.get("outcome_mapping", [])
    if not compact or "outcome_mapping" in review:
        if not outcomes(bundle):
            errors.append("No programme outcomes extracted; inspect study-plan markup before rendering")
        if [m.get("outcome", {}).get("quote") for m in mapping] != outcomes(bundle):
            errors.append("Outcome mapping must cover every extracted programme outcome in order")
    for item in mapping:
        citation(item["outcome"])
        if item.get("coverage") not in {"direct", "partial", "not_found"}:
            errors.append("Invalid outcome coverage")
        if not item.get("comment", "").strip():
            errors.append("Outcome mapping comment is empty")
        if item.get("coverage") in {"direct", "partial"} and not item.get("support"):
            errors.append("Positive outcome coverage requires supporting course quotations")
        for support in item.get("support", []):
            if support.get("course") not in codes or support.get("source") != support.get("course"):
                errors.append("Outcome support must cite its discovered course")
            citation(support)
    return {"valid": not errors, "errors": errors,
            "template_rows": len(rows), "reviewed_courses": len(reviewed_codes),
            "programme_outcomes": len(mapping) if "outcome_mapping" in review else None,
            "limitations": bundle["warnings"] + [
                "Course checklist records assistant-declared coverage, not proof of reading.",
                "An exhaustive outcome matrix is optional; the assistant must still assess outcome coverage.",
                "Validation checks completeness and quote existence, not semantic accuracy or legal compliance.",
                "Word XML/package checked; visual pagination requires Word or a compatible viewer."]}


def paragraph(text: str, properties: ET.Element | None = None,
              run_properties: ET.Element | None = None) -> ET.Element:
    p = ET.Element(f"{{{W}}}p")
    if properties is not None:
        p.append(deepcopy(properties))
    run = ET.SubElement(p, f"{{{W}}}r")
    if run_properties is not None:
        run.append(deepcopy(run_properties))
    ET.SubElement(run, f"{{{W}}}t").text = text
    return p


def fill_cell(cell: ET.Element, text: str) -> None:
    ppr = cell.find("w:p/w:pPr", NS)
    rpr = cell.find(".//w:rPr", NS)
    for child in list(cell):
        if child.tag != f"{{{W}}}tcPr":
            cell.remove(child)
    for line in text.splitlines() or [""]:
        cell.append(paragraph(line, ppr, rpr))


def citations_text(citations: list[dict]) -> str:
    return "\n".join(f"[{c['source']}] \"{c['quote']}\"" for c in citations)


def render(args: argparse.Namespace) -> None:
    bundle = json.loads(args.bundle.read_text(encoding="utf-8"))
    review = json.loads(args.review.read_text(encoding="utf-8"))
    root, rows = template_rows(args.template)
    report = validate(bundle, review, rows)
    save_json(args.review.parent / "validation.json", report)
    if not report["valid"]:
        raise ValueError("Review validation failed:\n" + "\n".join(report["errors"]))
    output = args.output or args.review.parent / "draft.docx"
    summary_path = output.with_name(output.stem + "-summary.txt")
    evidence_path = output.with_name(output.stem + "-evidence.txt")
    for path in (output, summary_path, evidence_path):
        if path.exists() or path.resolve() == args.template.resolve():
            raise ValueError(f"Refusing to overwrite {path}")
    for row, result in zip(rows, review["rows"]):
        cells = row.findall("w:tc", NS)
        if not cell_text(cells[0]):
            fill_cell(cells[0], result["field"])
        fill_cell(cells[1], result["evidence"])
        fill_cell(cells[2], result["comment"])
    body = root.find("w:body", NS)
    if body is None:
        raise ValueError("Missing Word document body")
    body.insert(0, paragraph(
        f"AI-UTKAST TIL MANUELL KONTROLL | Kull {bundle['cohort']} | "
        "Ikkje ei godkjenning eller stadfesting av regelverksetterleving."))
    annex = ["EVIDENSGRUNNLAG FOR AI-UTKAST", review["summary"], "AVGRENSINGAR",
             *report["limitations"], "KJELDER PER FELT"]
    for result in review["rows"]:
        annex.extend([f"{result['id']}. [{result['status']}] {result['field']}",
                      result["evidence"], result["comment"],
                      citations_text(result["citations"])])
    annex.append("EMNEOVERSIKT OG VERSJONAR")
    sources = {s["id"]: s for s in bundle["sources"]}
    course_reviews = {c["code"]: c for c in review.get("courses", [])}
    for entry in bundle["courses"]:
        course = course_reviews.get(entry["code"])
        annex.append(entry["code"])
        if course is not None:
            annex.append(course["comment"])
        for occurrence in entry["occurrences"]:
            annex.append(" / ".join(occurrence["context"]))
            annex.append(occurrence["label"])
            annex.append(occurrence["version_note"])
        if course is not None:
            annex.append(citations_text(course["citations"]))
    if review.get("outcome_mapping"):
        annex.append("KOPLING MELLOM LÆRINGSUTBYTE I STUDIEPLAN OG EMNE")
    for item in review.get("outcome_mapping", []):
        annex.extend([f"{item['coverage']}: {item['outcome']['quote']}",
                      item["comment"], citations_text(item["support"])])
    annex.append("KJELDEREGISTER")
    for source in sources.values():
        annex.extend([f"[{source['id']}] {source['status']}: {source['url']}",
                      f"Henta: {source['retrieved_at']}",
                      f"Faktisk URL: {source.get('resolved_url', 'ikkje tilgjengeleg')}"])
        if source.get("error"):
            annex.append(source["error"])
    with ZipFile(args.template) as original:
        original_xml = original.read("word/document.xml").decode("utf-8")
        namespaces = dict(re.findall(r'xmlns:([\w]+)="([^"]+)"', original_xml))
        for prefix, uri in namespaces.items():
            ET.register_namespace(prefix, uri)
        xml = ET.tostring(root, encoding="unicode")
        # mc:Ignorable can reference namespaces not otherwise used by elements.
        for prefix, uri in namespaces.items():
            if f"xmlns:{prefix}=" not in xml:
                xml = xml.replace("<w:document ", f'<w:document xmlns:{prefix}="{uri}" ', 1)
        with ZipFile(output, "x") as target:
            for entry in original.infolist():
                target.writestr(entry, xml.encode("utf-8") if entry.filename ==
                                "word/document.xml" else original.read(entry.filename))
    with ZipFile(output) as package:
        if package.testzip():
            raise ValueError("Generated Word package has a CRC failure")
        ET.fromstring(package.read("word/document.xml"))
    summary = "\n\n".join([review["summary"], "LIMITATIONS", *report["limitations"],
                           "FINDINGS", *[
                               f"{r['id']}. [{r['status']}] {r['field']}\n{r['comment']}"
                               for r in review["rows"]]])
    summary_path.write_text(summary + "\n", encoding="utf-8")
    evidence_path.write_text("\n\n".join(annex) + "\n", encoding="utf-8")
    print(f"Validated and rendered: {output}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    collect_parser = commands.add_parser("collect")
    collect_parser.add_argument("--programme", required=True)
    collect_parser.add_argument("--cohort", required=True)
    collect_parser.add_argument("--out", type=Path, required=True)
    prepare_parser = commands.add_parser("prepare")
    render_parser = commands.add_parser("render")
    for command in (prepare_parser, render_parser):
        command.add_argument("--bundle", type=Path, required=True)
        command.add_argument("--template", type=Path, required=True)
    render_parser.add_argument("--review", type=Path, required=True)
    render_parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        {"collect": collect, "prepare": prepare, "render": render}[args.command](args)
    except (ValueError, OSError, ET.ParseError) as error:
        parser.exit(1, f"ERROR: {error}\n")


if __name__ == "__main__":
    main()
