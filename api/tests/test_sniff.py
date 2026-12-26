import io
import zipfile

import pytest

from app.ingest.sniff import UnreadableFile, sniff
from tests.conftest import SAMPLE


def sample(path):
    return (SAMPLE / path).read_bytes()


@pytest.mark.parametrize(
    ("path", "kind"),
    [
        ("zintara/Quality/COA-114.pdf", "pdf"),
        ("zintara/Quality/Sampling-SOP.docx", "docx"),
        ("zintara/Quality/COA-150.xlsx", "xlsx"),
        ("zintara/Quality/TDS-Thinner-T9.txt", "txt"),
        ("zintara/Accounts/IMG_4471.jpg", "jpg"),
    ],
)
def test_real_type_is_recognised(path, kind):
    assert sniff(sample(path), path) == kind


def test_png_is_recognised():
    assert sniff(b"\x89PNG\r\n\x1a\n" + b"\0" * 20, "a.png") == "png"


def test_renamed_executable_rejected():
    with pytest.raises(UnreadableFile):
        sniff(b"MZ\x90\x00\x03\x00\x00\x00", "invoice.pdf")


def test_name_must_agree_with_content():
    with pytest.raises(UnreadableFile, match="named"):
        sniff(sample("zintara/Quality/COA-114.pdf"), "photo.jpg")


def test_jpeg_extension_is_fine():
    assert sniff(b"\xff\xd8\xff\xe0" + b"\0" * 20, "SCAN.JPEG") == "jpg"


@pytest.mark.parametrize(
    "data", [b"\x00\x01\x02binary", b"caf\xe9 latin".replace(b"caf", b"\xff\xfe\x00")]
)
def test_binary_named_txt_rejected(data):
    with pytest.raises(UnreadableFile):
        sniff(data, "notes.txt")


def test_empty_file_rejected():
    with pytest.raises(UnreadableFile, match="empty"):
        sniff(b"", "notes.txt")


def test_other_zip_files_rejected():
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as file:
        file.writestr("hello.txt", "hi")
    with pytest.raises(UnreadableFile):
        sniff(out.getvalue(), "report.docx")


def test_macro_files_rejected():
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as file:
        file.writestr("word/document.xml", "<x/>")
        file.writestr("word/vbaProject.bin", "x")
    with pytest.raises(UnreadableFile, match="macro"):
        sniff(out.getvalue(), "report.docx")


def test_message_is_plain_language():
    with pytest.raises(UnreadableFile) as caught:
        sniff(b"MZ", "virus.exe")
    assert caught.value.user_message == (
        "This type of file isn't supported. Use PDF, Word, Excel, text, JPG or PNG."
    )
