"""File type detection by content signature. Names and declared content types are never
trusted; anything not recognised here is refused by the callers."""

from dataclasses import dataclass


@dataclass(frozen=True)
class FileType:
    content_type: str
    extension: str


_IMAGES: list[tuple[FileType, bytes, int]] = [
    (FileType("image/png", "png"), b"\x89PNG\r\n\x1a\n", 0),
    (FileType("image/jpeg", "jpg"), b"\xff\xd8\xff", 0),
    (FileType("image/webp", "webp"), b"WEBP", 8),
]


def detect_image(data: bytes) -> FileType | None:
    """PNG, JPEG or WebP. SVG is deliberately not supported: it can carry scripts."""
    for file_type, signature, offset in _IMAGES:
        if data[offset : offset + len(signature)] == signature:
            if file_type.content_type == "image/webp" and data[:4] != b"RIFF":
                continue
            return file_type
    return None


_OOXML = {
    "word/": FileType("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx"),
    "xl/": FileType("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"),
}


def detect_document(data: bytes) -> FileType | None:
    """Documents accepted as employee documents: PDF, PNG, JPEG, WebP, DOCX and XLSX.
    Office files are ZIP containers; their main part name is checked inside the archive."""
    if data.startswith(b"%PDF-"):
        return FileType("application/pdf", "pdf")
    image = detect_image(data)
    if image:
        return image
    if data.startswith(b"PK\x03\x04"):
        import io
        import zipfile

        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                names = archive.namelist()
        except zipfile.BadZipFile:
            return None
        if "[Content_Types].xml" in names:
            for prefix, file_type in _OOXML.items():
                if any(n.startswith(prefix) for n in names):
                    return file_type
    return None
