"""The text in PDF, Word, PowerPoint and OpenDocument files."""
import html
import re
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from threading import Lock
from zipfile import BadZipFile, ZipFile

from mooha import Problem, require

MAX_BYTES = 100_000_000
PARTS = re.compile(r"word/(document|footnotes|endnotes)\.xml|ppt/slides/slide\d+\.xml|content\.xml")  # where the text is in the zip file
HIDDEN = re.compile(r"<(w:delText|w:instrText|mc:Fallback|text:tracked-changes|a:tableStyleId)\b.*?</\1>", re.DOTALL)  # deleted text, codes and copies
BREAKS = {r"</(w|a|text):p>(?=\s*</(w:tc|a:txBody|table:table-cell)>)|<(w|text):tab\b[^>]*/>": "\t", r"<text:s\b[^>]*/>": " ",
          r"</(w:p|a:p|text:p|text:h|w:tr|a:tr|table:table-row)>|<(w:br|a:br|text:line-break)\b[^>]*/>": "\n", r"<[^>]+>": ""}  # fmt: skip
alone = Lock()  # the PDF library can only do one thing at a time

def in_zip(data: bytes) -> str:
    with ZipFile(BytesIO(data)) as file:
        names = sorted(filter(PARTS.fullmatch, file.namelist()), key=lambda name: (len(name), name))
        require(sum(file.getinfo(name).file_size for name in names) <= MAX_BYTES, "The file is too large.")
        text = HIDDEN.sub("", "\n".join(file.read(name).decode() for name in names))
    for pattern, new in BREAKS.items():
        text = re.sub(pattern, new, text)
    return html.unescape(text).strip()

def in_pdf(data: bytes) -> str:
    from pypdfium2 import PdfDocument  # takes time to load, so it waits until it is needed
    with alone:
        pages = [page.get_textpage().get_text_range() for page in PdfDocument(data)]
    require(any(map(str.strip, pages)), "The PDF has no text. It probably consists of scanned images.")
    return re.sub("[\0\ufffe]", "", "\n".join(f"[Page {number}]\n{page}" for number, page in enumerate(pages, 1)))

KINDS = {".pdf": in_pdf, ".docx": in_zip, ".pptx": in_zip, ".odt": in_zip, ".odp": in_zip}

@lru_cache(200)
def text_in(path: Path, changed: int) -> str:
    """The text in a document. A new value of changed reads the file again."""
    require(path.stat().st_size <= MAX_BYTES, "The file is too large.")
    try:
        return KINDS[path.suffix.lower()](path.read_bytes())
    except (BadZipFile, KeyError, RuntimeError, UnicodeDecodeError, NotImplementedError) as error:
        raise Problem(f"The document cannot be read: {error}")
