"""Kortets data for hele landet: vektorfliser og talkolonner som én pakke i releasen "kort".

  uv run python kort.py            # hent beregnede pakker, byg kortet (kort_fliser.py) og læg kort.tgz op
  uv run python kort.py --lokalt   # byg uden at lægge op

Kilder: b-<kode>.tgz (releasen beregnet) og planerne i r-<kode>.tgz (releasen raadata) – ens for alle 98 kommuner.
Ingen navne på ejere.

Sikkerhed: mangler en kommune, eller falder antallet af boliger mere end 2 %, beholdes den gamle pakke.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tarfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import beregn
from beregn import KOMMUNER, RAA_TAG, ROD, TAG, UD, gh, hent_fil, lokal, manifest

KORT_TAG = "kort"
WEB, DATA = ROD / "web" / "data", ROD / "data"
PLANER = ("lokalplaner.gpkg", "kommuneplanrammer.gpkg")


def udvalg(b: bytes, med) -> int:
    """Pak kun de filer ud, som med(navn) godkender. Ulovlige stier afvises."""
    n = 0
    with tarfile.open(fileobj=io.BytesIO(b), mode="r:gz") as t:
        for m in t:
            if not m.isfile() or not med(m.name):
                continue
            if m.name.startswith("/") or ".." in Path(m.name).parts or not m.name.startswith(("web/data/", "data/")):
                raise SystemExit(f"Ulovlig sti i pakken: {m.name}")
            dest = ROD / lokal(m.name)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with t.extractfile(m) as kilde, open(dest, "wb") as ud:
                shutil.copyfileobj(kilde, ud)
            n += 1
    return n


def hent_kommune(k: str, bm: dict, raa: dict) -> str | None:
    r = raa.get(f"r-{k}.tgz")
    if r:
        udvalg(hent_fil(RAA_TAG, f"r-{k}.tgz", r["sha256"]), lambda n: n.endswith(PLANER))
    b = bm.get(f"b-{k}.tgz")
    if not b:
        return k
    udvalg(hent_fil(TAG, f"b-{k}.tgz", b["sha256"]),
           lambda n: n.startswith(f"web/data/{k}/grunde/") or n in (f"web/data/{k}/soeg.json", f"data/kommuner/{k}/ejendomme.gpkg"))
    return None


def pak() -> bytes:
    filer = [p for p in sorted((WEB / "kort").rglob("*")) if p.is_file()]
    filer += [p for p in sorted(WEB.glob("**/*.bin")) if p.name in ("kol.bin", "navn.bin")]
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0, compresslevel=1) as gz, tarfile.open(fileobj=gz, mode="w") as t:
        for p in filer:
            b = p.read_bytes()
            ti = tarfile.TarInfo(p.relative_to(ROD).as_posix())
            ti.size, ti.mtime, ti.mode = len(b), 0, 0o644
            t.addfile(ti, io.BytesIO(b))
    print(f"✓ {len(filer)} filer · største {max(p.stat().st_size for p in filer) / 1e6:.1f} MB")
    return buf.getvalue()


def main() -> int:
    t0 = time.time()
    bm, raa = manifest(TAG), manifest(RAA_TAG)
    with ThreadPoolExecutor(6) as ex:
        mangler = [k for k in ex.map(lambda k: hent_kommune(k, bm, raa), sorted(KOMMUNER)) if k]
    if mangler:
        print(f"✗ Ingen beregnet pakke for {', '.join(mangler)} – det gamle kort beholdes")
        return 1
    print(f"✓ Data hentet · {time.time() - t0:.0f} s", flush=True)
    subprocess.run([sys.executable, "-W", "ignore", "kort_fliser.py", "byg"], cwd=ROD, check=True)
    antal = json.loads((WEB / "kort" / "indeks.json").read_text())["antal"]
    n, gammel = sum(antal.values()), manifest(KORT_TAG)
    if len(antal) != len(KOMMUNER) or min(antal.values()) == 0 or n < (gammel.get("boliger") or 0) * .98:
        print(f"✗ {len(antal)} kommuner og {n} boliger (før {gammel.get('boliger')}) – det gamle kort beholdes")
        return 1
    b = pak()
    UD.mkdir(exist_ok=True)
    (UD / "kort.tgz").write_bytes(b)
    m = {"sha256": hashlib.sha256(b).hexdigest(), "bytes": len(b), "boliger": n, "kommuner": len(antal),
         "tid": datetime.now(timezone.utc).isoformat(timespec="seconds"), "minutter": round((time.time() - t0) / 60, 1)}
    (UD / "manifest.json").write_text(json.dumps(m, indent=1))
    print(json.dumps(m))
    if "--lokalt" in sys.argv:
        return 0
    if gh("release", "view", KORT_TAG).returncode:
        r = gh("release", "create", KORT_TAG, "--title", "Kortet (hele landet)", "--latest=false",
               "--notes", "Vektorfliser og talkolonner til grundradar.dk/kort. Lægges op automatisk af kort.py.")
        if r.returncode:
            raise SystemExit(r.stderr)
    for fil in ("kort.tgz", "manifest.json"):   # manifestet sidst: først da gælder den nye pakke
        for forsoeg in range(5):
            r = gh("release", "upload", KORT_TAG, str(UD / fil), "--clobber")
            if not r.returncode:
                break
            time.sleep(15)
        else:
            raise SystemExit(f"Kunne ikke lægge {fil} op: {r.stderr[:200]}")
    print(f"✓ Kortet er lagt op ({len(b) / 1e6:.0f} MB, {n:,} boliger, {(time.time() - t0) / 60:.1f} min)")
    return 0


if __name__ == "__main__":
    assert beregn.STANDARD == "0223"
    sys.exit(main())
