"""Works out what a file really is from its contents, never from its name alone."""

import io
import zipfile
from typing import Literal

FileKind = Literal["pdf", "docx", "xlsx", "txt", "jpg", "png"]

EXTENSIONS: dict[str, FileKind] = {
    "pdf": "pdf",
    "docx": "docx",
    "xlsx": "xlsx",
    "txt": "txt",
    "jpg": "jpg",
    "jpeg": "jpg",
    "png": "png",
}
UNSUPPORTED = "This type of file isn't supported. Use PDF, Word, Excel, text, JPG or PNG."


class UnreadableFile(Exception):
    """The file itself is the problem, so trying again will not help."""

    def __init__(self, user_message: str) -> None:
        super().__init__(user_message)
        self.user_message = user_message


def sniff(data: bytes, filename: str) -> FileKind:
    if not data:
        raise UnreadableFile("This file is empty.")
    expected = EXTENSIONS.get(filename.rsplit(".", 1)[-1].lower())
    actual = _from_content(data)
    if expected is None or actual is None:
        raise UnreadableFile(UNSUPPORTED)
    if actual != expected:
        raise UnreadableFile(
            f"This file is named as {expected.upper()} but holds {actual.upper()} content."
        )
    return actual


def _from_content(data: bytes) -> FileKind | None:
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"PK\x03\x04"):
        return _office(data)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    return "txt" if all(c.isprintable() or c in "\t\r\n\f\u200c\u200d" for c in text) else None


def _office(data: bytes) -> FileKind | None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as file:
            names = set(file.namelist())
    except zipfile.BadZipFile:
        raise UnreadableFile("This file is damaged and can't be opened.") from None
    if any(name.endswith("vbaProject.bin") for name in names):
        raise UnreadableFile("Files with macros aren't accepted. Save a copy without macros.")
    if "word/document.xml" in names:
        return "docx"
    if "xl/workbook.xml" in names:
        return "xlsx"
    return None
