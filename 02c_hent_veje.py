"""Trin 3d: Hent veje i Hørsholm fra OpenStreetMap (Overpass API, gratis).

Bruges kun til at tjekke "vejadgang inden for 25 m" for ubebyggede grunde.
Vi spørger kun inden for Hørsholms område (bbox fra jordstykkerne).
Data © OpenStreetMap-bidragydere (ODbL).
"""
import time
from pathlib import Path

import geopandas as gpd
import requests
from shapely.geometry import LineString

import daf
import kommune  # hvilken kommune (kommuner.json)

# Offentlige Overpass-servere (prøves på skift, hvis én er travl)
OVERPASS = ["https://overpass-api.de/api/interpreter",
            "https://overpass.private.coffee/api/interpreter",
            "https://overpass.kumi.systems/api/interpreter"]
# Veje man kan køre til en grund ad (ikke gang-/cykelstier)
VEJTYPER = ("motorway|trunk|primary|secondary|tertiary|unclassified|residential|"
            "living_street|service|road|track|motorway_link|trunk_link|primary_link|"
            "secondary_link|tertiary_link")

FELT_GRAD = 0.15   # store kommuner hentes i felter på højst ca. 0,15 × 0,15 grader (en stor forespørgsel giver Overpass op på)


def hent_felt(s_, w_, n_, e_) -> list[dict]:
    q = f'[out:json][timeout:240];way["highway"~"^({VEJTYPER})$"]({s_},{w_},{n_},{e_});out geom;'
    # Overpass kan være travl: så svarer den 200 med en fejlside eller 429/504. Prøv igen med længere pauser
    for forsoeg in range(5):   # derefter tager GeoDanmark over (Overpass er en gratis, ofte overbelastet tjeneste)
        try:
            r = requests.post(OVERPASS[forsoeg % len(OVERPASS)], data={"data": q}, timeout=300,
                              headers={"User-Agent": "grundradar"})
            if r.status_code == 200:
                data = r.json()
                if "elements" in data and not data.get("remark", "").lower().startswith("runtime error"):
                    return data["elements"]
        except (requests.RequestException, ValueError):
            pass
        print(f"  Overpass svarede ikke (forsøg {forsoeg + 1}) – prøver igen", flush=True)
        time.sleep(min(15 * (forsoeg + 1), 120))
    raise RuntimeError("Overpass svarede ikke")


GEODK = "https://wfs.datafordeler.dk/GEODKV/GEODKV_WFS/1.0.0/WFS"


def geodanmark_veje(bounds) -> gpd.GeoDataFrame:
    """Reserve, når Overpass er nede: GeoDanmarks vejmidter (Datafordeleren, samme nøgle som bygningerne).
    Kun kørbare veje – stier og cykelstier tæller ikke som vejadgang (samme princip som VEJTYPER)."""
    import re as _re
    x0, y0, x1, y1 = bounds
    bbox = f"{x0 - 100},{y0 - 100},{x1 + 100},{y1 + 100},urn:ogc:def:crs:EPSG::25832"
    rk, start, side = [], 0, 5000
    while True:
        r = daf.kald("GET", GEODK, params={"service": "WFS", "version": "2.0.0", "request": "GetFeature",
                                           "typeNames": "geodkv_v001:vejmidte_current", "bbox": bbox, "count": side,
                                           "startIndex": start, "sortBy": "objectid"})
        obj = _re.findall(r"<geodkv_v001:vejmidte_current\b.*?</geodkv_v001:vejmidte_current>", r.text, _re.S)
        for o in obj:
            felt = lambda f: (_re.search(rf"<geodkv_v001:{f}>([^<]*)<", o) or [None, ""])[1]
            if felt("vejmidtetype") != "Vej" or felt("trafikart") in ("Sti", "Cykelsti"):
                continue
            pl = _re.search(r"<gml:posList[^>]*>([^<]+)</gml:posList>", o)
            if not pl:
                continue
            d_ = _re.search(r'srsDimension="(\d)"', o)   # står på LineString eller posList
            dim, tal = int(d_.group(1)) if d_ else 3, [float(x) for x in pl.group(1).split()]
            pkt = list(zip(tal[0::dim], tal[1::dim]))
            if len(pkt) >= 2:
                rk.append({"highway": felt("vejkategori") or "vej", "geometry": LineString(pkt)})
        print(f"  GeoDanmark: {len(rk)} vejstykker", flush=True)
        if len(obj) < side:
            break
        start += side
    if not rk:
        raise SystemExit("Hverken Overpass eller GeoDanmark gav veje – prøv igen senere")
    return gpd.GeoDataFrame(rk, crs=25832)


if __name__ == "__main__":
    import fcntl
    import math
    g = gpd.read_file(kommune.DATA / "grunde.gpkg").to_crs(4326)
    w, s, e, n = g.total_bounds
    nx, ny = max(1, math.ceil((e - w) / FELT_GRAD)), max(1, math.ceil((n - s) / FELT_GRAD))
    # Kun én kommune ad gangen spørger Overpass (de gratis servere tillader få samtidige forespørgsler)
    (Path(__file__).parent / "logs").mkdir(exist_ok=True)   # findes ikke i GitHub Actions (logs/ er ikke i git)
    laas = open(Path(__file__).parent / "logs" / "overpass.lock", "w")
    fcntl.flock(laas, fcntl.LOCK_EX)
    elementer = {}
    try:
        for i in range(nx):
            for j in range(ny):
                felt = (s + j * (n - s) / ny, w + i * (e - w) / nx, s + (j + 1) * (n - s) / ny, w + (i + 1) * (e - w) / nx)
                for el in hent_felt(*felt):
                    elementer[el.get("id")] = el          # samme vej i to felter tælles én gang
    except RuntimeError:
        fcntl.flock(laas, fcntl.LOCK_UN)
        print("  Overpass er nede – bruger GeoDanmarks vejmidter i stedet", flush=True)
        veje = geodanmark_veje(g.to_crs(25832).total_bounds)
        veje.to_file(kommune.DATA / "veje.gpkg", driver="GPKG")
        print(f"Gemt {len(veje)} vejstykker -> data/veje.gpkg (GeoDanmark)")
        raise SystemExit(0)
    fcntl.flock(laas, fcntl.LOCK_UN)
    print(f"  {nx * ny} felt(er), {len(elementer)} veje", flush=True)
    data = {"elements": list(elementer.values())}
    linjer = [{"highway": el["tags"].get("highway"),
               "geometry": LineString([(p["lon"], p["lat"]) for p in el["geometry"]])}
              for el in data["elements"] if len(el.get("geometry", [])) >= 2]
    veje = gpd.GeoDataFrame(linjer, crs=4326).to_crs(25832)
    veje.to_file(kommune.DATA / "veje.gpkg", driver="GPKG")
    print(f"Gemt {len(veje)} vejstykker -> data/veje.gpkg")
    print(veje["highway"].value_counts().head(8).to_dict())
