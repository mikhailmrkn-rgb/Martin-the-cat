"""Making, reading and changing Word, Excel, PowerPoint and text files (martin/ai/office.py),
and the create_file / edit_file / view_image tools that use it."""
import os

import pytest

from martin.ai import office, tools

pytest.importorskip("docx")
pytest.importorskip("openpyxl")
pytest.importorskip("pptx")


class Ctx(tools.ToolContext):
    def __init__(self, folder):
        self.folder = str(folder)
        self.opened, self.made = [], []

    def files_folder(self):
        return self.folder

    def backups_folder(self):
        return os.path.join(self.folder, "backups")

    def open_file(self, path):
        self.opened.append(path)
        return True

    def file_made(self, path):
        self.made.append(path)


# ---- Word -----------------------------------------------------------------------------------
def test_word_document_round_trip(tmp_path):
    path = str(tmp_path / "list.docx")
    office.create(path, "docx", "# Shopping list\n\nBuy **milk** and *eggs*.\n\n## Fruit\n- apples\n  - green\n"
                                "1. first\n\n| Item | Price |\n|---|---|\n| milk | 1.20 |")
    text = office.read(path)
    assert text.splitlines()[:3] == ["# Shopping list", "Buy milk and eggs.", "## Fruit"]
    assert "- apples" in text and "- green" in text and "| milk | 1.20 |" in text
    import docx
    runs = docx.Document(path).paragraphs[1].runs
    assert [r.text for r in runs if r.bold] == ["milk"] and [r.text for r in runs if r.italic] == ["eggs"]


def test_word_edit_keeps_the_original_and_replaces_once(tmp_path):
    path = str(tmp_path / "list.docx")
    office.create(path, "docx", "# List\n- milk\n- eggs\n- old stuff\n\n| Item |\n|---|\n| milk |")
    out, done = office.edit(path, {"replace": [{"find": "milk", "replace": "oat milk"}],
                                   "delete": ["old stuff"], "append": "## Notes\n- bring bags"})
    assert out == str(tmp_path / "list (edited).docx")
    text = office.read(out)
    assert text.count("oat milk") == 2 and "oat oat" not in text      # the replacement contains the word
    assert "old stuff" not in text and "## Notes" in text and "- bring bags" in text
    assert "oat milk" not in office.read(path)                         # the original is untouched
    assert done[0] == "replaced 'milk' 2 time(s)"


def test_word_replace_across_formatting_runs(tmp_path):
    import docx
    path = str(tmp_path / "a.docx")
    d = docx.Document()
    p = d.add_paragraph()
    p.add_run("Dear Mr ")
    p.add_run("Smi").bold = True
    p.add_run("th,")
    d.save(path)
    out, _ = office.edit(path, {"replace": [{"find": "Mr Smith", "replace": "Ms Jones"}]})
    assert docx.Document(out).paragraphs[0].text == "Dear Ms Jones,"


# ---- Excel ------------------------------------------------------------------------------------
def test_csv_rows_keep_formulas_and_quotes():
    sheets = office.parse_sheets('Item,Qty,Note\nmilk,2,=IF(B2>1,"many","one")\n"Smith, John",5%,=SUM(B2,B3)\n'
                                 '## Totals\nx;y\n1,5;2')
    assert sheets[0][0] == "Sheet1"
    assert sheets[0][1][1] == ["milk", 2, '=IF(B2>1,"many","one")']
    assert sheets[0][1][2] == ["Smith, John", 0.05, "=SUM(B2,B3)"]
    assert sheets[1] == ("Totals", [["x", "y"], [1.5, 2]])


def test_spreadsheet_create_read_and_edit(tmp_path):
    import openpyxl
    path = str(tmp_path / "budget.xlsx")
    office.create(path, "xlsx", "Item,Price\nrent,900\nfood,=150*2\ncat toys,25\n## Summary\nTotal,=SUM(Sheet1!B2:B4)")
    wb = openpyxl.load_workbook(path)
    assert wb.sheetnames == ["Sheet1", "Summary"]
    ws = wb["Sheet1"]
    assert ws["A1"].font.bold and ws.freeze_panes == "A2" and ws["B3"].value == "=150*2"
    text = office.read(path)
    assert "## Sheet1 (4 rows × 2 columns)" in text and "2   | rent | 900" in text
    out, done = office.edit(path, {"cells": {"B2": "950", "Summary!B3": "note"}, "delete": ["cat toys"],
                                   "append": "phone,30"})
    ws = openpyxl.load_workbook(out)["Sheet1"]
    assert ws["B2"].value == 950 and [c.value for c in ws[4]] == ["phone", 30]
    assert all(r[0].value != "cat toys" for r in ws.iter_rows())
    assert openpyxl.load_workbook(out)["Summary"]["B3"].value == "note"


# ---- PowerPoint --------------------------------------------------------------------------------
def test_presentation_create_read_and_edit(tmp_path):
    from pptx import Presentation
    path = str(tmp_path / "cats.pptx")
    office.create(path, "pptx", "# Why cats?\nA short talk\n---\n# Reasons\n- soft\n- purr\n  - loudly\n"
                                "Notes: smile\n---\n# The end")
    prs = Presentation(path)
    assert len(prs.slides) == 3 and prs.slide_width > prs.slide_height
    assert prs.slides[1].notes_slide.notes_text_frame.text == "smile"
    text = office.read(path)
    assert "--- Slide 2: Reasons" in text and "  - loudly" in text
    out, done = office.edit(path, {"replace": [{"find": "soft", "replace": "very soft"}], "delete": ["3"],
                                   "append": "# Questions?\n- ask away"})
    text = office.read(out)
    assert "- very soft" in text and "very very" not in text
    assert "The end" not in text and "--- Slide 3: Questions?" in text


def test_slides_need_content(tmp_path):
    with pytest.raises(ValueError):
        office.create(str(tmp_path / "x.pptx"), "pptx", "   ")


# ---- text, HTML --------------------------------------------------------------------------------
def test_text_files_and_html(tmp_path):
    path = str(tmp_path / "todo.txt")
    office.create(path, "txt", "wash cat\nfeed cat\n")
    out, _ = office.edit(path, {"replace": [{"find": "wash", "replace": "brush"}], "delete": ["feed"],
                                "append": "play"})
    assert open(out, encoding="utf-8").read() == "brush cat\nplay\n"
    html = office.markdown_to_html("# T\n- a\n  - b\n- c\n1. x")
    assert "<ul>\n<li>a</li>\n<ul>\n<li>b</li>\n</ul>\n<li>c</li>\n</ul>\n<ol>\n<li>x</li>\n</ol>" in html
    page = str(tmp_path / "p.html")
    office.create(page, "html", "# Hello\n- **bold**")
    assert "<b>bold</b>" in open(page, encoding="utf-8").read()


def test_overwrite_keeps_a_backup(tmp_path):
    path = str(tmp_path / "n.md")
    office.create(path, "md", "hello")
    out, _ = office.edit(path, {"append": "world"}, overwrite=True, backup_dir=str(tmp_path / "bk"))
    assert out == path and open(path, encoding="utf-8").read() == "hello\nworld\n"
    (backup,) = os.listdir(tmp_path / "bk")
    assert backup.endswith(" n.md") and open(tmp_path / "bk" / backup, encoding="utf-8").read() == "hello"


# ---- the tools -----------------------------------------------------------------------------------
def test_create_file_tool(tmp_path):
    ctx = Ctx(tmp_path)
    out = tools.execute("create_file", {"file_type": "word", "name": "Shopping list.docx",
                                        "content": "# Shopping\n- milk"}, ctx)
    path = str(tmp_path / "Shopping list.docx")
    assert out.startswith("Made %s" % path) and "opened it" in out
    assert ctx.opened == [path] and ctx.made == [path]
    again = tools.execute("create_file", {"file_type": "docx", "name": "Shopping list", "content": "x"}, ctx)
    assert "Shopping list (2).docx" in again                     # never overwrites
    rows = tools.execute("create_file", {"file_type": "xlsx", "name": "t", "open": False,
                                         "content": [["Name", "Note"], ["Bo", "a, b"]]}, ctx)
    assert "opened" not in rows and "| Bo | a, b" in office.read(str(tmp_path / "t.xlsx"))
    assert tools.execute("create_file", {"file_type": "exe", "name": "x", "content": "x"}, ctx).startswith("error")
    assert tools.execute("create_file", {"file_type": "pdf", "name": "x", "content": "x"}, ctx).startswith("error")


def test_edit_file_tool(tmp_path):
    ctx = Ctx(tmp_path)
    path = str(tmp_path / "plan.docx")
    office.create(path, "docx", "Meet at 5pm")
    out = tools.execute("edit_file", {"path": path, "replace": {"5pm": "6pm"}}, ctx)
    edited = str(tmp_path / "plan (edited).docx")
    assert out.startswith("Saved %s" % edited) and "6pm" in office.read(edited)
    tools.execute("edit_file", {"path": edited, "replace": [["6pm", "7pm"]], "open": False}, ctx)
    assert "7pm" in office.read(edited) and not os.path.exists(str(tmp_path / "plan (edited) (edited).docx"))
    assert "5pm" in office.read(path) and len(ctx.opened) == 1
    assert tools.execute("edit_file", {"path": path}, ctx).startswith("error: say what to change")
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    assert "create_file" in tools.execute("edit_file", {"path": str(pdf), "append": "x"}, ctx)


def test_pictures_are_shown_to_the_model(tmp_path):
    ctx = Ctx(tmp_path)
    pic = tmp_path / "maths.png"
    pic.write_bytes(b"\x89PNG\r\n\x1a\n")
    for name in ("view_image", "read_file"):
        out = tools.execute(name, {"path": str(pic)}, ctx)
        assert out.images == [str(pic)] and "maths.png" in out
    assert tools.execute("view_image", {"path": str(tmp_path / "nope.png")}, ctx).startswith("error")
    assert not hasattr(tools.execute("calculate", {"expression": "1+1"}, ctx), "images")


def test_dry_run_still_runs_chosen_tools(tmp_path):
    ctx = Ctx(tmp_path)
    ctx.dry_run, ctx.real_tools = True, ("create_file",)
    assert tools.execute("create_file", {"file_type": "txt", "name": "a", "content": "b"}, ctx).startswith("Made")
    assert tools.execute("write_note", {"title": "a", "text": "b"}, ctx).startswith("(dry run)")


def test_slides_without_separators():
    """What the real model wrote in the Windows test: '# Slide N' headings and no --- lines."""
    slides = office.parse_slides("# Slide 1\nCats are independent.\n\n# Slide 2: Affection\nThey cuddle.\n## Also\n"
                                 "- purring\n\n# Slide 3\nThey purr.\nNotes: smile")
    assert [s["title"] for s in slides] == ["Slide 1", "Affection", "Slide 3"]
    assert slides[1]["points"] == [(0, "They cuddle."), (0, "**Also**"), (0, "purring")]
    assert slides[2]["notes"] == "smile"
    assert len(office.parse_slides("# A\n- a\n---\n# B\n## b2\n---\n# C")) == 3
