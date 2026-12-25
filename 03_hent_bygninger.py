"""Trin 3b: Hent BBR-data for Hørsholm fra Datafordeleren (GraphQL).

Tre tabeller, alle filtreret på kommunekode 0223:
  - bygninger  (anvendelse, opførelsesår, arealer, koordinat, jordstykke)
  - etager     (areal pr. etage, kælder, udnyttet tagetage) – til etageareal efter BR
  - enheder    (boligenheder) – til at finde foreninger/etageejendomme
Vi henter 1000 ad gangen og "bladrer" videre med en cursor.

  --siden 2026-12-08: hent KUN de rækker, der er registreret (ændret) siden datoen, og flet dem ind i de gemte filer
  (samme id erstattes). Bruges af den ugentlige opdatering, så hele landet kan nås hver uge. Den fulde hentning
  (uden --siden) kører stadig i den månedlige rotation og retter evt. slettede rækker.
"""
import argparse
import re
from pathlib import Path

from datetime import datetime, timezone

import geopandas as gpd
import pandas as pd
from shapely import wkt

import daf
import kommune  # hvilken kommune (kommuner.json)

NU = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
TID = f'virkningstid: "{NU}", registreringstid: "{NU}"'

FELTER = {
    "BBR_Bygning": """id_lokalId status jordstykke
        byg021BygningensAnvendelse byg026Opfoerelsesaar
        byg038SamletBygningsareal byg039BygningensSamledeBoligAreal byg041BebyggetAreal
        byg042ArealIndbyggetGarage byg043ArealIndbyggetCarport byg044ArealIndbyggetUdhus
        byg054AntalEtager byg404Koordinat { wkt }""",
    "BBR_Etage": """id_lokalId status bygning eta006BygningensEtagebetegnelse
        eta020SamletArealAfEtage eta021ArealAfUdnyttetDelAfTagetage
        eta022Kaelderareal eta025Etagetype""",
    "BBR_Enhed": "id_lokalId status bygning enh020EnhedensAnvendelse enh026EnhedensSamledeAreal",
    # Ejerforhold som kode (kommune, forening, privat ...) – IKKE navne
    "BBR_Ejendomsrelation": "id_lokalId status bfeNummer ejendommensEjerforholdskode ejendomstype",
}


SIDEN: str | None = None
TALKOLONNER = {"opfoert", "samlet_areal", "boligareal", "bebygget_areal", "indb_garage", "indb_carport", "indb_udhus",
               "etager", "areal", "udnyttet_tagetage", "kaelderareal"}


def hent(tabel: str) -> pd.DataFrame:
    hvor = f'kommunekode: {{ eq: "{kommune.KODE}" }}' + (f', registreringFra: {{ gte: "{SIDEN}T00:00:00Z" }}' if SIDEN else "")
    query = """query($after: String) {
      %s(first: 1000, after: $after, %s, where: { %s }) {
        pageInfo { hasNextPage endCursor }
        nodes { %s } } }""" % (tabel, TID, hvor, FELTER[tabel])
    rows, after = [], None
    while True:
        data = daf.graphql("BBR/v2", query, {"after": after})[tabel]
        rows += data["nodes"]
        if not data["pageInfo"]["hasNextPage"]:
            break
        after = data["pageInfo"]["endCursor"]
    print(f"  {tabel}: {len(rows)} rækker" + (f" ændret siden {SIDEN}" if SIDEN else ""))
    kol = re.findall(r"[A-Za-z0-9_]+", FELTER[tabel].replace("{ wkt }", ""))   # også når ingen rækker er ændret
    df = pd.DataFrame(rows, columns=kol)
    return df.drop_duplicates("id_lokalId", keep="last")


def flet(sti: Path, ny: pd.DataFrame) -> pd.DataFrame:
    """Ved --siden: de gemte rækker + de ændrede (samme id_lokalId erstattes af den nye)."""
    if not SIDEN:
        return ny
    gl = gpd.read_file(sti) if sti.suffix == ".gpkg" else pd.read_csv(sti, dtype={"id_lokalId": str}, low_memory=False)
    ud = pd.concat([gl[~gl["id_lokalId"].astype(str).isin(set(ny["id_lokalId"].astype(str)))], ny], ignore_index=True)
    # Samme type som i den fulde hentning: tal forbliver tal, også når alle ændrede rækker mangler en værdi
    for k in TALKOLONNER & set(ud.columns):
        ud[k] = pd.to_numeric(ud[k], errors="coerce")
    return gpd.GeoDataFrame(ud, geometry="geometry", crs="EPSG:25832") if sti.suffix == ".gpkg" else ud


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--siden", help="kun ændringer siden datoen (ÅÅÅÅ-MM-DD), flettet ind i de gemte filer")
    a = ap.parse_args()
    filer = [kommune.DATA / f for f in ("bygninger.gpkg", "etager.csv", "enheder.csv", "ejerforhold.csv")]
    if a.siden and all(f.exists() for f in filer):
        SIDEN = a.siden
    # De fire tabeller er uafhængige – hent dem samtidig (hver tabel bladres stadig igennem i rækkefølge)
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=4) as ex:
        hentet = dict(zip(FELTER, ex.map(hent, FELTER)))
    b = hentet["BBR_Bygning"]
    b["wkt"] = b.pop("byg404Koordinat").map(lambda k: k["wkt"] if k else None)
    b = b[b["wkt"].notna()]
    gdf = gpd.GeoDataFrame(b, geometry=b.pop("wkt").map(lambda x: wkt.loads(x) if x else None), crs="EPSG:25832")
    gdf = gdf.rename(columns={
        "byg021BygningensAnvendelse": "anvendelse", "byg026Opfoerelsesaar": "opfoert",
        "byg038SamletBygningsareal": "samlet_areal", "byg039BygningensSamledeBoligAreal": "boligareal",
        "byg041BebyggetAreal": "bebygget_areal", "byg042ArealIndbyggetGarage": "indb_garage",
        "byg043ArealIndbyggetCarport": "indb_carport", "byg044ArealIndbyggetUdhus": "indb_udhus",
        "byg054AntalEtager": "etager"})
    gdf = flet(filer[0], gdf)
    gdf.to_file(kommune.DATA / "bygninger.gpkg", driver="GPKG")

    e = hentet["BBR_Etage"].rename(columns={
        "eta006BygningensEtagebetegnelse": "betegnelse", "eta020SamletArealAfEtage": "areal",
        "eta021ArealAfUdnyttetDelAfTagetage": "udnyttet_tagetage", "eta022Kaelderareal": "kaelderareal",
        "eta025Etagetype": "etagetype"})
    flet(filer[1], e).to_csv(kommune.DATA / "etager.csv", index=False, encoding="utf-8")

    n = hentet["BBR_Enhed"].rename(columns={
        "enh020EnhedensAnvendelse": "anvendelse", "enh026EnhedensSamledeAreal": "areal"})
    flet(filer[2], n).to_csv(kommune.DATA / "enheder.csv", index=False, encoding="utf-8")
    r = hentet["BBR_Ejendomsrelation"].rename(columns={
        "bfeNummer": "bfe", "ejendommensEjerforholdskode": "ejerforholdskode"})
    flet(filer[3], r).to_csv(kommune.DATA / "ejerforhold.csv", index=False, encoding="utf-8")
    # Hvornår BBR sidst blev hentet – næste ugentlige opdatering henter ændringer herfra (filernes dato bevares ikke
    # i datapakkerne, så datoen står i en fil)
    (kommune.DATA / "bbr_hentet.txt").write_text(datetime.now(timezone.utc).date().isoformat())
    print("Gemt data/bygninger.gpkg, data/etager.csv, data/enheder.csv, data/ejerforhold.csv")
