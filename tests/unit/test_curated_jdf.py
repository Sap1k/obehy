from __future__ import annotations

import io
import zipfile
from pathlib import Path

from obehy import curated_jdf


def _curated(geodata: Path, licence: str) -> None:
    batch = geodata / curated_jdf.CURATED_DIRECTORY / licence
    batch.mkdir(parents=True)
    (batch / "Linky.txt").write_text(f'"{licence}","Teplice-Dubí","99000001";\n', "utf-8")
    (batch / "Zastavky.txt").write_text('"1","Dubí","","žel.st.","","CZ";\n', "utf-8")


def _export(path: Path, licences: list[str]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for index, licence in enumerate(licences):
            batch = io.BytesIO()
            with zipfile.ZipFile(batch, "w") as inner:
                inner.writestr("Linky.txt", f'"{licence}","Linka","1";\r\n'.encode("cp1250"))
            archive.writestr(f"JDF/{index}.zip", batch.getvalue())
    return path


def test_curated_batches_are_packed_as_cis_writes_them(tmp_path: Path) -> None:
    geodata = tmp_path / "geodata"
    _curated(geodata, "001398")
    export = _export(tmp_path / "JDF_VLD.zip", ["100001"])

    packed = curated_jdf.pack(geodata, tmp_path / "batches", [export])

    assert packed == tmp_path / "batches"
    with zipfile.ZipFile(tmp_path / "batches" / "curated-001398.zip") as archive:
        stops = archive.read("Zastavky.txt")
        assert sorted(archive.namelist()) == ["Linky.txt", "Zastavky.txt"]
    assert stops == '"1","Dubí","","žel.st.","","CZ";\r\n'.encode("cp1250")


def test_a_curated_batch_the_export_has_is_left_out(tmp_path: Path) -> None:
    geodata = tmp_path / "geodata"
    _curated(geodata, "001398")
    export = _export(tmp_path / "JDF_VLD.zip", ["001398"])

    assert curated_jdf.pack(geodata, tmp_path / "batches", [export]) is None
    assert curated_jdf.pack(tmp_path / "empty", tmp_path / "batches", [export]) is None
