import ast
from io import BytesIO
from lzma import LZMAError
from pathlib import PurePosixPath
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

MAX_FILE_SIZE = 5 * 1024 * 1024
MAX_UNPACKED_SIZE = 20 * 1024 * 1024
MAX_ENTRIES = 100


def syntax_error(filename: str, content: bytes) -> str | None:
    try:
        ast.parse(content, filename=filename)
    except SyntaxError as error:
        return f"{filename}: ошибка в строке {error.lineno}: {error.msg}"
    except (ValueError, RecursionError):
        return f"{filename}: не удалось разобрать Python-код."
    return None


def check(filename: str, content: bytes) -> tuple[bool, list[str]]:
    if not content.strip():
        return False, ["Файл пустой."]
    if len(content) > MAX_FILE_SIZE:
        return False, ["Размер файла превышает 5 МиБ."]

    suffix = PurePosixPath(filename).suffix.lower()
    if suffix == ".py":
        error = syntax_error(filename, content)
        return (False, [error]) if error else (True, ["Синтаксис Python корректен."])
    if suffix != ".zip":
        return False, ["Поддерживаются файлы .py и архивы .zip."]

    try:
        with ZipFile(BytesIO(content)) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_ENTRIES:
                return False, ["В архиве больше 100 записей."]
            if sum(entry.file_size for entry in entries) > MAX_UNPACKED_SIZE:
                return False, ["Размер распакованных файлов превышает 20 МиБ."]
            sources = [entry for entry in entries if not entry.is_dir() and entry.filename.lower().endswith(".py")]
            if not sources:
                return False, ["В архиве нет Python-файлов."]
            errors = []
            has_code = False
            for entry in sources:
                source = archive.read(entry)
                has_code = has_code or bool(source.strip())
                error = syntax_error(entry.filename, source)
                if error:
                    errors.append(error)
            if not has_code:
                return False, ["В архиве нет непустых Python-файлов."]
            if errors:
                return False, errors
            return True, [f"Python-файлов: {len(sources)}. Синтаксис всех файлов корректен."]
    except (BadZipFile, RuntimeError, NotImplementedError, OSError, EOFError, ValueError, ZlibError, LZMAError):
        return False, ["Не удалось прочитать ZIP: архив повреждён или использует неподдерживаемое сжатие/шифрование."]
