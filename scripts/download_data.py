"""Download the four raw source files into data/raw/ (standard library only).

Usage: python scripts/download_data.py [--force]
"""
import argparse
import json
import sys
import urllib.request
from pathlib import Path

RAW = Path(__file__).resolve().parent.parent / "data" / "raw"
UA = {"User-Agent": "Mozilla/5.0 (readmission-board data download script)"}
CMS_META = "https://data.cms.gov/provider-data/api/1/metastore/schemas/dataset/items/{id}"

# (output file name, kind, CMS dataset id or direct URL)
FILES = [
    ("FY_2026_Hospital_Readmissions_Reduction_Program_Hospital.csv", "cms", "9n3s-kdb3"),
    ("Unplanned_Hospital_Visits-Hospital.csv", "cms", "632h-zaca"),
    ("Hospital_General_Information_2.csv", "cms", "xubh-q36u"),
    (
        "SVI_2022_US_county.csv",
        "url",
        "https://svi.cdc.gov/Documents/Data/2022/csv/states_counties/SVI_2022_US_county.csv",
    ),
]


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=120) as resp:
        return resp.read()


def resolve(kind: str, ref: str) -> str:
    if kind == "url":
        return ref
    meta = json.loads(fetch(CMS_META.format(id=ref)))
    return meta["distribution"][0]["downloadURL"]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--force", action="store_true", help="re-download existing files")
    args = ap.parse_args()
    RAW.mkdir(parents=True, exist_ok=True)
    for name, kind, ref in FILES:
        dest = RAW / name
        if dest.exists() and not args.force:
            print(f"skip   {name} (exists, use --force to refresh)")
            continue
        url = resolve(kind, ref)
        print(f"fetch  {name}\n       {url}")
        dest.write_bytes(fetch(url))
        print(f"       {dest.stat().st_size:,} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
