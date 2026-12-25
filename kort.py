"""Kortets data for hele landet: vektorfliser og talkolonner som én pakke i releasen "kort".

  uv run python kort.py            # hent beregnede pakker, byg kortet (kort_fliser.py) og læg kort.tgz op
  uv run python kort.py --lokalt   # byg uden at lægge op

Kilder: b-<kode>.tgz (releasen beregnet), planerne i r-<kode>.tgz (releasen raadata) og – for Hørsholm, som
grundradar.dk selv beregner – de tal, der allerede vises på grundradar.dk. Ingen navne på ejere.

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

import requests

import beregn
from beregn import KOMMUNER, RAA_TAG, ROD, STANDARD, TAG, UD, gh, hent_fil, manifest

KORT_TAG = "kort"
SIDE = "https://grundradar.dk"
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
            dest = ROD / m.name
            dest.parent.mkdir(parents=True, exist_ok=True)
            with t.extractfile(m) as kilde, open(dest, "wb") as ud:
                shutil.copyfileobj(kilde, ud)
            n += 1
    return n


def hent_kommune(k: str, bm: dict, raa: dict) -> str | None:
    r = raa.get(f"r-{k}.tgz")
    if r:
        udvalg(hent_fil(RAA_TAG, f"r-{k}.tgz", r["sha256"]), lambda n: n.endswith(PLANER) or (k == STANDARD and n.endswith(("grunde.gpkg", "vurderinger.csv", "ejerforhold.csv"))))
    if k == STANDARD:
        return None
    b = bm.get(f"b-{k}.tgz")
    if not b:
        return k
    udvalg(hent_fil(TAG, f"b-{k}.tgz", b["sha256"]),
           lambda n: n.startswith(f"web/data/{k}/grunde/") or n in (f"web/data/{k}/soeg.json", f"data/kommuner/{k}/ejendomme.gpkg"))
    return None


def hent_side(sti: str) -> bytes:
    for forsoeg in range(5):
        try:
            r = requests.get(SIDE + sti, timeout=120, headers={"User-Agent": "grundradar-data"})
            r.raise_for_status()
            return r.content
        except requests.RequestException as e:
            print(f"  {sti}: {e} – prøver igen")
            time.sleep(10 * (forsoeg + 1))
    raise SystemExit(f"Kunne ikke hente {SIDE}{sti}")


def hoersholm() -> None:
    """Hørsholm ud fra grundradar.dk's egne, offentlige filer: tallene derfra, de præcise skel fra Matriklen."""
    import geopandas as gpd
    import pandas as pd
    import pyogrio
    (WEB / "grunde").mkdir(parents=True, exist_ok=True)
    (WEB / "soeg.json").write_bytes(hent_side("/data/soeg.json"))
    grunde: dict[int, dict] = {}
    for i in range(50):
        b = hent_side(f"/data/grunde/{i:02d}.json")
        (WEB / "grunde" / f"{i:02d}.json").write_bytes(b)
        grunde |= {int(k): v for k, v in json.loads(b).items()}
    # Kortfilen kan være delt i flere dele
    f = json.loads(hent_side("/data/ejendomme.geojson"))
    dele = f["features"]
    for nr in range(2, int(f.get("dele") or 1) + 1):
        dele += json.loads(hent_side(f"/data/ejendomme-{nr}.geojson"))["features"]
    d = gpd.GeoDataFrame.from_features(dele, crs=4326).to_crs(25832)
    d["bf"] = pd.to_numeric(d["bf"], errors="coerce").fillna(0).astype("int64")
    skel = pyogrio.read_dataframe(DATA / "grunde.gpkg", columns=["bfe"])
    skel["bfe"] = pd.to_numeric(skel["bfe"], errors="coerce").fillna(0).astype("int64")
    skel = skel[skel["bfe"] > 0].dissolve("bfe").geometry.to_crs(25832)
    praecis = d["bf"].map(skel)
    d["geometry"] = gpd.GeoSeries(praecis.where(praecis.notna(), d.geometry), crs=25832)
    vur = pd.read_csv(DATA / "vurderinger.csv", usecols=["bfe", "grundvaerdi"]).drop_duplicates("bfe").set_index("bfe")["grundvaerdi"]
    ejf = pd.read_csv(DATA / "ejerforhold.csv", dtype={"ejerforholdskode": str})
    ejf = ejf[ejf["ejendomstype"] == 1].drop_duplicates("bfe")
    ejf = pd.Series(ejf["ejerforholdskode"].values, index=pd.to_numeric(ejf["bfe"], errors="coerce").fillna(0).astype("int64"))
    ejf = ejf[~ejf.index.duplicated()]
    kol = lambda n: d[n] if n in d else pd.Series([None] * len(d), index=d.index)   # noqa: E731
    ud = gpd.GeoDataFrame({
        "bfe": d["bf"], "grundareal": kol("ga"), "kategori": d["k"].map(lambda k: "Ikke boligjord" if k == "x" else "Boligejendom"),
        "bebyggelse": d["k"].map({"u": "Ubebygget"}).fillna("Bebygget"), "investeringsscore": kol("s"), "bebyggelsespct": kol("p"),
        "uudnyttet_byggeret": kol("u"), "max_etager": kol("et"), "kan_udstykkes": kol("ku").fillna(0).astype(int).astype(bool),
        "netto_vaerdi_byggeret": kol("nv"), "eksisterende_etageareal": kol("ek"), "aeldste_opfoert": kol("o"),
        "lokalplan_nr": kol("ln"), "ejendomsvaerdi": kol("ev"), "grundvaerdi": d["bf"].map(vur), "boligpris_m2": kol("bp"),
        "min_grund": pd.to_numeric(kol("mg"), errors="coerce"), "byggeret_omraade": kol("om").fillna(0).astype(int).astype(bool),
        "ejerforholdskode": d["bf"].map(ejf), "adresse": d["bf"].map(lambda i: grunde.get(i, {}).get("a")),
        "forening": d["bf"].map(lambda i: bool(grunde.get(i, {}).get("fo")))}, geometry=d.geometry, crs=25832)
    (DATA / "ejendomme.gpkg").unlink(missing_ok=True)
    ud.to_file(DATA / "ejendomme.gpkg", driver="GPKG")
    print(f"✓ Hørsholm: {len(ud)} ejendomme fra {SIDE}, {int(praecis.notna().sum())} med præcise skel")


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
    hoersholm()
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
