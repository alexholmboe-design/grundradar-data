"""Hent Miljøstyrelsens støjkort (vej og tog, Lden i 4 m højde) for kommunen -> data/.../stoej.gpkg.

Kilde: Miljøstyrelsens støjkortlægning (åbne data, WFS på wfs2-miljoegis.mim.dk, workspace "stoej").
Kortet dækker kun større veje, jernbaner og de største byer – en grund uden for kortet kan stadig have støj.
Støjkortet laves om hvert 5. år, så det hentes kun ved fulde hentninger.

Ærlighed: svarer kilden ikke, beholdes den gamle fil (eller der skrives ingen) – så viser siden ingenting om støj
i stedet for at påstå, at der ikke er støj.

  KOMMUNE=0751 ~/.local/bin/uv run python 03c_hent_stoej.py
"""
from __future__ import annotations

import sys
import time

import geopandas as gpd
import pandas as pd
import requests
from shapely.geometry import box, shape

import kommune

WFS = "https://wfs2-miljoegis.mim.dk/stoej/ows"
LAG = {   # lag -> kilde. a/b: vej (statsveje og byområder), c/d: tog (Banedanmark, lokalbaner, Øresund, metro/by)
    "stoej:a2_mroad_lden_v2": "vej",
    "stoej:b2_dk_aggroad_lden": "vej",
    "stoej:c2_bdk_mrail_lden_4m": "tog",
    "stoej:c2_mva_agg_rail_lden_4m": "tog",
    "stoej:c2_sob_mrail_lden_4m": "tog",
    "stoej:c2_ores_mrail_lden_4m": "tog",
    "stoej:d2_mtr_agg_rail_lden_4m": "tog",
}
DB = {1: 75, 2: 70, 3: 65, 4: 60, 5: 55}   # noise_in -> nedre grænse i dB (1 = over 75 dB ... 5 = 55–59 dB)
FLISE_M = 10_000
MAKS = 5000            # flader pr. kald – flere end det, og feltet deles
S = requests.Session()
S.headers["User-Agent"] = "grundradar-stoej"


def hent_flise(lag: str, b) -> list:
    """Alle flader i b. Kilden kan ikke blade om uden sortering, så et felt med for mange flader deles i fire."""
    params = {"service": "WFS", "version": "2.0.0", "request": "GetFeature", "typeNames": lag,
              "bbox": f"{b[0]},{b[1]},{b[2]},{b[3]},EPSG:25832", "srsName": "EPSG:25832",
              "count": MAKS, "outputFormat": "application/json"}
    for forsoeg in range(4):
        try:
            r = S.get(WFS, params=params, timeout=300)
            r.raise_for_status()
            f = r.json().get("features", [])
            break
        except (requests.RequestException, ValueError) as fejl:
            if forsoeg == 3:
                raise
            print(f"    prøver igen ({str(fejl)[:80]})", flush=True)
            time.sleep(10 * (forsoeg + 1))
    if len(f) >= MAKS and b[2] - b[0] > 500:
        mx, my = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        return [x for d in ((b[0], b[1], mx, my), (mx, b[1], b[2], my), (b[0], my, mx, b[3]), (mx, my, b[2], b[3]))
                for x in hent_flise(lag, d)]
    ud = []
    for x in f:
        db = DB.get((x.get("properties") or {}).get("noise_in"))
        if db and x.get("geometry"):
            try:
                ud.append({"db": db, "geometry": shape(x["geometry"])})
            except Exception:  # noqa: BLE001 – enkelte ødelagte flader springes over
                pass
    return ud


def main() -> int:
    grunde = kommune.DATA / "grunde.gpkg"
    if not grunde.exists():
        print("Ingen grunde.gpkg – kør 02_hent_grunde.py først")
        return 1
    g = gpd.read_file(grunde, columns=[])
    x0, y0, x1, y1 = g.total_bounds
    fliser = [(x, y, min(x + FLISE_M, x1 + 100), min(y + FLISE_M, y1 + 100))
              for x in range(int(x0) - 100, int(x1) + 100, FLISE_M) for y in range(int(y0) - 100, int(y1) + 100, FLISE_M)]
    fliser = [b for b in fliser if g.sindex.query(box(*b)).size]
    t0 = time.time()
    dele = []
    try:
        for lag, kilde in LAG.items():
            n = 0
            for b in fliser:
                f = hent_flise(lag, b)
                n += len(f)
                dele += [{**x, "kilde": kilde} for x in f]
            print(f"  ✓ {lag.split(':')[1]}: {n} flader", flush=True)
    except Exception as fejl:  # noqa: BLE001
        print(f"✗ Støjkortet svarede ikke – den gamle fil beholdes ({str(fejl)[:120]})")
        return 0
    ud = kommune.DATA / "stoej.gpkg"
    if not dele:
        d = gpd.GeoDataFrame({"kilde": pd.Series(dtype=str), "db": pd.Series(dtype=int)}, geometry=[], crs=25832)
    else:
        d = gpd.GeoDataFrame(dele, geometry="geometry", crs=25832)
        # kilden leverer hele flader (fx langs en motorvej gennem flere kommuner) – skær til kommunen først
        d["geometry"] = d.geometry.clip_by_rect(x0 - 100, y0 - 100, x1 + 100, y1 + 100)
        d = d[~d.geometry.is_empty]
        d["geometry"] = d.geometry.make_valid().simplify(1.0)
        # objekter i flere fliser og tilstødende flader samles pr. kilde og støjniveau
        d = d.dissolve(by=["kilde", "db"]).reset_index().explode(index_parts=False).reset_index(drop=True)
        d = d[d.geometry.geom_type.isin(["Polygon", "MultiPolygon"])]
    ud.unlink(missing_ok=True)   # en overskrevet GeoPackage skrumper ikke
    d[["kilde", "db", "geometry"]].to_file(ud, driver="GPKG")
    print(f"Gemt {len(d)} støjflader -> {ud.name} ({time.time() - t0:.0f} s, {len(fliser)} fliser)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
