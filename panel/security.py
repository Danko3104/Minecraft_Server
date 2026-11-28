import os
import re
import zipfile


SERVER_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
WORLD_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
UPLOAD_ID_RE = re.compile(r"^up_[A-Za-z0-9]{6,48}$")


def validate_server_name(name: str) -> bool:
    return bool(name and SERVER_NAME_RE.fullmatch(name))


def validate_world_name(name: str) -> bool:
    return bool(name and WORLD_NAME_RE.fullmatch(name))


def validate_upload_id(upload_id: str) -> bool:
    return bool(upload_id and UPLOAD_ID_RE.fullmatch(upload_id))


def safe_resolve(base: str, relative_path: str) -> str | None:
    base_real = os.path.realpath(os.path.abspath(base))
    relative_path = (relative_path or "").replace("\\", "/").lstrip("/")
    candidate = os.path.realpath(os.path.abspath(os.path.join(base_real, *relative_path.split("/"))))
    try:
        if os.path.commonpath([base_real, candidate]) != base_real:
            return None
    except ValueError:
        return None
    return candidate


def safe_extract_zip(zip_path: str, destination: str, max_entries: int = 100000,
                     max_total_size: int = 1024 * 1024 * 1024) -> None:
    destination_real = os.path.realpath(os.path.abspath(destination))
    os.makedirs(destination_real, exist_ok=True)

    with zipfile.ZipFile(zip_path, "r") as archive:
        entries = archive.infolist()
        if len(entries) > max_entries:
            raise ValueError("El ZIP contiene demasiados archivos")

        total_size = 0
        for info in entries:
            name = info.filename.replace("\\", "/")
            if "\x00" in name or name.startswith("/") or name.startswith("//"):
                raise ValueError("Ruta de ZIP no valida")
            if len(name) >= 2 and name[1] == ":":
                raise ValueError("Ruta de ZIP no valida")
            if any(part == ".." for part in name.split("/")):
                raise ValueError("Zip-slip detectado")

            total_size += info.file_size
            if total_size > max_total_size:
                raise ValueError("El contenido del ZIP supera el limite permitido")

            target = os.path.realpath(os.path.abspath(os.path.join(destination_real, *name.split("/"))))
            if os.path.commonpath([destination_real, target]) != destination_real:
                raise ValueError("Zip-slip detectado")

        archive.extractall(destination_real)
