"""Making, reading and editing documents: Word (.docx), Excel (.xlsx), PowerPoint
(.pptx), PDF (read), and plain text formats.

The AI writes content in simple formats a small model gets right:
- Word / PDF / Markdown / HTML: Markdown (# headings, - bullets, 1. numbers,
  **bold**, *italic*, | tables |, ![picture](path))
- PowerPoint: Markdown slides separated by a line with ---; each slide starts
  with "# Title"; "- " bullets (indent with two spaces for sub-points);
  "Notes: …" adds speaker notes; ![picture](path) adds a picture
- Excel / CSV: comma-separated rows (first row = headers), cells starting with =
  are formulas; "## Sheet name" lines start another sheet

Edits never touch the original unless asked: by default a copy named
"<name> (edited).<ext>" is saved next to it; with overwrite, the original is
first backed up to the app's backups folder.
"""

import datetime as _dt
import os
import re
import shutil

TEXT_TYPES = {"txt", "md", "csv", "html", "htm", "json", "xml", "py", "js", "ts", "css", "log", "ini", "yaml",
              "yml", "bat", "ps1", "tsv", "srt"}
KINDS = {"docx": "Word document", "xlsx": "Excel workbook", "pptx": "PowerPoint presentation",
         "pdf": "PDF", "txt": "text file", "md": "Markdown file", "csv": "CSV table", "html": "web page",
         "json": "JSON file"}
ACCENT = (0xE8, 0x73, 0x6C)     # Martin's yarn colour


def ext_of(path):
    return os.path.splitext(path)[1].lower().lstrip(".")


def safe_name(name):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", str(name)).strip().strip(".")
    return name[:80] or "Untitled"


def unique_path(path):
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(path)
    n = 2
    while os.path.exists("%s (%d)%s" % (base, n, ext)):
        n += 1
    return "%s (%d)%s" % (base, n, ext)


# ---- Markdown -----------------------------------------------------------------------------
def parse_markdown(text):
    """-> list of blocks: ("h", level, text) ("p", text) ("ul", level, text) ("ol", level, text)
    ("table", rows) ("img", path, alt) ("hr",)"""
    blocks, table = [], []
    for raw in str(text).replace("\r\n", "\n").split("\n"):
        line = raw.rstrip()
        if line.strip().startswith("|") and line.strip().endswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                table.append(cells)
            continue
        if table:
            blocks.append(("table", table))
            table = []
        stripped = line.strip()
        if not stripped:
            continue
        indent = (len(line) - len(line.lstrip(" "))) // 2
        m = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if m:
            blocks.append(("h", len(m.group(1)), m.group(2).strip()))
            continue
        m = re.match(r"^!\[([^\]]*)\]\(([^)]+)\)$", stripped)
        if m:
            blocks.append(("img", m.group(2).strip(), m.group(1)))
            continue
        if re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", stripped):
            blocks.append(("hr",))
            continue
        m = re.match(r"^[-*+•]\s+(.*)$", stripped)
        if m:
            blocks.append(("ul", min(indent, 3), m.group(1)))
            continue
        m = re.match(r"^\d+[.)]\s+(.*)$", stripped)
        if m:
            blocks.append(("ol", min(indent, 3), m.group(1)))
            continue
        blocks.append(("p", stripped))
    if table:
        blocks.append(("table", table))
    return blocks


def inline_runs(text):
    """'a **b** *c*' -> [(text, bold, italic), …]"""
    out = []
    for part in re.split(r"(\*\*[^*]+\*\*|__[^_]+__|\*[^*]+\*|`[^`]+`)", text):
        if not part:
            continue
        if (part.startswith("**") and part.endswith("**")) or (part.startswith("__") and part.endswith("__")):
            out.append((part[2:-2], True, False))
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            out.append((part[1:-1], False, True))
        elif part.startswith("`") and part.endswith("`"):
            out.append((part[1:-1], False, False))
        else:
            out.append((part, False, False))
    return out


def plain(text):
    return "".join(t for t, _, _ in inline_runs(text))


# ---- Word ------------------------------------------------------------------------------------
def _add_runs(paragraph, text):
    for t, bold, italic in inline_runs(text):
        run = paragraph.add_run(t)
        run.bold = bold or None
        run.italic = italic or None


def _docx_blocks(doc, blocks, base_dir):
    from docx.shared import Inches
    for b in blocks:
        kind = b[0]
        if kind == "h":
            doc.add_heading(plain(b[2]), level=min(b[1], 4) if b[1] > 1 else 1 if len(doc.paragraphs) else 0)
        elif kind == "p":
            _add_runs(doc.add_paragraph(), b[1])
        elif kind in ("ul", "ol"):
            style = ("List Bullet" if kind == "ul" else "List Number") + (" %d" % (b[1] + 1) if b[1] else "")
            try:
                p = doc.add_paragraph(style=style)
            except KeyError:
                p = doc.add_paragraph(style="List Bullet" if kind == "ul" else "List Number")
            _add_runs(p, b[2])
        elif kind == "table":
            rows = b[1]
            cols = max(len(r) for r in rows)
            t = doc.add_table(rows=len(rows), cols=cols)
            t.style = "Table Grid"
            for i, r in enumerate(rows):
                for j in range(cols):
                    cell = t.cell(i, j)
                    cell.text = ""
                    _add_runs(cell.paragraphs[0], r[j] if j < len(r) else "")
                    if i == 0:
                        for run in cell.paragraphs[0].runs:
                            run.bold = True
        elif kind == "img":
            path = _find_image(b[1], base_dir)
            if path:
                doc.add_picture(path, width=Inches(5.5))
            else:
                doc.add_paragraph("[picture not found: %s]" % b[1])
        elif kind == "hr":
            doc.add_paragraph("")


def make_docx(path, markdown, base_dir=None):
    import docx
    from docx.shared import Pt
    doc = docx.Document()
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(11)
    _docx_blocks(doc, parse_markdown(markdown), base_dir)
    doc.save(path)
    return "%d paragraphs" % len(doc.paragraphs)


def read_docx(path, limit=6000):
    import docx
    doc = docx.Document(path)
    lines = []
    body = doc.element.body
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    for child in body.iterchildren():
        tag = child.tag.split("}")[-1]
        if tag == "p":
            p = Paragraph(child, doc)
            text = p.text.strip()
            if not text:
                continue
            sname = (p.style.name or "") if p.style is not None else ""
            m = re.match(r"Heading (\d)", sname)
            if sname == "Title":
                lines.append("# " + text)
            elif m:
                lines.append("#" * int(m.group(1)) + " " + text)
            elif "List" in sname:
                lines.append("- " + text)
            else:
                lines.append(text)
        elif tag == "tbl":
            t = Table(child, doc)
            for row in t.rows:
                lines.append("| " + " | ".join(c.text.strip() for c in row.cells) + " |")
    text = "\n".join(lines)
    return text[:limit] + ("\n…(the rest is cut)" if len(text) > limit else "")


def _replace_in_paragraph(p, find, repl):
    before = p.text
    if find not in before:
        return 0
    wanted = before.replace(find, repl)
    for run in p.runs:                     # simple case: inside one run (keeps all formatting)
        if find in run.text:
            run.text = run.text.replace(find, repl)
    if p.text != wanted and p.runs:        # spread over several runs: put the text in the first run
        for i, run in enumerate(p.runs):
            run.text = wanted if i == 0 else ""
    return before.count(find)


def _all_paragraphs(doc):
    for p in doc.paragraphs:
        yield p
    for t in doc.tables:
        for row in t.rows:
            for cell in row.cells:
                for p in cell.paragraphs:
                    yield p
    for section in doc.sections:
        for part in (section.header, section.footer):
            for p in part.paragraphs:
                yield p


def edit_docx(path, out, replace=(), append="", delete=(), new_content=None, base_dir=None):
    import docx
    if new_content is not None:
        make_docx(out, new_content, base_dir)
        return ["rewrote the whole document"]
    doc = docx.Document(path)
    done = []
    for pair in replace:
        n = sum(_replace_in_paragraph(p, pair["find"], pair.get("replace", "")) for p in _all_paragraphs(doc))
        done.append("replaced %r %d time(s)" % (pair["find"], n))
    for text in delete:
        gone = 0
        for p in list(doc.paragraphs):
            if text and text in p.text:
                p._element.getparent().remove(p._element)
                gone += 1
        done.append("deleted %d paragraph(s) with %r" % (gone, text))
    if append:
        blocks = parse_markdown(append)
        _docx_blocks(doc, blocks, base_dir)
        done.append("added %d block(s)" % len(blocks))
    doc.save(out)
    return done


# ---- Excel -----------------------------------------------------------------------------------
def _value(cell):
    s = str(cell).strip()
    if s.startswith("="):
        return s
    if re.fullmatch(r"-?\d+", s) and len(s) < 16 and not (len(s) > 1 and s.startswith("0")):
        return int(s)
    if re.fullmatch(r"-?\d*[.,]\d+", s):
        return float(s.replace(",", "."))
    if re.fullmatch(r"-?\d+(\.\d+)?%", s):
        return float(s[:-1]) / 100
    return s


def parse_sheets(text):
    """'## Sheet name' sections of CSV rows -> [(name, rows)]"""
    sheets, name, buf = [], "Sheet1", []
    for line in str(text).replace("\r\n", "\n").split("\n"):
        m = re.match(r"^##+\s*(.+)$", line.strip())
        if m:
            if any(r.strip() for r in buf):
                sheets.append((name, buf))
            name, buf = m.group(1).strip()[:31], []
        else:
            buf.append(line)
    if any(r.strip() for r in buf) or not sheets:
        sheets.append((name, buf))
    out = []
    for nm, lines in sheets:
        body = "\n".join(l for l in lines if l.strip())
        delim = "\t" if body.count("\t") > body.count(",") else (";" if body.count(";") > body.count(",") else ",")
        rows = [[_value(c) for c in split_row(line, delim)] for line in body.split("\n")]
        out.append((nm, [r for r in rows if any(str(c).strip() for c in r)]))
    return out


def split_row(line, delim=","):
    """One CSV line -> cells. Like the csv module, but a formula keeps its quotes and
    commas: =IF(A1>1,"big","small") stays one cell even without quotes around it."""
    cells, cur, quoted, depth, formula = [], "", False, 0, False
    i = 0
    while i < len(line):
        ch = line[i]
        if quoted:
            if ch == '"' and not formula and line[i + 1:i + 2] == '"':
                cur += '"'
                i += 1
            elif ch == '"':
                quoted = False
                if formula:
                    cur += ch
            else:
                cur += ch
        elif ch == '"':
            quoted = True
            if formula:
                cur += ch
        elif ch == "=" and not cur.strip():
            formula, cur = True, ch
        elif formula and ch in "()":
            depth += 1 if ch == "(" else -1
            cur += ch
        elif ch == delim and depth <= 0:
            cells.append(cur.strip())
            cur, formula, depth = "", False, 0
        else:
            cur += ch
        i += 1
    cells.append(cur.strip())
    return cells


def _style_sheet(ws, header=True):
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    if header and ws.max_row >= 1:
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="%02X%02X%02X" % ACCENT)
            cell.alignment = Alignment(vertical="center")
        ws.freeze_panes = "A2"
    for col in ws.columns:
        width = max((len(str(c.value)) for c in col if c.value is not None and not str(c.value).startswith("=")),
                    default=6)
        ws.column_dimensions[get_column_letter(col[0].column)].width = min(60, max(8, width + 2))


def make_xlsx(path, text):
    import openpyxl
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    total = 0
    for name, rows in parse_sheets(text):
        ws = wb.create_sheet(_unique_sheet(wb, name))
        for r in rows:
            ws.append(r)
        total += len(rows)
        _style_sheet(ws)
    wb.save(path)
    return "%d sheet(s), %d row(s)" % (len(wb.sheetnames), total)


def _unique_sheet(wb, name):
    name = re.sub(r"[\[\]:*?/\\]", "", name)[:31] or "Sheet"
    base, n = name, 2
    while name in wb.sheetnames:
        name = "%s %d" % (base[:28], n)
        n += 1
    return name


def read_xlsx(path, max_rows=60, max_cols=12):
    import openpyxl
    from openpyxl.utils import get_column_letter
    wb = openpyxl.load_workbook(path, data_only=False)
    try:
        values = openpyxl.load_workbook(path, data_only=True)
    except Exception:
        values = None
    out = []
    for ws in wb.worksheets[:6]:
        out.append("## %s (%d rows × %d columns)" % (ws.title, ws.max_row, ws.max_column))
        cols = min(ws.max_column, max_cols)
        out.append("    | " + " | ".join(get_column_letter(c) for c in range(1, cols + 1)))
        for r in range(1, min(ws.max_row, max_rows) + 1):
            cells = []
            for c in range(1, cols + 1):
                v = ws.cell(r, c).value
                if isinstance(v, str) and v.startswith("=") and values is not None:
                    got = values[ws.title].cell(r, c).value
                    v = "%s (=%s)" % (v, got) if got is not None else v
                cells.append("" if v is None else str(v))
            out.append("%-3d | " % r + " | ".join(cells))
        if ws.max_row > max_rows or ws.max_column > max_cols:
            out.append("…(more cells not shown)")
    return "\n".join(out)


def edit_xlsx(path, out, cells=None, replace=(), append="", delete=(), new_content=None):
    import openpyxl
    if new_content is not None:
        make_xlsx(out, new_content)
        return ["rewrote the whole workbook"]
    wb = openpyxl.load_workbook(path)
    done = []
    for ref, val in (cells or {}).items():
        sheet, _, addr = ref.rpartition("!")
        sheet = sheet.strip("'")
        if sheet and sheet not in wb.sheetnames:
            wb.create_sheet(sheet)
        ws = wb[sheet] if sheet else wb.active
        ws[addr.strip().upper()] = _value(val) if isinstance(val, str) else val
    if cells:
        done.append("set %d cell(s)" % len(cells))
    for pair in replace:
        n = 0
        for ws in wb.worksheets:
            for row in ws.iter_rows():
                for c in row:
                    if isinstance(c.value, str) and pair["find"] in c.value:
                        c.value = _value(c.value.replace(pair["find"], pair.get("replace", "")))
                        n += 1
        done.append("replaced %r in %d cell(s)" % (pair["find"], n))
    for text in delete:
        gone = 0
        for ws in wb.worksheets:
            for r in range(ws.max_row, 0, -1):
                if any(text and isinstance(c.value, str) and text in c.value or c.value == text for c in ws[r]):
                    ws.delete_rows(r)
                    gone += 1
        done.append("deleted %d row(s) with %r" % (gone, text))
    if append:
        for name, rows in parse_sheets(append):
            ws = wb[name] if name in wb.sheetnames else (wb.active if name == "Sheet1" else wb.create_sheet(name))
            for r in rows:
                ws.append(r)
            done.append("added %d row(s) to %s" % (len(rows), ws.title))
    wb.save(out)
    return done


# ---- PowerPoint -------------------------------------------------------------------------------
def _slide_title(text):
    """'Slide 2: Why cats purr' -> 'Why cats purr' (a bare 'Slide 2' stays)."""
    text = plain(text).strip()
    m = re.match(r"^slide\s*\d+\s*[:.)\-–—]\s*(.+)$", text, re.I)
    return m.group(1).strip() if m else text


def parse_slides(text):
    """Slides are separated by --- lines; a heading as big as the slide's title (e.g. the
    next '# …') also starts a new slide, since small models often leave the --- out."""
    slides, cur = [], None
    for raw in str(text).replace("\r\n", "\n").split("\n"):
        line = raw.rstrip()
        if re.fullmatch(r"\s*(-{3,}|={3,})\s*", line):
            if cur and (cur["title"] or cur["points"]):
                slides.append(cur)
            cur = None
            continue
        s = line.strip()
        m = re.match(r"^(#{1,6})\s+(.*)$", s)
        if m and cur is not None and cur["title"] and len(m.group(1)) <= cur["level"]:
            slides.append(cur)
            cur = None
        if cur is None:
            cur = {"title": "", "points": [], "notes": "", "images": [], "level": 6}
        if not s:
            continue
        if m and not cur["title"]:
            cur["title"], cur["level"] = _slide_title(m.group(2)), len(m.group(1))
            continue
        if m:                                   # a smaller heading inside a slide: a bold point
            cur["points"].append((0, "**%s**" % plain(m.group(2))))
            continue
        m = re.match(r"^(notes?|speaker notes?)\s*:\s*(.*)$", s, re.I)
        if m:
            cur["notes"] = (cur["notes"] + " " + m.group(2)).strip()
            continue
        m = re.match(r"^!\[([^\]]*)\]\(([^)]+)\)$", s)
        if m:
            cur["images"].append(m.group(2).strip())
            continue
        indent = (len(line) - len(line.lstrip(" "))) // 2
        m = re.match(r"^(?:[-*+•]|\d+[.)])\s+(.*)$", s)
        cur["points"].append((min(indent, 3), m.group(1) if m else s))
    if cur and (cur["title"] or cur["points"]):
        slides.append(cur)
    return slides


def _style_title(shape, size=None):
    from pptx.dml.color import RGBColor
    from pptx.util import Pt
    for p in shape.text_frame.paragraphs:
        for r in p.runs:
            r.font.color.rgb = RGBColor(0x2B, 0x2F, 0x36)
            r.font.bold = True
            if size:
                r.font.size = Pt(size)


def _add_slides(prs, slides, base_dir):
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Emu, Pt
    W, H = prs.slide_width, prs.slide_height
    for i, s in enumerate(slides):
        title_only = not s["points"] and not s["images"]
        first = len(prs.slides) == 0
        layout = prs.slide_layouts[0 if (first and len(s["points"]) <= 1 and not s["images"]) or title_only else 1]
        slide = prs.slides.add_slide(layout)
        bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, W, Emu(int(H * 0.035)))   # Martin's accent bar
        bar.fill.solid()
        bar.fill.fore_color.rgb = RGBColor(*ACCENT)
        bar.line.fill.background()
        if slide.shapes.title is not None:
            slide.shapes.title.text = s["title"] or " "
            _style_title(slide.shapes.title)
        body = next((ph for ph in slide.placeholders if ph.placeholder_format.idx == 1), None)
        if body is not None:
            tf = body.text_frame
            tf.clear()
            points = s["points"] or []
            for k, (level, text) in enumerate(points):
                p = tf.paragraphs[0] if k == 0 else tf.add_paragraph()
                p.level = level
                for t, bold, italic in inline_runs(text):
                    r = p.add_run()
                    r.text = t
                    r.font.bold = bold or None
                    r.font.italic = italic or None
                    if layout == prs.slide_layouts[1]:
                        r.font.size = Pt(24 - 3 * level if len(points) < 7 else 20 - 2 * level)
            if not points:
                body.element.getparent().remove(body.element)
        for k, img in enumerate(s["images"]):
            path = _find_image(img, base_dir)
            if path:
                if body is not None and s["points"]:
                    body.width = int(W * 0.5)
                    slide.shapes.add_picture(path, int(W * 0.56), int(H * 0.25), width=int(W * 0.4))
                else:
                    slide.shapes.add_picture(path, int(W * 0.15), int(H * 0.25), height=int(H * 0.65))
        if s["notes"]:
            slide.notes_slide.notes_text_frame.text = s["notes"]


def make_pptx(path, text, base_dir=None):
    from pptx import Presentation
    from pptx.util import Inches
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)    # widescreen 16:9
    slides = parse_slides(text)
    if not slides:
        raise ValueError("no slides found - start each slide with '# Title' and separate slides with ---")
    _add_slides(prs, slides, base_dir)
    prs.save(path)
    return "%d slide(s)" % len(slides)


def read_pptx(path, limit=6000):
    from pptx import Presentation
    prs = Presentation(path)
    out = []
    for n, slide in enumerate(prs.slides, 1):
        title = slide.shapes.title.text.strip() if slide.shapes.title is not None and slide.shapes.title.has_text_frame else ""
        out.append("--- Slide %d: %s" % (n, title))
        for shape in slide.shapes:
            if shape.has_text_frame and shape != slide.shapes.title:
                for p in shape.text_frame.paragraphs:
                    t = "".join(r.text for r in p.runs).strip()
                    if t:
                        out.append("  " * p.level + "- " + t)
            if getattr(shape, "has_table", False) and shape.has_table:
                for row in shape.table.rows:
                    out.append("| " + " | ".join(c.text.strip() for c in row.cells) + " |")
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame.text.strip():
            out.append("Notes: " + slide.notes_slide.notes_text_frame.text.strip())
    text = "\n".join(out)
    return text[:limit] + ("\n…(the rest is cut)" if len(text) > limit else "")


def edit_pptx(path, out, replace=(), append="", delete=(), new_content=None, base_dir=None):
    from pptx import Presentation
    if new_content is not None:
        make_pptx(out, new_content, base_dir)
        return ["rewrote the whole presentation"]
    prs = Presentation(path)
    done = []
    for pair in replace:
        n = 0
        for slide in prs.slides:
            for shape in slide.shapes:
                if shape.has_text_frame:
                    for p in shape.text_frame.paragraphs:
                        n += _replace_in_paragraph(p, pair["find"], pair.get("replace", ""))
        done.append("replaced %r %d time(s)" % (pair["find"], n))
    for target in delete:
        ids = prs.slides._sldIdLst
        gone = 0
        for idx in range(len(prs.slides) - 1, -1, -1):
            slide = prs.slides[idx]
            title = slide.shapes.title.text if slide.shapes.title is not None else ""
            if str(target).strip() == str(idx + 1) or (str(target).strip() and str(target).lower() in title.lower()):
                prs.part.drop_rel(ids[idx].rId)
                ids.remove(ids[idx])
                gone += 1
        done.append("deleted %d slide(s) matching %r" % (gone, target))
    if append:
        slides = parse_slides(append)
        _add_slides(prs, slides, base_dir)
        done.append("added %d slide(s)" % len(slides))
    prs.save(out)
    return done


# ---- PDF and text -----------------------------------------------------------------------------
def read_pdf(path, limit=6000):
    try:
        from pypdf import PdfReader
    except ImportError:
        return "error: reading PDFs isn't available"
    reader = PdfReader(path)
    parts = []
    for n, page in enumerate(reader.pages, 1):
        parts.append("--- Page %d\n%s" % (n, (page.extract_text() or "").strip()))
        if sum(len(p) for p in parts) > limit:
            break
    text = "\n".join(parts)
    head = "PDF with %d page(s).\n" % len(reader.pages)
    return head + text[:limit] + ("\n…(the rest is cut)" if len(text) > limit else "")


def read_text(path, limit=6000):
    with open(path, "rb") as f:
        raw = f.read(400_000)
    if b"\x00" in raw[:4000]:
        raise ValueError("that's not a text file")
    for enc in ("utf-8-sig", "cp1251", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    return text[:limit] + ("\n…(the rest is cut)" if len(text) > limit else "")


def edit_text(path, out, replace=(), append="", delete=(), new_content=None):
    if new_content is not None:
        text = new_content
        done = ["rewrote the whole file"]
    else:
        text = read_text(path, limit=10 ** 9)
        done = []
        for pair in replace:
            n = text.count(pair["find"])
            text = text.replace(pair["find"], pair.get("replace", ""))
            done.append("replaced %r %d time(s)" % (pair["find"], n))
        for target in delete:
            lines = text.split("\n")
            keep = [l for l in lines if not (target and target in l)]
            done.append("deleted %d line(s) with %r" % (len(lines) - len(keep), target))
            text = "\n".join(keep)
        if append:
            text = text.rstrip("\n") + "\n" + append.strip("\n") + "\n"
            done.append("added %d line(s)" % (append.count("\n") + 1))
    with open(out, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return done


def _html_inline(t):
    t = t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    t = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: "<b>%s</b>" % (m.group(1) or m.group(2)), t)
    t = re.sub(r"\*(.+?)\*", r"<i>\1</i>", t)
    return re.sub(r"`(.+?)`", r"<code>\1</code>", t)


def markdown_to_html(markdown, title="Document"):
    out, stack = [], []          # stack: the lists that are open (ul/ol), one per indent level

    def close_to(depth):
        while len(stack) > depth:
            out.append("</%s>" % stack.pop())
    for b in parse_markdown(markdown):
        if b[0] in ("ul", "ol"):
            close_to(b[1] + 1)
            if len(stack) == b[1] + 1 and stack[-1] != b[0]:
                close_to(b[1])
            while len(stack) < b[1] + 1:
                out.append("<%s>" % b[0])
                stack.append(b[0])
            out.append("<li>%s</li>" % _html_inline(b[2]))
            continue
        close_to(0)
        if b[0] == "h":
            out.append("<h%d>%s</h%d>" % (b[1], _html_inline(b[2]), b[1]))
        elif b[0] == "p":
            out.append("<p>%s</p>" % _html_inline(b[1]))
        elif b[0] == "table":
            rows = "".join("<tr>%s</tr>" % "".join(("<th>%s</th>" if i == 0 else "<td>%s</td>") % _html_inline(c)
                                                    for c in r) for i, r in enumerate(b[1]))
            out.append("<table border='1' cellspacing='0' cellpadding='5'>%s</table>" % rows)
        elif b[0] == "img":
            out.append('<p><img src="%s" alt="%s" width="480"></p>' % (b[1], _html_inline(b[2])))
        elif b[0] == "hr":
            out.append("<hr>")
    close_to(0)
    return ("<!doctype html>\n<html><head><meta charset='utf-8'><title>%s</title><style>"
            "body{font-family:'Segoe UI',Arial,sans-serif;max-width:800px;margin:40px auto;line-height:1.5;"
            "color:#222}table{border-collapse:collapse}th,td{border:1px solid #bbb;padding:4px 10px}"
            "th{background:#E8736C;color:white}h1,h2,h3{color:#2B2F36}</style></head><body>\n%s\n</body></html>\n"
            % (_html_inline(title), "\n".join(out)))


def _find_image(path, base_dir):
    for p in (path, os.path.join(base_dir or "", path), os.path.expanduser(path)):
        if p and os.path.isfile(p) and ext_of(p) in ("png", "jpg", "jpeg", "gif", "bmp"):
            return p
    return None


# ---- the two entry points the tools use ------------------------------------------------------------
def create(path, kind, content, pdf_writer=None):
    """Writes a new file of `kind` at `path`. Returns a short description."""
    base_dir = os.path.dirname(path)
    if kind == "docx":
        return make_docx(path, content, base_dir)
    if kind == "xlsx":
        return make_xlsx(path, content)
    if kind == "pptx":
        return make_pptx(path, content, base_dir)
    if kind == "pdf":
        if pdf_writer is None:
            raise ValueError("making PDFs needs the app")
        pdf_writer(content, path)
        return "PDF"
    if kind == "html" and "<html" not in content.lower():
        content = markdown_to_html(content, os.path.splitext(os.path.basename(path))[0])
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(content)
    return "%d characters" % len(content)


def read(path):
    kind = ext_of(path)
    if kind == "docx":
        return read_docx(path)
    if kind in ("xlsx", "xlsm"):
        return read_xlsx(path)
    if kind == "pptx":
        return read_pptx(path)
    if kind == "pdf":
        return read_pdf(path)
    return read_text(path)


def edit(path, changes, overwrite=False, backup_dir=None):
    """Applies `changes` (replace/append/delete/cells/new_content) to the file at `path`.
    Returns (saved path, list of what was done)."""
    kind = ext_of(path)
    if overwrite:
        if backup_dir:
            os.makedirs(backup_dir, exist_ok=True)
            stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            shutil.copy2(path, os.path.join(backup_dir, "%s %s" % (stamp, os.path.basename(path))))
        out = path
    else:
        base, ext = os.path.splitext(path)
        out = unique_path(base + " (edited)" + ext)
    replace = [r for r in changes.get("replace") or [] if isinstance(r, dict) and r.get("find")]
    append = changes.get("append") or ""
    delete = [d for d in changes.get("delete") or [] if str(d).strip()]
    new = changes.get("new_content")
    base_dir = os.path.dirname(path)
    if kind == "docx":
        done = edit_docx(path, out, replace, append, delete, new, base_dir)
    elif kind in ("xlsx", "xlsm"):
        done = edit_xlsx(path, out, changes.get("cells"), replace, append, delete, new)
    elif kind == "pptx":
        done = edit_pptx(path, out, replace, append, delete, new, base_dir)
    elif kind in TEXT_TYPES or kind == "":
        done = edit_text(path, out, replace, append, delete, new)
    else:
        raise ValueError("Martin can't edit .%s files" % kind)
    if not done:
        done = ["no changes were asked for"]
    return out, done
