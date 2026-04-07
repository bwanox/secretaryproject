import threading
import zipfile
from pathlib import Path

from app.gui.secretary_service import SecretaryService


def _make_service(project_root: Path) -> SecretaryService:
    service = SecretaryService.__new__(SecretaryService)
    service._assistant_file_context_max_files = 4
    service._assistant_file_context_max_chars = 6000
    service._assistant_file_context_file_max_chars = 2500
    service.ASSISTANT_HISTORY_LIMIT = SecretaryService.ASSISTANT_HISTORY_LIMIT
    service._project_root = str(project_root)
    service._assistant_history = []
    service._assistant_history_lock = threading.Lock()
    service._append_activity = lambda *args, **kwargs: None
    service._persist_assistant_memory = lambda **kwargs: None
    service._ingest_structured_user_memory = lambda *args, **kwargs: None
    service._extract_mentioned_dates = lambda _text: []
    return service


def _write_docx(path: Path, paragraphs: list[str]) -> None:
    body = "".join(
        f"<w:p><w:r><w:t>{paragraph}</w:t></w:r></w:p>"
        for paragraph in paragraphs
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body>"
        "</w:document>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", xml)


def test_extract_file_references_keeps_paths_with_spaces() -> None:
    service = _make_service(Path.cwd())

    cleaned_prompt, refs = service._extract_file_references(
        "here my situation @file(/Users/test/Downloads/situation report.docx)"
    )

    assert cleaned_prompt == "here my situation"
    assert refs == ["/Users/test/Downloads/situation report.docx"]


def test_build_file_context_reads_docx_text(tmp_path: Path) -> None:
    service = _make_service(tmp_path)
    docx_path = tmp_path / "situation report.docx"
    _write_docx(docx_path, ["Line one from Word.", "Line two from Word."])

    context = service._build_file_context([str(docx_path)])

    assert context is not None
    assert "File context: situation report.docx" in context
    assert "Line one from Word." in context
    assert "Line two from Word." in context


def test_build_attachment_history_note_uses_file_excerpt(tmp_path: Path) -> None:
    service = _make_service(tmp_path)
    docx_path = tmp_path / "situation report.docx"
    _write_docx(docx_path, ["Mental health history.", "Physical health history."])

    context = service._build_file_context([str(docx_path)])
    note = service._build_attachment_history_note([str(docx_path)], context)

    assert note is not None
    assert SecretaryService.ASSISTANT_FILE_HISTORY_MARKER in note
    assert "situation report.docx" in note
    assert "Mental health history." in note
    assert "Physical health history." in note
    assert service._history_has_attachment_context([{"role": "system", "content": note}]) is True


def test_append_assistant_history_keeps_attachment_note_in_session_only(tmp_path: Path) -> None:
    service = _make_service(tmp_path)
    persisted = []
    ingested = []
    service._persist_assistant_memory = lambda **kwargs: persisted.append(kwargs)
    service._ingest_structured_user_memory = lambda *args, **kwargs: ingested.append((args, kwargs))

    note = (
        f"{SecretaryService.ASSISTANT_FILE_HISTORY_MARKER}\n"
        "Use this attached-file context for follow-up questions in the current session.\n"
        "File context: situation report.docx\nMental health history."
    )

    service._append_assistant_history(
        "here is my situation",
        "I read the attached situation report.",
        system_note=note,
    )

    assert [item["role"] for item in service._assistant_history] == ["system", "user", "assistant"]
    assert service._assistant_history[0]["content"] == note
    assert all(entry["content"] != note for entry in persisted)
    assert len(persisted) == 2
    assert len(ingested) == 1
