"""Hand-made JDF batches for lines the national export does not carry.

`jrunify-ext-geodata/jdf-curated/<licence>/` holds a JDF 1.11 batch written from a published
timetable, as UTF-8 text with LF. The compiler reads batches as the CIS writes them, so each
directory is packed as a CP1250 ZIP with CRLF lines. A licence the national exports already
carry is left out: the official data wins once it appears.
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Iterable
from pathlib import Path

from obehy.pipeline.errors import PipelineError
from obehy.pipeline.reporting import Reporter

CURATED_DIRECTORY = "jdf-curated"


def _licences(batch: zipfile.ZipFile) -> set[str]:
    name = next((n for n in batch.namelist() if n.casefold().endswith("linky.txt")), None)
    if name is None:
        return set()
    text = batch.read(name).decode("cp1250", errors="replace")
    return {line.split(",", 1)[0].strip().strip('"') for line in text.splitlines() if line}


def exported_licences(exports: Iterable[Path]) -> set[str]:
    """Every licence in the national exports (ZIPs of batch ZIPs)."""

    licences: set[str] = set()
    for export in exports:
        with zipfile.ZipFile(export) as archive:
            for member in archive.namelist():
                if not member.casefold().endswith(".zip"):
                    continue
                try:
                    with zipfile.ZipFile(io.BytesIO(archive.read(member))) as batch:
                        licences |= _licences(batch)
                except zipfile.BadZipFile:
                    continue
    return licences


def pack_batch(directory: Path, destination: Path) -> None:
    """One curated batch directory as a CIS-style ZIP: CP1250 text, CRLF lines."""

    files = sorted(path for path in directory.iterdir() if path.suffix.casefold() == ".txt")
    if not any(path.name.casefold() == "linky.txt" for path in files):
        raise PipelineError(f"Curated JDF batch has no Linky.txt: {directory}")
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            text = path.read_text(encoding="utf-8")
            lines = text.replace("\r\n", "\n").split("\n")
            if lines and lines[-1] == "":
                lines.pop()
            try:
                data = "".join(f"{line}\r\n" for line in lines).encode("cp1250")
            except UnicodeEncodeError as error:
                raise PipelineError(f"{path} has text CP1250 cannot hold: {error}") from error
            archive.writestr(path.name, data)


def pack(
    geodata: Path,
    destination: Path,
    exports: Iterable[Path],
    reporter: Reporter | None = None,
) -> Path | None:
    """Pack the curated batches the exports lack into ``destination``; ``None`` when none is."""

    curated = geodata / CURATED_DIRECTORY
    if not curated.is_dir():
        return None
    directories = sorted(path for path in curated.iterdir() if path.is_dir())
    if not directories:
        return None
    exported = exported_licences(exports)
    packed = 0
    for directory in directories:
        licence = directory.name
        if licence in exported:
            if reporter is not None:
                reporter.note(f"Curated JDF batch {licence} skipped: the national export has it")
            continue
        destination.mkdir(parents=True, exist_ok=True)
        pack_batch(directory, destination / f"curated-{licence}.zip")
        packed += 1
    return destination if packed else None
