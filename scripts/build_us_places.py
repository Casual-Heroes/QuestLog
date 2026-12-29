"""Rebuild the local search index from both 2025 Census ZIPs. Run from repo root."""
import csv
import hashlib
import io
from pathlib import Path
import re
import sys
import zipfile

SOURCES = {
    "place": "49644173a453469d9bd77fb7a493b027f87567e209edaf2078aac7543ac2ee29",
    "zcta": "51516a4283bab5cd2376eec75609ddc4b363a18297e8adeeaac7b03cf7c84dbe",
}


def catalog(folder: Path) -> str:
    rows = set()
    for kind, expected in SOURCES.items():
        raw = (folder / f"2025_Gaz_{kind}_national.zip").read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError("Unverified Census archive")
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            data = archive.read(archive.namelist()[0]).decode("utf-8-sig")
        for row in csv.DictReader(data.splitlines(), delimiter="|"):
            if kind == "zcta":
                name = "ZIP " + row["GEOID"]
            else:
                name = re.sub(r" (?:CDP|city|town|village|borough|municipality|comunidad|zona urbana)$",
                              "", row["NAME"]) + ", " + row["USPS"]
            rows.add(f"{name}\t{float(row['INTPTLAT']):.1f}\t{float(row['INTPTLONG']):.1f}")
    return "\n".join(sorted(rows)) + "\n"


if __name__ == "__main__":
    print(catalog(Path(sys.argv[1])), end="")
