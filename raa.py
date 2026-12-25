"""Daglig hentning af offentlige ejendomsdata for alle danske kommuner – som pakker i releasen "raadata".

  uv run python raa.py plan                       # hvilke kommuner skal hentes i nat (skriver matrix til GitHub)
  uv run python raa.py koer --kommune 0751 --maade fuld|let
  uv run python raa.py udgiv                      # læg nye pakker op og opdatér manifest.json (én skribent)

Kilder (alle åbne): Datafordeleren (Matriklen, BBR, DAR, GeoDanmark, Ejendomsvurdering), Plandata.dk og
OpenStreetMap (© OpenStreetMap-bidragydere, ODbL). Pakkerne indeholder ingen navne på ejere.

Hver pakke (r-<kode>.tgz) er deterministisk (sorteret, mtime 0): en uændret kommune giver samme sha256 og lægges ikke
op igen. manifest.json: {"r-<kode>.tgz": {sha256, bytes, hentet, fuld, tal{...}}}.

Sikkerhed før en pakke lægges op: falder antallet af jordstykker, adresser eller bygninger mere end 5 % i forhold til
sidste pakke, eller fejler et trin, beholdes den gamle pakke (intet lægges op for kommunen).
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

ROD = Path(__file__).resolve().parent
UD = ROD / "ud"
TAG = "raadata"
REPO = os.environ.get("GITHUB_REPOSITORY", "alexholmboe-design/grundradar-data")
KOMMUNER = json.loads((ROD / "kommuner.json").read_text(encoding="utf-8"))["kommuner"]
STANDARD = "0223"
RAA = ("bygninger.gpkg", "etager.csv", "enheder.csv", "ejerforhold.csv", "bbr_hentet.txt", "grunde.gpkg", "sfe.csv",
       "ejerlejligheder.csv", "adresser.csv", "veje.gpkg", "bygninger_geodk.gpkg", "vurderinger.csv",
       "kommuneplanrammer.gpkg", "lokalplan_delomraader.gpkg", "lokalplaner.gpkg", "stoej.gpkg", "energi.json")
TRIN_FULD = ["01_hent_planer.py", "02_hent_grunde.py", "02b_hent_adresser.py", "02c_hent_veje.py",
             "03_hent_bygninger.py", "03b_hent_geodanmark.py", "03c_hent_stoej.py", "03d_hent_energi.py", "04_hent_vurderinger.py"]
TRIN_LET = ["01_hent_planer.py", "02_hent_grunde.py", "02b_hent_adresser.py", "03_hent_bygninger.py", "03d_hent_energi.py"]
FALD_GRAENSE = 0.05      # mere end 5 % færre end sidst = noget er galt hos kilden
LOFT = 20_000            # gamle hentninger stoppede ved 20.000 jordstykker – så må tallet gerne stige meget
STANDARD_DATO = "2026-11-25"
MAT_VAEGT = 5


def mappe(kode: str) -> Path:
    base = Path(os.environ.get("DATA_DIR") or ROD / "data")
    return base if kode == STANDARD else base / "kommuner" / kode


def arc(kode: str, navn: str) -> str:
    """Stien i pakken – samme layout som i datamappen (data/ for Hørsholm, data/kommuner/<kode>/ for resten)."""
    return f"data/{navn}" if kode == STANDARD else f"data/kommuner/{kode}/{navn}"


# ------------------------------------------------------------------ manifest og release
def manifest() -> dict:
    url = f"https://github.com/{REPO}/releases/download/{TAG}/manifest.json"
    for forsoeg in range(4):
        try:
            r = requests.get(url, timeout=60)
            if r.status_code == 404:
                return {}
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError):
            time.sleep(10 * (forsoeg + 1))
    raise SystemExit("Kunne ikke læse manifest.json")


def gh(*args: str, timeout: int = 1800) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args, "-R", REPO], cwd=ROD, text=True, capture_output=True, timeout=timeout)


# ------------------------------------------------------------------ plan
def _tael(tjeneste: str, felt: str, kfelt: str, kode: str, fra: str, loft: int = 5000) -> int:
    import daf
    nu = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    n, efter = 0, None
    while n < loft:
        a = f', after: "{efter}"' if efter else ""
        q = ('query { %s(first: 1000%s, virkningstid: "%s", registreringstid: "%s", where: { %s: { eq: "%s" }, '
             'registreringFra: { gte: "%sT00:00:00Z" } }) { pageInfo { hasNextPage endCursor } nodes { id_lokalId } } }'
             % (felt, a, nu, nu, kfelt, kode, fra))
        d = daf.graphql(tjeneste, q)[felt]
        n += len(d["nodes"])
        if not d["pageInfo"]["hasNextPage"]:
            break
        efter = d["pageInfo"]["endCursor"]
    return n


def cmd_plan(a) -> None:
    m = manifest()
    idag = date.today().isoformat()
    mangler = [k for k in sorted(KOMMUNER) if f"r-{k}.tgz" not in m]
    # Først alle uden pakke (fuld), så de længst ventende fulde (veje, vurderinger, GeoDanmark), så lette med ændringer
    rot = sorted((k for k in KOMMUNER if k not in mangler), key=lambda k: (m[f"r-{k}.tgz"].get("fuld", ""), k))
    fuld = mangler + rot[:max(0, a.fulde)]
    let, aend = [], {}
    if a.let:
        for k in sorted(KOMMUNER):
            if k in fuld:
                continue
            fra = (date.fromisoformat(m[f"r-{k}.tgz"].get("hentet", STANDARD_DATO)) - timedelta(days=1)).isoformat()
            try:
                bbr = _tael("BBR/v2", "BBR_Bygning", "kommunekode", k, fra)
                mat = _tael("MAT/v2", "MAT_Jordstykke", "kommuneLokalId", k, fra)
                aend[k] = bbr + MAT_VAEGT * mat
            except Exception as e:  # noqa: BLE001 – hellere hente én for meget end overse ændringer
                print(f"  {k}: kunne ikke tælle ændringer ({str(e)[:80]}) – hentes")
                aend[k] = 1
            if aend[k] > 0 or m[f"r-{k}.tgz"].get("hentet", "") < (date.today() - timedelta(days=7)).isoformat():
                let.append(k)   # ændringer – eller mere end en uge siden sidst (Plandata, adresser)
        let.sort(key=lambda k: -aend.get(k, 0))
    valgt = [{"kode": k, "maade": "fuld"} for k in fuld] + [{"kode": k, "maade": "let"} for k in let]
    valgt = valgt[:a.maks]
    print(f"{idag}: {len(mangler)} uden pakke, {len(fuld)} fulde, {len(let)} lette – {len(valgt)} i alt")
    for v in valgt[:20]:
        print(f"  {v['kode']} {KOMMUNER[v['kode']]['navn']} ({v['maade']})")
    if gho := os.environ.get("GITHUB_OUTPUT"):
        with open(gho, "a") as f:
            f.write(f"matrix={json.dumps({'include': valgt})}\n")
            f.write(f"antal={len(valgt)}\n")


# ------------------------------------------------------------------ én kommune
def tal(kode: str) -> dict:
    """Antal jordstykker, adresser og bygninger – bruges til at opdage, hvis en kilde pludselig svarer med for lidt."""
    import pyogrio
    d, ud = mappe(kode), {}
    for navn, fil in (("grunde", "grunde.gpkg"), ("bygninger", "bygninger.gpkg")):
        f = d / fil
        ud[navn] = pyogrio.read_info(f)["features"] if f.exists() else 0
    f = d / "adresser.csv"
    ud["adresser"] = max(0, sum(1 for _ in f.open(encoding="utf-8")) - 1) if f.exists() else 0
    return ud


def indhold(kode: str) -> str:
    """Fingeraftryk af selve dataene – uafhængigt af rækkefølge, tidsstempler i GeoPackage og hentedatoen.
    Hjemmesiden beregner kun en kommune igen, når dette ændrer sig (sha256 af pakken skifter hver nat)."""
    import pandas as pd
    import pyogrio
    h = hashlib.sha256()
    d = mappe(kode)
    for n in RAA:
        f = d / n
        if not f.exists() or n.endswith(".txt"):
            continue
        h.update(n.encode())
        if n.endswith(".json"):   # energi.json: {bfe: [klasse, fra, til]} – sorteret, så rækkefølgen ikke tæller
            h.update(json.dumps(json.loads(f.read_text(encoding="utf-8")), sort_keys=True).encode())
            continue
        if n.endswith(".csv"):
            df = pd.read_csv(f, low_memory=False)
        else:
            df = pyogrio.read_dataframe(f)
            if "geometry" in df:
                df["geometry"] = df.geometry.to_wkb(hex=True)
        for c in df.columns:   # "1" og "1.0" er det samme tal
            if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c]):
                df[c] = df[c].astype("float64")
        df = df.reindex(sorted(df.columns), axis=1)
        h.update(",".join(df.columns).encode())
        r = pd.util.hash_pandas_object(df, index=False).sort_values()
        h.update(r.to_numpy().tobytes())
    return h.hexdigest()


def pak(kode: str) -> tuple[bytes, str]:
    buf = io.BytesIO()
    d = mappe(kode)
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0, compresslevel=6) as gz, tarfile.open(fileobj=gz, mode="w") as t:
        for n in RAA:
            f = d / n
            if not f.exists():
                continue
            data = f.read_bytes()
            ti = tarfile.TarInfo(arc(kode, n))
            ti.size, ti.mtime, ti.mode = len(data), 0, 0o644
            t.addfile(ti, io.BytesIO(data))
    b = buf.getvalue()
    return b, hashlib.sha256(b).hexdigest()


def pak_ud(b: bytes, kode: str) -> None:
    with tarfile.open(fileobj=io.BytesIO(b), mode="r:gz") as t:
        for medlem in t.getmembers():
            navn = medlem.name
            if not medlem.isfile() or navn.startswith("/") or ".." in Path(navn).parts or \
                    not navn.startswith(arc(kode, "")) or "/" in navn[len(arc(kode, "")):]:
                raise SystemExit(f"Ulovlig sti i pakken: {navn}")
            dest = mappe(kode) / Path(navn).name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(t.extractfile(medlem).read())


def hent_gammel(kode: str, m: dict) -> bool:
    navn = f"r-{kode}.tgz"
    if navn not in m:
        return False
    url = f"https://github.com/{REPO}/releases/download/{TAG}/{navn}"
    for forsoeg in range(4):
        try:
            r = requests.get(url, timeout=600)
            r.raise_for_status()
            if hashlib.sha256(r.content).hexdigest() != m[navn]["sha256"]:
                raise ValueError("kontrolsum passer ikke")
            pak_ud(r.content, kode)
            return True
        except (requests.RequestException, ValueError) as e:
            print(f"  hentning af {navn} fejlede ({e}) – prøver igen")
            time.sleep(15 * (forsoeg + 1))
    raise SystemExit(f"Kunne ikke hente {navn}")


def cmd_koer(a) -> int:
    kode, maade = a.kommune, a.maade
    m = manifest()
    gammel = m.get(f"r-{kode}.tgz", {})
    if maade == "let" and not hent_gammel(kode, m):
        maade = "fuld"   # ingen pakke endnu – kun en fuld hentning kan bygge den
    t0 = time.time()
    for trin in (TRIN_LET if maade == "let" else TRIN_FULD):
        args = [sys.executable, trin]
        if trin == "03_hent_bygninger.py" and maade == "let" and gammel.get("hentet"):
            args += ["--siden", (date.fromisoformat(gammel["hentet"]) - timedelta(days=1)).isoformat()]
        t = time.time()
        print(f"\n▶ {trin} (kommune {kode}, {maade}) · {time.strftime('%H:%M')}", flush=True)
        p = subprocess.run(args, cwd=ROD, env={**os.environ, "KOMMUNE": kode})
        print(f"  ⏱ {(time.time() - t) / 60:.1f} min", flush=True)
        if p.returncode == 75 and gammel:
            print(f"• {trin}: Datafordeleren svarede tomt – den gamle pakke beholdes (prøves igen i nat)")
            return 0
        if p.returncode:
            print(f"✗ {trin} fejlede (exit {p.returncode}) – den gamle pakke beholdes")
            return 1
    nye = tal(kode)
    for felt, n in nye.items():
        gl = (gammel.get("tal") or {}).get(felt, 0)
        if n == 0:
            print(f"✗ {felt}: 0 – noget er galt; den gamle pakke beholdes")
            return 1
        if gl and n < gl * (1 - FALD_GRAENSE):
            print(f"✗ {felt}: {gl} → {n} (mere end {FALD_GRAENSE:.0%} færre) – den gamle pakke beholdes")
            return 1
    if nye["grunde"] == LOFT:
        print(f"✗ grunde: præcis {LOFT} – hentningen ser ud til at være stoppet ved Datafordelerens loft")
        return 1
    b, sha = pak(kode)
    UD.mkdir(exist_ok=True)
    (UD / f"r-{kode}.tgz").write_bytes(b)
    idag = date.today().isoformat()
    post = {"sha256": sha, "indhold": indhold(kode), "bytes": len(b), "hentet": idag, "fuld": idag if maade == "fuld" else gammel.get("fuld", ""),
            "tal": nye, "maade": maade, "minutter": round((time.time() - t0) / 60, 1)}
    (UD / f"r-{kode}.json").write_text(json.dumps(post))
    aendret = "uændret" if post["indhold"] == gammel.get("indhold") else "ny"
    print(f"✓ r-{kode}.tgz {len(b) / 1e6:.1f} MB ({aendret}) · {nye}")
    return 0


# ------------------------------------------------------------------ udgiv (én skribent)
def cmd_udgiv(a) -> int:
    m = manifest()
    poster = {p.stem: json.loads(p.read_text()) for p in sorted(UD.rglob("r-*.json"))}
    if not poster:
        print("Ingen nye pakker.")
        return 0
    if gh("release", "view", TAG).returncode:
        r = gh("release", "create", TAG, "--title", "Rådata (dagligt)", "--latest",
               "--notes", "Offentlige ejendomsdata pr. kommune. Lægges op automatisk af raa.py – se README.")
        if r.returncode:
            raise SystemExit(r.stderr)
    lagt_op, uaendret = 0, 0
    for navn, post in poster.items():
        fil = next(UD.rglob(f"{navn}.tgz"), None)
        if fil is None or hashlib.sha256(fil.read_bytes()).hexdigest() != post["sha256"]:
            print(f"✗ {navn}: pakken mangler eller passer ikke med kontrolsummen – springes over")
            continue
        if m.get(f"{navn}.tgz", {}).get("sha256") != post["sha256"]:
            for forsoeg in range(5):
                try:
                    r = gh("release", "upload", TAG, str(fil), "--clobber", timeout=1200)
                except subprocess.TimeoutExpired:
                    continue
                if not r.returncode:
                    break
                print(f"  upload af {navn} fejlede ({r.stderr.strip()[:100]}) – prøver igen")
                time.sleep(10)
            else:
                print(f"✗ {navn}: kunne ikke lægges op – den gamle pakke beholdes")
                continue
            lagt_op += 1
        else:
            uaendret += 1
        m[f"{navn}.tgz"] = post
    mf = UD / "manifest.json"
    mf.write_text(json.dumps(m, indent=1, sort_keys=True))
    r = gh("release", "upload", TAG, str(mf), "--clobber")
    if r.returncode:
        raise SystemExit(r.stderr)
    print(f"✓ {lagt_op} pakker lagt op, {uaendret} uændrede · {len(m)} kommuner i manifestet")
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    s = p.add_subparsers(dest="cmd", required=True)
    q = s.add_parser("plan")
    q.add_argument("--fulde", type=int, default=int(os.environ.get("RAA_FULDE", "4")))
    q.add_argument("--maks", type=int, default=int(os.environ.get("RAA_MAKS", "250")))
    q.add_argument("--ingen-let", dest="let", action="store_false")
    q = s.add_parser("koer")
    q.add_argument("--kommune", required=True)
    q.add_argument("--maade", choices=("fuld", "let"), default="let")
    s.add_parser("udgiv")
    a = p.parse_args()
    if a.cmd == "koer" and a.kommune not in KOMMUNER:
        raise SystemExit(f"Ukendt kommune {a.kommune}")
    return {"plan": cmd_plan, "koer": cmd_koer, "udgiv": cmd_udgiv}[a.cmd](a) or 0


if __name__ == "__main__":
    sys.exit(main())
