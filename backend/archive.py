"""Safe extraction of user-supplied ZIP files (backups and World Packs)."""

from __future__ import annotations

import hashlib
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from typing import Optional

from fastapi import HTTPException, Request

from backend.world_store import _resolve_inside


class ArchiveError(ValueError):
    """The archive is damaged, unsafe or not what was expected. The message is shown to the user."""


async def receive_upload(request: Request, max_bytes: int) -> Path:
    """Stream the raw request body into a temporary file. The caller deletes it."""
    size = 0
    with tempfile.NamedTemporaryFile(prefix="orcatalk-", suffix=".zip", delete=False) as out:
        path = Path(out.name)
        try:
            async for chunk in request.stream():
                size += len(chunk)
                if size > max_bytes:
                    raise HTTPException(status_code=413, detail="ファイルが大きすぎます。")
                out.write(chunk)
        except BaseException:
            out.close()
            path.unlink(missing_ok=True)
            raise
    return path


def extract_zip(
    zip_path: Path,
    dest: Path,
    *,
    max_files: int,
    max_bytes: int,
    checksums: Optional[dict[str, str]] = None,
) -> set[str]:
    """Extract every file into ``dest`` and return the relative paths.

    Sizes are counted while writing, because the sizes in a ZIP header can lie. With
    ``checksums`` the archive must hold exactly those files with matching SHA-256 values.
    """
    written = 0
    names: set[str] = set()
    try:
        with zipfile.ZipFile(zip_path) as zf:
            infos = [i for i in zf.infolist() if not i.is_dir()]
            if len(infos) > max_files:
                raise ArchiveError("ファイルの数が多すぎます。")
            for info in infos:
                name = info.filename
                dst = _resolve_inside(dest, name)
                if dst is None or name in names:
                    raise ArchiveError(f"安全でないパスが含まれています: {name}")
                dst.parent.mkdir(parents=True, exist_ok=True)
                digest = hashlib.sha256()
                with zf.open(info) as src, dst.open("wb") as out:
                    while chunk := src.read(1 << 20):
                        written += len(chunk)
                        if written > max_bytes:
                            raise ArchiveError("展開後のサイズが大きすぎます。")
                        digest.update(chunk)
                        out.write(chunk)
                if checksums is not None and checksums.get(name) != digest.hexdigest():
                    raise ArchiveError(f"ファイルが壊れています: {name}")
                names.add(name)
    except ArchiveError:
        raise
    except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError, EOFError, ValueError) as exc:
        raise ArchiveError("ZIPファイルを読み込めませんでした。壊れている可能性があります。") from exc
    if checksums is not None and set(checksums) != names:
        raise ArchiveError("バックアップの中身が足りません。")
    return names


def add_tree(zf: zipfile.ZipFile, root: Path, prefix: str) -> dict[str, str]:
    """Add all regular files below ``root``. Returns archive path -> SHA-256."""
    sums: dict[str, str] = {}
    if not root.is_dir():
        return sums
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if path.is_symlink() or not path.is_file() or any(p.startswith(".") for p in rel.parts):
            continue
        name = str(PurePosixPath(prefix) / rel.as_posix())
        try:
            sums[name] = add_file(zf, path, name)
        except FileNotFoundError:
            continue  # deleted while the backup was running
    return sums


def add_file(zf: zipfile.ZipFile, path: Path, name: str) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as src, zf.open(zipfile.ZipInfo.from_file(path, name), "w", force_zip64=True) as out:
        while chunk := src.read(1 << 20):
            digest.update(chunk)
            out.write(chunk)
    return digest.hexdigest()


def remove_tree(path: Path) -> None:
    # Windows refuses to delete read-only files, such as those in a cloned pack's .git folder.
    for item in path.rglob("*"):
        if not item.is_symlink():
            try:
                item.chmod(item.stat().st_mode | stat.S_IWRITE)
            except OSError:
                pass
    shutil.rmtree(path, ignore_errors=True)
