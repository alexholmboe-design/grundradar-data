"""Beregning af byggeret for alle kommuner – ud fra rådata i releasen "raadata" – som pakker i releasen "beregnet".

  uv run python beregn.py plan                          # hvilke kommuner skal beregnes (skriver matrix til GitHub)
  uv run python beregn.py koer --kommune 0751 [--registre]
  uv run python beregn.py udgiv                         # læg nye pakker op og opdatér manifest.json (én skribent)

En kommune beregnes igen, når dens rådata har ændret sig (fingeraftrykket "indhold" i raadata/manifest.json), eller
når beregningskoden er ændret (KODE_VERSION – sha256 af scripts og regelfiler), eller når pakken i releasen ikke passer
med manifestet (en afbrudt oplægning). Alle 98 kommuner beregnes ens (Hørsholm også, fra 27/12-2026).

Pakken b-<kode>.tgz har samme indhold som grundradar.dk's byggesæt: web/data/<kode>/ (det, siden viser) og
data/kommuner/<kode>/{ejendomme.gpkg, registre.csv, registre_status.json}. Ingen navne på ejere.

Sikkerhed: fejler et trin, eller falder antallet af boliger mere end 5 % i forhold til sidste pakke, beholdes den
gamle pakke. grundradar.dk har sit eget sikkerhedsnet oven i.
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
TAG, RAA_TAG = "beregnet", "raadata"
REPO = os.environ.get("GITHUB_REPOSITORY", "alexholmboe-design/grundradar-data")
KOMMUNER = json.loads((ROD / "kommuner.json").read_text(encoding="utf-8"))["kommuner"]
STANDARD = "0223"   # Hørsholms filer ligger direkte i data/ og web/data/ (kommune.py) – i pakkerne som alle andres
TRIN = ["05_beregn.py", "06_top50.py", "08_eksport_web.py"]
KIT = ("ejendomme.gpkg", "registre.csv", "registre_status.json")
# Filer, hvis indhold afgør resultatet – ændres én af dem, beregnes alle kommuner igen
KODE = ["05_beregn.py", "05b_registre.py", "06_top50.py", "08_eksport_web.py", "faelles_regler.py", "grundanalyse.py",
        "simulator_data.py", "byggegrund.py", "opslag.py", "kommune.py", "br18.json", "beregner.json", "bbr_tjek.json", "kommuner.json"]
FALD_GRAENSE = 0.05
REGISTRE_MIN = int(os.environ.get("BEREGN_REGISTRE_MIN", "320"))   # så længe må registrene tage; ellers bruges de gamle, og byen beregnes alligevel
REGISTRE_PR_DAG = int(os.environ.get("BEREGN_REGISTRE_PR_DAG", "12"))   # offentlige registre (ca. 30 min pr. kommune)


def kode_version() -> str:
    h = hashlib.sha256()
    planer = sorted(p.relative_to(ROD).as_posix() for p in (ROD / "data").glob("**/lokalplan_regler/*.json"))   # læste lokalplaner
    for f in KODE + planer:
        h.update(f.encode())
        h.update((ROD / f).read_bytes())
    return h.hexdigest()[:16]


def data(kode: str) -> Path:
    return ROD / "data" if kode == STANDARD else ROD / "data" / "kommuner" / kode


def web(kode: str) -> Path:
    return ROD / "web" / "data" if kode == STANDARD else ROD / "web" / "data" / kode


def lokal(navn: str) -> str:
    """Sti i en pakke → sti her. I pakkerne hedder alle kommuner det samme; på disken ligger standardkommunen øverst."""
    return navn.replace(f"web/data/{STANDARD}/", "web/data/", 1).replace(f"data/kommuner/{STANDARD}/", "data/", 1)


# ------------------------------------------------------------------ release
def manifest(tag: str) -> dict:
    url = f"https://github.com/{REPO}/releases/download/{tag}/manifest.json"
    for forsoeg in range(4):
        try:
            r = requests.get(url, timeout=60)
            if r.status_code == 404:
                return {}
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError):
            time.sleep(10 * (forsoeg + 1))
    raise SystemExit(f"Kunne ikke læse {tag}/manifest.json")


def hent_fil(tag: str, navn: str, sha: str | None = None) -> bytes | None:
    url = f"https://github.com/{REPO}/releases/download/{tag}/{navn}"
    for forsoeg in range(4):
        try:
            r = requests.get(url, timeout=900)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            if sha and hashlib.sha256(r.content).hexdigest() != sha:
                raise ValueError("kontrolsum passer ikke")
            return r.content
        except (requests.RequestException, ValueError) as e:
            print(f"  hentning af {tag}/{navn} fejlede ({e}) – prøver igen")
            time.sleep(15 * (forsoeg + 1))
    raise SystemExit(f"Kunne ikke hente {tag}/{navn}")


def gh(*args: str, timeout: int = 1800, repo: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args, *(["-R", REPO] if repo else [])], cwd=ROD, text=True, capture_output=True, timeout=timeout)


def pak_ud(b: bytes, tilladt: tuple[str, ...]) -> list[str]:
    """Pak en tgz ud i repoet – kun under de tilladte stier, ingen ../ eller absolutte stier."""
    navne = []
    with tarfile.open(fileobj=io.BytesIO(b), mode="r:gz") as t:
        medlemmer = t.getmembers()
        for m in medlemmer:
            if not m.isfile() or m.name.startswith("/") or ".." in Path(m.name).parts or \
                    not m.name.startswith(tilladt):
                raise SystemExit(f"Ulovlig sti i pakken: {m.name}")
        for m in medlemmer:
            dest = ROD / m.name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(t.extractfile(m).read())
            navne.append(m.name)
    return navne


def odelagte(bm: dict) -> set[str]:
    """Kommuner, hvis pakke i releasen ikke passer med manifestet (fx når en oplægning blev afbrudt) – beregnes igen."""
    r = gh("api", f"repos/{REPO}/releases/tags/{TAG}", "--jq", ".id", timeout=120, repo=False)
    if r.returncode:
        return set()
    r = gh("api", "--paginate", f"repos/{REPO}/releases/{r.stdout.strip()}/assets?per_page=100", "--jq",
           '.[]|[.name,.digest]|@tsv', timeout=300, repo=False)
    if r.returncode:
        return set()
    aktiver = dict(x.split("\t") for x in r.stdout.splitlines() if x.count("\t") == 1)
    return {n[2:6] for n, v in bm.items() if n.startswith("b-") and
            (n not in aktiver or (aktiver[n].startswith("sha256:") and aktiver[n] != f"sha256:{v['sha256']}"))}


# ------------------------------------------------------------------ plan
def registre_dato(post: dict | None) -> str:
    return (post or {}).get("registre", "") or "2000-01-01"


def cmd_plan(a) -> None:
    raa, bm, kv = manifest(RAA_TAG), manifest(TAG), kode_version()
    valgt, skaeve = [], odelagte(bm)
    if skaeve:
        print("Pakken passer ikke med manifestet – beregnes igen:", " ".join(sorted(skaeve)))
    for k in sorted(KOMMUNER):
        r = raa.get(f"r-{k}.tgz")
        if not r:
            continue
        b = bm.get(f"b-{k}.tgz")
        if a.alle or not b or k in skaeve or b.get("raa_indhold") != r.get("indhold") or b.get("kode") != kv:
            valgt.append(k)
    # Offentlige registre (fredning, natur, jordforurening …) for de længst ventende – højst REGISTRE_PR_DAG
    gammelt = (date.today() - timedelta(days=30)).isoformat()   # højst én gang om måneden pr. kommune
    reg = sorted((k for k in KOMMUNER if f"r-{k}.tgz" in raa
                  and registre_dato(bm.get(f"b-{k}.tgz")) < gammelt),
                 key=lambda k: (registre_dato(bm.get(f"b-{k}.tgz")), k))[:REGISTRE_PR_DAG]
    valgt = sorted(set(valgt) | set(reg))
    # Store kommuner først – de tager længst
    valgt.sort(key=lambda k: -((raa[f"r-{k}.tgz"].get("tal") or {}).get("grunde") or 0))
    matrix = [{"kode": k, "registre": k in reg} for k in valgt]
    print(f"{date.today()}: {len(valgt)} kommuner skal beregnes (kodeversion {kv}), heraf {len(reg)} med registre")
    for v in matrix[:20]:
        print(f"  {v['kode']} {KOMMUNER[v['kode']]['navn']}" + (" + registre" if v["registre"] else ""))
    if gho := os.environ.get("GITHUB_OUTPUT"):
        with open(gho, "a") as f:
            f.write(f"matrix={json.dumps({'include': matrix})}\n")
            f.write(f"antal={len(matrix)}\n")


# ------------------------------------------------------------------ én kommune
def boliger(kode: str) -> int:
    f = web(kode) / "soeg.json"
    return len(json.loads(f.read_text(encoding="utf-8"))) if f.exists() else 0


def pak(kode: str) -> tuple[bytes, str]:
    filer = [(p, f"web/data/{kode}/{p.relative_to(web(kode)).as_posix()}") for p in sorted(web(kode).rglob("*"))
             if p.is_file() and not (kode == STANDARD and p.relative_to(web(kode)).parts[0].isdigit())]
    filer += [(data(kode) / n, f"data/kommuner/{kode}/{n}") for n in KIT if (data(kode) / n).exists()]
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0, compresslevel=6) as gz, tarfile.open(fileobj=gz, mode="w") as t:
        for sti, navn in filer:
            b = sti.read_bytes()
            ti = tarfile.TarInfo(navn)
            ti.size, ti.mtime, ti.mode = len(b), 0, 0o644
            t.addfile(ti, io.BytesIO(b))
    b = buf.getvalue()
    return b, hashlib.sha256(b).hexdigest()


def faerre_registre(foer: bytes | None, nu: bytes) -> list[str]:
    """Registre, der var tjekket sidst, men ikke svarede nu."""
    try:
        gl, ny = (json.loads(x or b"{}").get("tjekket") or {} for x in (foer, nu))
    except ValueError:
        return []
    return [k for k, v in gl.items() if v and not ny.get(k)]


def cmd_koer(a) -> int:
    kode = a.kommune
    t0 = time.time()
    raa, bm = manifest(RAA_TAG), manifest(TAG)
    r = raa.get(f"r-{kode}.tgz")
    if not r:
        print(f"✗ Ingen rådata for {kode}")
        return 1
    pak_ud(hent_fil(RAA_TAG, f"r-{kode}.tgz", r["sha256"]), (f"{data(kode).relative_to(ROD).as_posix()}/",))
    gammel = bm.get(f"b-{kode}.tgz") or {}
    # Registre: fra sidste pakke – eller fra startpakken registre.tgz (første gang)
    if gammel:
        # Kun registrene bruges herfra. Passer pakken ikke med manifestet (afbrudt oplægning), er den stadig hel – brug den
        b = hent_fil(TAG, f"b-{kode}.tgz")
    if gammel and b:
        with tarfile.open(fileobj=io.BytesIO(b), mode="r:gz") as t:
            for n in ("registre.csv", "registre_status.json"):
                try:
                    m = t.getmember(f"data/kommuner/{kode}/{n}")
                except KeyError:
                    continue
                (data(kode) / n).write_bytes(t.extractfile(m).read())
    elif (s := hent_fil(TAG, "registre.tgz")) is not None:
        with tarfile.open(fileobj=io.BytesIO(s), mode="r:gz") as t:
            for n in ("registre.csv", "registre_status.json"):
                try:
                    m = t.getmember(f"{kode}/{n}")
                except KeyError:
                    continue
                (data(kode) / n).write_bytes(t.extractfile(m).read())
    reg_ok = True
    har_registre = (data(kode) / "registre.csv").exists()
    if not har_registre and not a.registre:   # aldrig en pakke uden fund i registrene (første gang for en kommune)
        print("  Ingen registre fra før – de hentes nu")
        a.registre = True
    # Registrene slås op for de ejendomme, 05_beregn.py lige har fundet – derfor først bagefter (før 27/12-2026 kørte de
    # forrest, fejlede hver gang og blev aldrig fornyet)
    trin = [TRIN[0], *(["05b_registre.py"] if a.registre else []), *TRIN[1:]]
    reg_filer = [data(kode) / n for n in ("registre.csv", "registre_status.json")]
    reg_foer = {f: f.read_bytes() for f in reg_filer if f.exists()}
    env = {**os.environ, "KOMMUNE": kode, "BEREGN_OFFENTLIG": "1"}
    for s in trin:
        t = time.time()
        print(f"\n▶ {s} (kommune {kode}) · {time.strftime('%H:%M')}", flush=True)
        try:
            p = subprocess.run([sys.executable, s], cwd=ROD, env=env,
                               timeout=REGISTRE_MIN * 60 if s == "05b_registre.py" and har_registre else None)
        except subprocess.TimeoutExpired:
            print(f"  stoppet efter {REGISTRE_MIN} min.")
            p = subprocess.CompletedProcess([s], 1)
        print(f"  ⏱ {(time.time() - t) / 60:.1f} min", flush=True)
        if p.returncode:
            if s == "05b_registre.py" and har_registre:   # registrene er en tilføjelse – beregn med de gamle, prøv igen en anden dag
                print("  registrene kunne ikke hentes – de gamle bruges")
                reg_ok = False
                for f, b in reg_foer.items():
                    f.write_bytes(b)
                continue
            print(f"✗ {s} fejlede (exit {p.returncode}) – den gamle pakke beholdes")
            return 1
        if s == "05b_registre.py" and har_registre and (tabt := faerre_registre(reg_foer.get(reg_filer[1]), reg_filer[1].read_bytes())):
            print(f"  {', '.join(tabt)} svarede ikke – de gamle registre beholdes, og der prøves igen i morgen")
            reg_ok = False
            for f, b in reg_foer.items():
                f.write_bytes(b)
    n, gl = boliger(kode), gammel.get("boliger") or 0
    if n == 0:
        print("✗ 0 boliger – noget er galt; den gamle pakke beholdes")
        return 1
    if gl and n < gl * (1 - FALD_GRAENSE):
        print(f"✗ boliger: {gl} → {n} (mere end {FALD_GRAENSE:.0%} færre) – den gamle pakke beholdes")
        return 1
    b, sha = pak(kode)
    UD.mkdir(exist_ok=True)
    (UD / f"b-{kode}.tgz").write_bytes(b)
    post = {"sha256": sha, "bytes": len(b), "boliger": n, "raa_sha256": r["sha256"], "raa_indhold": r.get("indhold"),
            "tal": r.get("tal"), "hentet": r.get("hentet"), "kode": kode_version(),
            "registre": date.today().isoformat() if a.registre and reg_ok else gammel.get("registre", ""),
            "tid": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "minutter": round((time.time() - t0) / 60, 1)}
    (UD / f"b-{kode}.json").write_text(json.dumps(post))
    print(f"✓ b-{kode}.tgz {len(b) / 1e6:.1f} MB · {n} boliger (før {gl})")
    return 0


# ------------------------------------------------------------------ udgiv (én skribent)
def cmd_udgiv(a) -> int:
    m = manifest(TAG)
    poster = {p.stem: json.loads(p.read_text()) for p in sorted(UD.rglob("b-*.json"))}
    if not poster:
        print("Ingen nye pakker.")
        return 0
    if gh("release", "view", TAG).returncode:
        r = gh("release", "create", TAG, "--title", "Beregnet byggeret (dagligt)",
               "--notes", "Byggeret pr. kommune, beregnet ud fra releasen raadata. Lægges op automatisk af beregn.py.")
        if r.returncode:
            raise SystemExit(r.stderr)
    lagt_op, mf = 0, UD / "manifest.json"
    for navn, post in poster.items():
        fil = next(UD.rglob(f"{navn}.tgz"), None)
        if fil is None or hashlib.sha256(fil.read_bytes()).hexdigest() != post["sha256"]:
            print(f"✗ {navn}: pakken mangler eller passer ikke med kontrolsummen – springes over")
            continue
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
        m[f"{navn}.tgz"] = post
        if lagt_op % 10 == 0:   # afbrydes oplægningen, er højst de sidste 10 pakker foran manifestet (plan beregner dem igen)
            mf.write_text(json.dumps(m, indent=1, sort_keys=True))
            gh("release", "upload", TAG, str(mf), "--clobber")
    mf.write_text(json.dumps(m, indent=1, sort_keys=True))
    r = gh("release", "upload", TAG, str(mf), "--clobber")
    if r.returncode:
        raise SystemExit(r.stderr)
    print(f"✓ {lagt_op} pakker lagt op · {len(m)} kommuner i manifestet")
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    s = p.add_subparsers(dest="cmd", required=True)
    q = s.add_parser("plan")
    q.add_argument("--alle", action="store_true", help="beregn alle kommuner igen")
    q = s.add_parser("koer")
    q.add_argument("--kommune", required=True)
    q.add_argument("--registre", action="store_true", help="hent også offentlige registre (ca. 30 min)")
    s.add_parser("udgiv")
    a = p.parse_args()
    if a.cmd == "koer" and a.kommune not in KOMMUNER:
        raise SystemExit(f"Kommune {a.kommune} beregnes ikke her")
    return {"plan": cmd_plan, "koer": cmd_koer, "udgiv": cmd_udgiv}[a.cmd](a) or 0


if __name__ == "__main__":
    sys.exit(main())
