"""Reading Excel, PowerPoint and Word files and Drive folders (from a fake Google Drive and the sandbox)."""
from __future__ import annotations

import io
import zipfile
from types import SimpleNamespace

import pytest

from mcp_servers.workspace_mcp import backends as ws
from mcp_servers.workspace_mcp.extract import ExtractError, text_of


def xlsx_bytes() -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws1 = wb.active
    ws1.title = "Payroll"
    ws1.append(["Name", "Salary", "Tax"])
    ws1.append(["Sara Khan", 150000, "=B2*0.04"])
    ws1.append([None, None, None])
    ws1.append(["Omar Farooq", 300000, 34666.67])
    wb.create_sheet("Notes").append(["Approved by Finance"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def pptx_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n, words in ((2, "Next steps"), (1, "Quarterly review")):
            z.writestr(f"ppt/slides/slide{n}.xml",
                       f'<p:sld><a:p><a:r><a:t>{words}</a:t></a:r></a:p><a:p><a:r><a:t>Slide {n} body</a:t></a:r></a:p>'
                       "</p:sld>")
    return buf.getvalue()


def docx_bytes() -> bytes:
    from docx import Document

    d = Document()
    d.add_paragraph("Employment contract for Sara Khan")
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def test_excel_powerpoint_and_word_are_read():
    text, how = text_of(xlsx_bytes(), "payroll.xlsx")
    assert how == "xlsx" and "## Sheet: Payroll" in text and "Sara Khan | 150000" in text
    assert "Omar Farooq | 300000 | 34666.67" in text and "## Sheet: Notes" in text and "| |" not in text
    text, how = text_of(pptx_bytes(), "review.pptx")
    assert how == "pptx" and text.index("Quarterly review") < text.index("Next steps")  # slide order, not file order
    text, how = text_of(docx_bytes(), "contract.docx")
    assert how == "docx" and "Sara Khan" in text
    with pytest.raises(ExtractError, match="Excel"):
        text_of(b"\x00\x01", "photo.heic")


class Req:
    def __init__(self, v):
        self.v = v

    def execute(self, num_retries=0):
        return self.v


class FakeFiles:
    def __init__(self, files, blobs):
        self.files, self.blobs = files, blobs

    def get(self, fileId, fields=None):  # noqa: N803 - Google's argument names
        return Req(self.files[fileId])

    def get_media(self, fileId):  # noqa: N803
        return Req(self.blobs[fileId])

    def list(self, q, pageSize=50, pageToken=None, fields=None, orderBy=None):  # noqa: N803
        parent = q.split("'")[1]
        return Req({"files": [f for f in self.files.values() if f.get("parent") == parent]})


def drive(files, blobs):
    d = ws.GoogleDrive.__new__(ws.GoogleDrive)
    d.svc = SimpleNamespace(files=lambda: FakeFiles(files, blobs))
    return d


def test_google_drive_reads_office_files_and_lists_folders():
    files = {
        "f1": {"id": "f1", "name": "Finance", "mimeType": ws.FOLDER_MIME},
        "x1": {"id": "x1", "name": "Payroll Dec.xlsx", "size": "9000", "parent": "f1",
               "mimeType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"},
        "p1": {"id": "p1", "name": "Review.pptx", "parent": "f1",
               "mimeType": "application/vnd.openxmlformats-officedocument.presentationml.presentation"},
        "i1": {"id": "i1", "name": "logo.png", "mimeType": "image/png"},
    }
    d = drive(files, {"x1": xlsx_bytes(), "p1": pptx_bytes()})
    r = d.read("x1")
    assert r.extracted_from == "xlsx" and "Sara Khan | 150000" in r.text
    assert d.read("p1").extracted_from == "pptx"
    folder = d.read("f1")
    assert folder.extracted_from == "folder" and "Folder 'Finance' contains 2 item(s)" in folder.text
    assert "Payroll Dec.xlsx (an Excel workbook, id x1)" in folder.text
    with pytest.raises(ws.WorkspaceError, match="'logo.png' is an image"):
        d.read("i1")


def test_sandbox_drive_reads_office_files(tmp_path, monkeypatch):
    (tmp_path / "drive" / "Finance").mkdir(parents=True)
    (tmp_path / "drive" / "Finance" / "Budget.xlsx").write_bytes(xlsx_bytes())
    monkeypatch.setenv("WORKSPACE_SANDBOX_DIR", str(tmp_path))
    monkeypatch.setenv("WORKSPACE_DATA_DIR", str(tmp_path / "data"))
    d = ws.SandboxDrive()
    f = next(x for x, _ in d._all() if x.name == "Budget.xlsx")
    assert "## Sheet: Payroll" in d.read(f.id).text
