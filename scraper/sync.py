"""Copy what the GitHub Action collected (the `data` branch) into data/.

    python -m scraper.sync

Needs GH_DATA_TOKEN, a token that can read the repository's contents.
Files for stores that run on the laptop are left alone.
"""
import argparse
import io
import json
import os
import re
import tarfile
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from .run import ROOT, build_latest, load_books

REPO = "anurag22th/ShelfPrice"
STORE_FILE = re.compile(
    r"(?:changes/date=\d{4}-\d{2}-\d{2}/country=[A-Z]{2}/(?P<a>[a-z0-9]+)\.jsonl"
    r"|runs/date=\d{4}-\d{2}-\d{2}/(?P<b>[a-z0-9]+)\.json"
    r"|state/(?P<c>[a-z0-9]+)\.json)")


def download(token, repo=REPO):
    request = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/tarball/data",
        headers={"Authorization": f"Bearer {token}", "User-Agent": "ShelfPrice"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def unpack(archive, out_dir, stores):
    """Write the files belonging to `stores`. Returns how many."""
    written = 0
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        for member in tar.getmembers():
            path = member.name.partition("/")[2]  # drop the archive's top folder
            match = STORE_FILE.fullmatch(path)  # anything unexpected is ignored
            if not (member.isfile() and match):
                continue
            if next(g for g in match.groups() if g) not in stores:
                continue
            target = out_dir / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(tar.extractfile(member).read())
            written += 1
    return written


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "data")
    args = parser.parse_args()
    token = os.environ.get("GH_DATA_TOKEN")
    if not token:
        raise SystemExit("GH_DATA_TOKEN is not set, see the README")

    sources = json.loads((ROOT / "config" / "sources.json").read_text(encoding="utf-8"))
    stores = {s["name"] for s in sources if s.get("runs_on", "github") == "github"}
    args.out.mkdir(parents=True, exist_ok=True)
    print(f"{unpack(download(token), args.out, stores)} files synced")

    latest = build_latest(args.out, datetime.now(timezone.utc).date().isoformat(),
                          load_books(ROOT / "config" / "books.csv"))
    (args.out / "latest_prices.json").write_text(
        json.dumps(latest, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
