"""Trin 2: Hent kommuneplanrammer og lokalplaner for Hørsholm fra Plandata.dk (WFS).

Plandata.dk er gratis og kræver ingen nøgle. Vi beder om GeoJSON og filtrerer
på kommunenummer 223 (Hørsholm), så vi ikke henter hele landet.
"""
import os
import re
from pathlib import Path

import geopandas as gpd
import requests
import kommune  # hvilken kommune (kommuner.json)

WFS = "https://geoserver.plandata.dk/geoserver/wfs"
# Plandata svarer ikke GitHubs maskiner. I det offentlige data-repo går kaldene derfor gennem vores egen Worker
# (/api/plandata-wfs – kun Plandatas WFS, kun med nøglen PLANDATA_PROXY_NOEGLE). Uden nøglen: direkte til Plandata.
PROXY = os.environ.get("PLANDATA_PROXY_URL", "").strip()
PROXY_NOEGLE = os.environ.get("PLANDATA_PROXY_NOEGLE", "").strip()
KOMNR = kommune.KOMNR
DATA = kommune.DATA
DATA.mkdir(exist_ok=True)

LAG = {
    "kommuneplanrammer": "pdk:theme_pdk_kommuneplanramme_vedtaget_v",
    "lokalplaner": "pdk:theme_pdk_lokalplan_vedtaget",
    "lokalplan_delomraader": "pdk:theme_pdk_lokalplandelomraade_vedtaget",
}


_DOBBELT = re.compile("[ÂÃ][\u0080-¿]")


def ret_tekst(s):
    """Ret dobbeltkodet UTF-8 fra Plandata, fx 'omrÃ¥de' -> 'område'.

    Nogle lokalplannavne er gemt forkert hos kilden. Små æ/ø/å kan genskabes
    præcist. For store Æ/Ø/Å er en byte gået tabt og står som '?': i Hørsholm
    gælder det kun 'Ørbæk...', så 'Ã?' oversættes til 'Ø'.
    """
    if not isinstance(s, str) or "Ã" not in s:
        return s
    s = s.replace("Ã?", "Ø")
    s = re.sub("[ÂÃ]$", "", s)  # navnet er afkortet hos kilden midt i et bogstav
    return _DOBBELT.sub(lambda m: m.group(0).encode("latin-1").decode("utf-8", "replace"), s)


def hent_lag(typename: str) -> gpd.GeoDataFrame:
    params = {
        "service": "WFS",
        "version": "2.0.0",
        "request": "GetFeature",
        "typeNames": typename,
        "outputFormat": "application/json",
        "srsName": "EPSG:25832",  # danske meter-koordinater (UTM32)
        "CQL_FILTER": f"komnr={KOMNR}",
    }
    # Plandata kan være nede i perioder (timeout/forbindelsesfejl) – prøv igen med længere pauser (op til ~20 min)
    import time
    for forsoeg in range(8):
        try:
            if PROXY and PROXY_NOEGLE:
                r = requests.get(PROXY, params=params, timeout=180, headers={"X-Proxy-Noegle": PROXY_NOEGLE})
            else:
                r = requests.get(WFS, params=params, timeout=180)
            if r.status_code < 500:
                if r.status_code >= 400:
                    break
                r.encoding = "utf-8"  # læs altid som UTF-8
                data = r.json()   # et afkortet svar (forbindelsen faldt midt i) giver ValueError – så prøves igen
                break
        except (requests.RequestException, ValueError) as fejl:
            if forsoeg == 7:
                raise
            print(f"  Plandata svarede ikke ({type(fejl).__name__}) – prøver igen (forsøg {forsoeg + 1})", flush=True)
        time.sleep(min(30 * (forsoeg + 1), 240))
    r.raise_for_status()
    gdf = gpd.GeoDataFrame.from_features(data["features"], crs="EPSG:25832")
    for kol in gdf.columns:
        if gdf[kol].dtype == object or str(gdf[kol].dtype).startswith("str"):
            gdf[kol] = gdf[kol].map(ret_tekst)
    return gdf


if __name__ == "__main__":
    for navn, typename in LAG.items():
        gdf = hent_lag(typename)
        gdf.to_file(DATA / f"{navn}.gpkg", driver="GPKG")
        print(f"\n=== {navn}: {len(gdf)} områder -> data/{navn}.gpkg")
        print("Felter:", ", ".join(c for c in gdf.columns if c != "geometry"))
