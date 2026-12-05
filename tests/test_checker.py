from io import BytesIO
from struct import pack_into
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from analyze.checker import MAX_FILE_SIZE, MAX_UNPACKED_SIZE, check


def archive_bytes(nameToContent: dict[str, bytes]) -> bytes:
    stream = BytesIO()
    with ZipFile(stream, "w", compression=ZIP_DEFLATED) as archive:
        for name, content in nameToContent.items():
            archive.writestr(name, content)
    return stream.getvalue()


def test_python_is_checked_without_running_it():
    success, details = check("main.py", b"raise RuntimeError('must not run')")
    assert success
    assert details


@pytest.mark.parametrize("content", [b"def broken(:", b"x =", b"x = 1\x00", b"\xff"])
def test_python_syntax_error(content):
    success, details = check("main.py", content)
    assert not success
    assert "main.py" in details[0]


@pytest.mark.parametrize("filename, content, message", [
    ("main.py", b"", "пустой"),
    ("main.py", b" \n\t", "пустой"),
    ("README.md", b"hello", "Поддерживаются"),
    ("project.zip", b"not a zip", "Не удалось прочитать ZIP"),
    ("main.py", b"x" * (MAX_FILE_SIZE + 1), "5 МиБ"),
])
def test_rejected_files(filename, content, message):
    success, details = check(filename, content)
    assert not success
    assert message in details[0]


def test_archive_accepts_library_with_empty_init():
    content = archive_bytes({"library/__init__.py": b"", "library/util.py": b"value = 1"})
    success, details = check("library.zip", content)
    assert success
    assert "2" in details[0]


@pytest.mark.parametrize("nameToContent, message", [
    ({}, "нет Python-файлов"),
    ({"README.md": b"hello"}, "нет Python-файлов"),
    ({"empty.py": b"\n"}, "нет непустых"),
    ({"main.py": b"value = 1", "lib/broken.py": b"def wrong(:"}, "lib/broken.py"),
    ({f"file-{i}.txt": b"" for i in range(101)}, "100 записей"),
    ({"main.py": b"#" * (MAX_UNPACKED_SIZE + 1)}, "20 МиБ"),
])
def test_rejected_archives(nameToContent, message):
    success, details = check("project.zip", archive_bytes(nameToContent))
    assert not success
    assert message in details[0]


@pytest.mark.parametrize("local_offset, central_offset, value", [(6, 8, 1), (8, 10, 99)])
def test_encrypted_or_unsupported_archive_is_a_failed_report(local_offset, central_offset, value):
    content = bytearray(archive_bytes({"main.py": b"print(1)"}))
    central = content.index(b"PK\x01\x02")
    pack_into("<H", content, local_offset, value)
    pack_into("<H", content, central + central_offset, value)
    success, details = check("project.zip", bytes(content))
    assert not success
    assert "Не удалось прочитать ZIP" in details[0]


def test_archive_paths_are_not_extracted(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    success, _ = check("project.zip", archive_bytes({"../escape.py": b"print(1)"}))
    assert success
    assert list(tmp_path.iterdir()) == []
    assert not (tmp_path.parent / "escape.py").exists()


def test_invalid_archive_offset_is_a_failed_report():
    content = bytearray(archive_bytes({"main.py": b"print(1)"}))
    end = content.index(b"PK\x05\x06")
    pack_into("<I", content, end + 16, len(content) + 1)
    success, details = check("project.zip", bytes(content))
    assert not success
    assert "Не удалось прочитать ZIP" in details[0]
