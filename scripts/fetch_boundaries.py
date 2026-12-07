"""Download and extract the official boundaries (CAOP 2025, DGT, CC BY 4.0) into data/shared/caop/.

    python scripts/fetch_boundaries.py

Needed by profiles whose study area is a CAOP municipality (lisboa). Skips the download if the zip exists.
"""

import zipfile

import _bootstrap  # noqa: F401
import requests

from app.core.config import get_settings

URL = "https://geo2.dgterritorio.gov.pt/caop/CAOP_Continente_2025-gpkg.zip"


def main() -> None:
    s = get_settings()
    zpath, gpkg = s.resolve(s.boundaries.caop_zip), s.resolve(s.boundaries.caop_gpkg)
    zpath.parent.mkdir(parents=True, exist_ok=True)
    if not zpath.exists():
        print(f"downloading {URL} ...")
        with requests.get(URL, headers={"User-Agent": "safepath-test-app/0.1"}, stream=True, timeout=600) as r:
            r.raise_for_status()
            with open(zpath, "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
    print(f"zip: {zpath} ({zpath.stat().st_size / 1e6:.0f} MB)")
    if not gpkg.exists():
        gpkg.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zpath) as z:
            for name in z.namelist():  # refuse paths that could escape the target directory
                if "/" in name or "\\" in name or ".." in name:
                    raise ValueError(f"unexpected path in zip: {name}")
            z.extractall(gpkg.parent)
    print(f"gpkg: {gpkg} ({gpkg.stat().st_size / 1e6:.0f} MB)")


if __name__ == "__main__":
    main()
