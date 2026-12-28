"""Gmail and Drive backends for workspace-mcp.

Sandbox   sandbox_data/inbox.json and sandbox_data/drive/ (synthetic). Sent mail goes to
          data/workspace_sandbox_outbox.jsonl and is never delivered. simulated=True.
Google    Gmail API v1 (gmail.readonly, gmail.send) and Drive API v3 (drive.readonly),
          sharing one encrypted OAuth token with calendar-mcp.

Email and file text comes from outside the company and is untrusted: every result that
carries such text has untrusted=True, and the core wraps it in delimiters before any
model sees it. Sending mail is idempotent through a local ledger keyed by the
idempotency key (Gmail itself has no idempotency key).
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import mimetypes
import os
import re
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Protocol

log = logging.getLogger("workspace_mcp")
REPO_ROOT = Path(__file__).resolve().parents[2]
MAX_TEXT = 100_000  # characters returned by drive_read_file / per email body
SCOPES_GMAIL = ["https://www.googleapis.com/auth/gmail.readonly", "https://www.googleapis.com/auth/gmail.send"]
SCOPES_DRIVE = ["https://www.googleapis.com/auth/drive.readonly"]
TIMEOUT_SECONDS = 10
READ_RETRIES = 2


class WorkspaceError(Exception):
    """A message that is safe to show the user."""


@dataclass
class Mail:
    id: str
    thread_id: str
    sender: str
    to: str
    subject: str
    date: str
    snippet: str
    body: str
    unread: bool
    body_truncated: bool = False


@dataclass
class FileInfo:
    id: str
    name: str
    mime_type: str
    modified: str
    size: int | None = None
    path: str = ""
    web_link: str | None = None


@dataclass
class FileText:
    file: FileInfo
    text: str
    truncated: bool
    extracted_from: str


@dataclass
class SentMail:
    message_id: str
    thread_id: str | None
    to: list[str]
    subject: str
    sent: bool
    already_sent: bool
    at: str
    extra: dict[str, Any] = field(default_factory=dict)


class MailBackend(Protocol):
    mode: str

    def inbox(self, max_results: int, unread_only: bool, query: str | None, page_token: str | None
              ) -> tuple[list[Mail], str | None]: ...

    def send(self, *, key: str, to: list[str], subject: str, body: str, cc: list[str], thread_id: str | None,
             in_reply_to: str | None, attachments: tuple[str, ...] = ()) -> SentMail: ...


class DriveBackend(Protocol):
    mode: str

    def list(self, folder: str | None, page_size: int, page_token: str | None) -> tuple[list[FileInfo], str | None]: ...

    def search(self, query: str, page_size: int) -> list[FileInfo]: ...

    def read(self, file_id: str) -> FileText: ...


def _truncate(text: str) -> tuple[str, bool]:
    return (text[:MAX_TEXT], True) if len(text) > MAX_TEXT else (text, False)


def _pdf_text(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    return "\n".join((p.extract_text() or "") for p in reader.pages[:50])


# ---------------------------------------------------------------------------- send ledger

class SendLedger:
    """idempotency_key -> sent message, so a replayed approval never sends twice."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.lock = threading.Lock()
        with self._c() as c:
            c.execute("CREATE TABLE IF NOT EXISTS sent (key TEXT PRIMARY KEY, result TEXT NOT NULL, at TEXT NOT NULL)")

    def _c(self):
        return sqlite3.connect(self.path, timeout=10)

    def get(self, key: str) -> SentMail | None:
        with self._c() as c:
            r = c.execute("SELECT result FROM sent WHERE key = ?", (key,)).fetchone()
        if not r:
            return None
        d = json.loads(r[0])
        d.update(sent=False, already_sent=True)
        return SentMail(**d)

    def put(self, key: str, s: SentMail) -> None:
        d = {k: v for k, v in s.__dict__.items()}
        with self._c() as c:
            c.execute("INSERT OR IGNORE INTO sent (key, result, at) VALUES (?,?,?)", (key, json.dumps(d), s.at))


def _ledger(name: str) -> SendLedger:
    return SendLedger(Path(os.environ.get("WORKSPACE_DATA_DIR") or REPO_ROOT / "data") / name)


# ---------------------------------------------------------------------------- sandbox

def _sandbox_root() -> Path:
    return Path(os.environ.get("WORKSPACE_SANDBOX_DIR") or REPO_ROOT / "sandbox_data")


class SandboxMail:
    mode = "sandbox"

    def __init__(self):
        self.root = _sandbox_root()
        self.ledger = _ledger("workspace_sandbox_sent.db")
        self.outbox = Path(os.environ.get("WORKSPACE_DATA_DIR") or REPO_ROOT / "data") / "workspace_sandbox_outbox.jsonl"

    def inbox(self, max_results, unread_only, query, page_token):
        msgs = json.loads((self.root / "inbox.json").read_text(encoding="utf-8"))
        msgs.sort(key=lambda m: m["date"], reverse=True)
        if unread_only:
            msgs = [m for m in msgs if m.get("unread")]
        if query:  # a small subset of Gmail search: from:"name" / from:word, is:unread, plain words
            q = query.lower()
            for who in re.findall(r'from:(?:"([^"]+)"|(\S+))', q):
                w = who[0] or who[1]
                msgs = [m for m in msgs if w in m["from"].lower()]
            if "is:unread" in q:
                msgs = [m for m in msgs if m.get("unread")]
            rest = re.sub(r'from:(?:"[^"]+"|\S+)|is:unread', " ", q).split()
            msgs = [m for m in msgs if all(w in (m["subject"] + m["body"] + m["from"]).lower() for w in rest)]
        off = int(page_token or 0)
        page = msgs[off:off + max_results]
        nxt = str(off + max_results) if off + max_results < len(msgs) else None
        out = []
        for m in page:
            body, cut = _truncate(m["body"])
            out.append(Mail(id=m["id"], thread_id=m["thread_id"], sender=m["from"], to=m["to"], subject=m["subject"],
                            date=m["date"], snippet=m["body"][:160], body=body, unread=m.get("unread", False),
                            body_truncated=cut))
        return out, nxt

    def send(self, *, key, to, subject, body, cc, thread_id, in_reply_to, attachments=()):
        from .imap_mail import safe_attachment

        prior = self.ledger.get(key)
        if prior:
            return prior
        names = [safe_attachment(a).name for a in attachments]
        mid = "sim-sent-" + hashlib.sha256(key.encode()).hexdigest()[:16]
        s = SentMail(message_id=mid, thread_id=thread_id, to=to, subject=subject, sent=True, already_sent=False,
                     at=datetime.now(UTC).isoformat(timespec="seconds"), extra={"cc": cc, "attachments": names})
        self.outbox.parent.mkdir(parents=True, exist_ok=True)
        with self.outbox.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"id": mid, "to": to, "cc": cc, "subject": subject, "body": body, "at": s.at,
                                "attachments": names, "simulated": True}) + "\n")
        self.ledger.put(key, s)
        return s

    def find_attachments(self, query, max_messages):
        return []

    def read_attachment(self, message_id, attachment):
        raise WorkspaceError("Reading email attachments needs Gmail connected with an app password "
                             "(GMAIL_EMAIL and GMAIL_APP_PASSWORD in .env).")


class SandboxDrive:
    mode = "sandbox"

    def __init__(self):
        self.root = (_sandbox_root() / "drive").resolve()
        self.filed = filed_root()  # documents AgentsMind filed (auto-filing): kept in data/, not in the repo

    @staticmethod
    def _id(rel: str) -> str:
        return "sim-" + hashlib.sha1(rel.encode(), usedforsecurity=False).hexdigest()[:16]

    def _all(self) -> list[tuple[FileInfo, Path]]:
        out = []
        paths = [(self.root, p) for p in sorted(self.root.rglob("*"))]
        if self.filed.is_dir():
            paths += [(self.filed, p) for p in sorted(self.filed.rglob("*"))]
        for root, p in paths:
            if not p.is_file():
                continue
            rel = p.relative_to(root).as_posix()
            mime = mimetypes.guess_type(p.name)[0] or ("text/markdown" if p.suffix == ".md" else "text/plain")
            st = p.stat()
            out.append((FileInfo(id=self._id(rel), name=p.name, mime_type=mime, size=st.st_size, path=rel,
                                 modified=datetime.fromtimestamp(st.st_mtime, UTC).isoformat(timespec="seconds")), p))
        return out

    def list(self, folder, page_size, page_token):
        items = [f for f, _ in self._all() if not folder or f.path.lower().startswith(folder.strip("/").lower() + "/")]
        off = int(page_token or 0)
        nxt = str(off + page_size) if off + page_size < len(items) else None
        return items[off:off + page_size], nxt

    def search(self, query, page_size):
        q = query.lower()
        hits = []
        for f, p in self._all():
            if q in f.name.lower() or q in f.path.lower():
                hits.append(f)
                continue
            try:
                if q in p.read_text(encoding="utf-8", errors="ignore").lower():
                    hits.append(f)
            except OSError:
                continue
        return hits[:page_size]

    def read(self, file_id):
        for f, p in self._all():
            if f.id == file_id:
                if p.suffix.lower() == ".pdf":
                    raw, how = _pdf_text(p.read_bytes()), "pdf"
                elif p.suffix.lower() in (".docx", ".xlsx", ".xlsm", ".pptx"):
                    from .extract import ExtractError, text_of

                    try:
                        raw, how = text_of(p.read_bytes(), p.name)
                    except ExtractError as exc:
                        raise WorkspaceError(str(exc)) from exc
                else:
                    raw, how = p.read_text(encoding="utf-8", errors="replace"), "text"
                text, cut = _truncate(raw)
                return FileText(file=f, text=text, truncated=cut, extracted_from=how)
        raise WorkspaceError(f"File {file_id} was not found.")


def filed_root() -> Path:
    return (Path(os.environ.get("WORKSPACE_DATA_DIR") or REPO_ROOT / "data") / "drive_filed").resolve()


SAFE_PART = re.compile(r"[^A-Za-z0-9 _.()&,\-]+")


def clean_folder(folder: str) -> list[str]:
    """'HR/Employee Documents/Sara Khan' -> its parts, each made safe for a folder name."""
    parts = [SAFE_PART.sub("", p).strip(" .") for p in re.split(r"[/\\]+", folder or "")]
    parts = [p[:80] for p in parts if p and p not in (".", "..")]
    if not parts:
        raise WorkspaceError("Give the Drive folder to file the document in.")
    return parts[:6]


def clean_name(name: str) -> str:
    n = SAFE_PART.sub("", Path(name or "").name).strip(" .")[:150]
    if not n:
        raise WorkspaceError("The file needs a name.")
    return n


def sandbox_save(src: Path, folder: str, name: str) -> dict:
    """File a copy in the sandbox Drive (data/drive_filed/<folder>/<name>); a different file never overwrites."""
    import shutil

    parts, name = clean_folder(folder), clean_name(name)
    root = filed_root()
    dest_dir = root.joinpath(*parts)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / name
    n = 2
    while dest.exists() and dest.read_bytes() != src.read_bytes():
        dest = dest_dir / f"{Path(name).stem} ({n}){Path(name).suffix}"
        n += 1
    if not dest.exists():
        shutil.copyfile(src, dest)
    rel = dest.relative_to(root).as_posix()
    return {"id": SandboxDrive._id(rel), "name": dest.name, "path": rel, "web_link": None}


# ---------------------------------------------------------------------------- google

def _build(api: str, version: str, creds):
    import google_auth_httplib2
    import httplib2
    from googleapiclient.discovery import build

    http = google_auth_httplib2.AuthorizedHttp(creds, http=httplib2.Http(timeout=TIMEOUT_SECONDS))
    return build(api, version, http=http, cache_discovery=False)


def _exec(req, *, read: bool, what: str):
    from googleapiclient.errors import HttpError

    try:
        return req.execute(num_retries=READ_RETRIES if read else 0)
    except HttpError as exc:
        code = int(getattr(getattr(exc, "resp", None), "status", 0) or 0)
        body = (getattr(exc, "content", b"") or b"").decode("utf-8", "replace")
        if code == 403 and ("has not been used" in body or "is disabled" in body):
            api = {"Gmail": "gmail.googleapis.com", "Gmail send": "gmail.googleapis.com"}.get(what, "drive.googleapis.com")
            raise WorkspaceError(f"The {what} API is not enabled for your Google Cloud project. Enable it at "
                                 f"https://console.cloud.google.com/apis/library/{api} and try again.") from exc
        if code in (401, 403):
            raise WorkspaceError(f"Google refused the {what} request. Sign in to Google again from AgentsMind "
                                 "(Settings > Connections).") from exc
        if code == 404:
            raise WorkspaceError(f"{what}: not found.") from exc
        raise WorkspaceError(f"{what} returned HTTP {code}.") from exc
    except (TimeoutError, OSError) as exc:
        raise WorkspaceError(f"{what} did not answer within {TIMEOUT_SECONDS} s.") from exc


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _plain_body(payload: dict) -> str:
    """First text/plain part; falls back to text/html with tags stripped."""
    import re

    stack, html = [payload], None
    while stack:
        part = stack.pop(0)
        mt, data = part.get("mimeType", ""), (part.get("body") or {}).get("data")
        if mt == "text/plain" and data:
            return _b64d(data).decode("utf-8", errors="replace")
        if mt == "text/html" and data and html is None:
            html = _b64d(data).decode("utf-8", errors="replace")
        stack.extend(part.get("parts", []) or [])
    if html:
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()
    return ""


class GoogleMail:
    mode = "google"

    def __init__(self, creds):
        self.svc = _build("gmail", "v1", creds)
        self.ledger = _ledger("workspace_gmail_sent.db")

    def inbox(self, max_results, unread_only, query, page_token):
        q = " ".join(x for x in ("is:unread" if unread_only else "", query or "") if x) or None
        d = _exec(self.svc.users().messages().list(userId="me", labelIds=["INBOX"], q=q, maxResults=max_results,
                                                   pageToken=page_token or None), read=True, what="Gmail")
        out = []
        for ref in d.get("messages", []):
            m = _exec(self.svc.users().messages().get(userId="me", id=ref["id"], format="full"), read=True, what="Gmail")
            h = {x["name"].lower(): x["value"] for x in m.get("payload", {}).get("headers", [])}
            body, cut = _truncate(_plain_body(m.get("payload", {})))
            date = datetime.fromtimestamp(int(m.get("internalDate", "0")) / 1000, UTC).isoformat(timespec="seconds")
            out.append(Mail(id=m["id"], thread_id=m.get("threadId", ""), sender=h.get("from", ""), to=h.get("to", ""),
                            subject=h.get("subject", "(no subject)"), date=date, snippet=m.get("snippet", ""),
                            body=body, unread="UNREAD" in m.get("labelIds", []), body_truncated=cut))
        return out, d.get("nextPageToken")

    def send(self, *, key, to, subject, body, cc, thread_id, in_reply_to, attachments=()):
        from .imap_mail import safe_attachment

        prior = self.ledger.get(key)
        if prior:
            return prior
        msg = EmailMessage()
        msg["To"] = ", ".join(to)
        if cc:
            msg["Cc"] = ", ".join(cc)
        msg["Subject"] = subject
        msg["X-AgentsMind-Key"] = hashlib.sha256(key.encode()).hexdigest()[:24]
        if in_reply_to:
            msg["In-Reply-To"] = in_reply_to
            msg["References"] = in_reply_to
        msg.set_content(body)
        for a in attachments:
            ap = safe_attachment(a)
            main, sub = (mimetypes.guess_type(ap.name)[0] or "application/octet-stream").split("/", 1)
            msg.add_attachment(ap.read_bytes(), maintype=main, subtype=sub, filename=ap.name)
        payload: dict[str, Any] = {"raw": base64.urlsafe_b64encode(msg.as_bytes()).decode()}
        if thread_id:
            payload["threadId"] = thread_id
        d = _exec(self.svc.users().messages().send(userId="me", body=payload), read=False, what="Gmail send")
        s = SentMail(message_id=d["id"], thread_id=d.get("threadId"), to=to, subject=subject, sent=True,
                     already_sent=False, at=datetime.now(UTC).isoformat(timespec="seconds"), extra={"cc": cc})
        self.ledger.put(key, s)
        return s

    def find_attachments(self, query, max_messages):
        return []

    def read_attachment(self, message_id, attachment):
        raise WorkspaceError("Reading email attachments needs Gmail connected with an app password "
                             "(GMAIL_EMAIL and GMAIL_APP_PASSWORD in .env).")


DRIVE_FIELDS = "nextPageToken, files(id, name, mimeType, modifiedTime, size, webViewLink)"
FOLDER_MIME = "application/vnd.google-apps.folder"
from .extract import OFFICE_MIMES  # noqa: E402  (Word, Excel and PowerPoint files are downloaded and read)

KIND_LABELS = {"application/pdf": "a PDF", "application/vnd.google-apps.document": "a Google Doc",
               "application/vnd.google-apps.spreadsheet": "a Google Sheet",
               "application/vnd.google-apps.presentation": "Google Slides", FOLDER_MIME: "a folder",
               "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "a Word document",
               "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "an Excel workbook",
               "application/vnd.openxmlformats-officedocument.presentationml.presentation": "a PowerPoint file",
               "application/msword": "an old Word (.doc) file", "application/vnd.ms-excel": "an old Excel (.xls) file",
               "image/jpeg": "an image", "image/png": "an image", "application/zip": "a zip archive"}


def _kind_label(mime: str) -> str:
    return KIND_LABELS.get(mime, "an image" if mime.startswith("image/") else (mime or "an unknown type"))


EXPORTABLE = {"application/vnd.google-apps.document": "text/plain",
              "application/vnd.google-apps.spreadsheet": "text/csv",
              "application/vnd.google-apps.presentation": "text/plain"}


def drive_query_literal(s: str) -> str:
    """Escape a value for a Drive `q` string literal (backslash and single quote)."""
    return s.replace("\\", "\\\\").replace("'", "\\'")


class GoogleDrive:
    mode = "google"

    def __init__(self, creds):
        self.svc = _build("drive", "v3", creds)

    @staticmethod
    def _f(d: dict) -> FileInfo:
        return FileInfo(id=d["id"], name=d.get("name", ""), mime_type=d.get("mimeType", ""),
                        modified=d.get("modifiedTime", ""), size=int(d["size"]) if d.get("size") else None,
                        web_link=d.get("webViewLink"))

    def list(self, folder, page_size, page_token):
        q = "trashed = false"
        if folder:
            q += f" and '{drive_query_literal(folder)}' in parents"
        d = _exec(self.svc.files().list(q=q, pageSize=page_size, pageToken=page_token or None, fields=DRIVE_FIELDS,
                                        orderBy="modifiedTime desc"), read=True, what="Drive")
        return [self._f(x) for x in d.get("files", [])], d.get("nextPageToken")

    def search(self, query, page_size):
        lit = drive_query_literal(query)
        q = f"trashed = false and (name contains '{lit}' or fullText contains '{lit}')"
        d = _exec(self.svc.files().list(q=q, pageSize=page_size, fields=DRIVE_FIELDS), read=True, what="Drive")
        return [self._f(x) for x in d.get("files", [])]

    def read(self, file_id):
        meta = _exec(self.svc.files().get(fileId=file_id, fields="id, name, mimeType, modifiedTime, size, webViewLink"),
                     read=True, what="Drive")
        f = self._f(meta)
        if f.mime_type == FOLDER_MIME:  # reading a folder shows what is in it
            items, more = self.list(file_id, 100, None)
            lines = [f"Folder '{f.name}' contains {len(items)}{'+' if more else ''} item(s):"]
            lines += [f"- {x.name} ({'folder' if x.mime_type == FOLDER_MIME else _kind_label(x.mime_type)}, id "
                      f"{x.id})" for x in items]
            return FileText(file=f, text="\n".join(lines), truncated=bool(more), extracted_from="folder")
        if f.mime_type in OFFICE_MIMES:
            from .extract import ExtractError, text_of

            if f.size and f.size > 20 * 1024 * 1024:
                raise WorkspaceError("That file is larger than 20 MB; open it in Drive instead.")
            data = _exec(self.svc.files().get_media(fileId=file_id), read=True, what="Drive download")
            try:
                raw, how = text_of(data, f.name, f.mime_type)
            except ExtractError as exc:
                raise WorkspaceError(str(exc)) from exc
            text, cut = _truncate(raw)
            return FileText(file=f, text=text, truncated=cut, extracted_from=how)
        if f.mime_type in EXPORTABLE:
            data, how = _exec(self.svc.files().export(fileId=file_id, mimeType=EXPORTABLE[f.mime_type]), read=True,
                              what="Drive export"), "export"
        elif f.mime_type == "application/pdf" or f.mime_type.startswith("text/") or f.mime_type in (
                "application/json", "text/csv"):
            if f.size and f.size > 20 * 1024 * 1024:
                raise WorkspaceError("That file is larger than 20 MB; open it in Drive instead.")
            data, how = _exec(self.svc.files().get_media(fileId=file_id), read=True, what="Drive download"), "download"
        else:
            raise WorkspaceError(f"AgentsMind can read Google Docs, Sheets and Slides, PDF, Word, Excel, PowerPoint and "
                                 f"text files; '{f.name}' is {_kind_label(f.mime_type)}. Open it in Drive instead.")
        if f.mime_type == "application/pdf":
            text, how = _pdf_text(data), "pdf"
        else:
            text = data.decode("utf-8", errors="replace") if isinstance(data, bytes) else str(data)
        text, cut = _truncate(text)
        return FileText(file=f, text=text, truncated=cut, extracted_from=how)


def demo_mode() -> bool:
    return (os.environ.get("DEMO_MODE") or "false").strip().lower() in ("1", "true", "yes")


class NotConnected:
    """Stands in for a service that is not set up: every call explains how to connect it."""

    mode = "not_connected"

    def __init__(self, what: str, hint: str):
        self.what, self.hint = what, hint

    def _fail(self, *a, **kw):
        raise WorkspaceError(f"{self.what} is not connected. {self.hint}")

    inbox = send = list = search = read = find_attachments = read_attachment = _fail


def imap_settings() -> tuple[str, str] | None:
    addr = (os.environ.get("GMAIL_EMAIL") or "").strip()
    pw = (os.environ.get("GMAIL_APP_PASSWORD") or "").replace(" ", "").strip()
    return (addr, pw) if addr and pw else None


def choose(kind: str):
    """Pick the backend for 'mail' or 'drive'.

    WORKSPACE_MODE = auto (default) | sandbox | google.
    mail   auto: Gmail by app password (GMAIL_EMAIL + GMAIL_APP_PASSWORD) when set, otherwise the
           Gmail API with the Google sign-in, otherwise sample data when DEMO_MODE=true,
           otherwise "not connected".
    drive  auto: Google Drive with the Google sign-in, otherwise sample data when DEMO_MODE=true,
           otherwise "not connected".
    """
    mode = (os.environ.get("WORKSPACE_MODE") or "auto").strip().lower()
    if mode not in {"auto", "sandbox", "google"}:
        raise SystemExit("WORKSPACE_MODE must be auto, sandbox or google.")
    if mode == "sandbox":
        log.info("%s backend: SANDBOX (simulated, sandbox_data/)", kind)
        return SandboxMail() if kind == "mail" else SandboxDrive()
    if kind == "mail" and mode == "auto" and imap_settings():
        from .imap_mail import GmailIMAP

        log.info("mail backend: Gmail by app password (IMAP/SMTP) for %s", imap_settings()[0])
        return GmailIMAP(*imap_settings())
    scopes = SCOPES_GMAIL if kind == "mail" else SCOPES_DRIVE
    from mcp_servers.google_common import credentials

    try:
        creds = credentials(scopes)
    except (ImportError, RuntimeError) as exc:
        if mode == "google":
            raise SystemExit(f"WORKSPACE_MODE=google but Google is not set up: {exc}") from exc
        creds = None
    if creds is not None:
        log.info("%s backend: Google", kind)
        return GoogleMail(creds) if kind == "mail" else GoogleDrive(creds)
    if mode == "google":
        raise SystemExit("WORKSPACE_MODE=google but no Google token. Sign in to Google from AgentsMind first.")
    if demo_mode():
        log.info("%s backend: SANDBOX (DEMO_MODE=true, simulated)", kind)
        return SandboxMail() if kind == "mail" else SandboxDrive()
    if kind == "mail":
        log.warning("mail backend: NOT CONNECTED (set GMAIL_EMAIL and GMAIL_APP_PASSWORD in .env)")
        return NotConnected("Gmail", "Set GMAIL_EMAIL and GMAIL_APP_PASSWORD (a Google app password) in .env, then "
                                     "restart AgentsMind.")
    log.warning("drive backend: NOT CONNECTED (sign in to Google from AgentsMind)")
    return NotConnected("Google Drive", "Open AgentsMind > Settings > Connections and sign in to Google, or start "
                                        "AgentsMind with main.py, which opens the Google sign-in once.")
