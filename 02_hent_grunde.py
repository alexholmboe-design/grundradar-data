"""Trin 3a: Hent jordstykker (matrikler) i Hørsholm fra Datafordeleren (MAT WFS).

Tjenesten leverer kun GML (XML). Vi læser XML'en selv med Pythons indbyggede
xml-modul, fordi geopandas' GML-læser forsøger at hente skemaer fra nettet og hænger.
Vi filtrerer på kommunekode. Tjenesten giver højst MAKS jordstykker pr. kald, og dens sidevisning respekterer ikke
filteret – derfor deles kommunen op i felter (kommunekode OG BBOX), og et felt, der rammer loftet, deles igen i fire.
(Før 19/12-2026 blev der kun hentet ét kald, så store kommuner stoppede ved 20.000 jordstykker.)
"""
import time
import xml.etree.ElementTree as ET

import geopandas as gpd
import pandas as pd
from shapely.geometry import MultiPolygon, Polygon

import daf
import kommune  # hvilken kommune (kommuner.json)

URL = "https://wfs.datafordeler.dk/MATRIKLEN2/MatGaeldendeOgForeloebigWFS/1.0.0/WFS"
FILTER = (
    '<fes:Filter xmlns:fes="http://www.opengis.net/fes/2.0">'
    "<fes:PropertyIsEqualTo><fes:ValueReference>kommunekode</fes:ValueReference>"
    "<fes:Literal>" + kommune.KODE + "</fes:Literal></fes:PropertyIsEqualTo></fes:Filter>"
)
MAKS = 20000  # loft over antal jordstykker i ét kald (tjenestens grænse) – felter, der rammer det, deles op


def _filter(bbox: tuple[float, float, float, float] | None) -> str:
    kom = ("<fes:PropertyIsEqualTo><fes:ValueReference>kommunekode</fes:ValueReference>"
           "<fes:Literal>" + kommune.KODE + "</fes:Literal></fes:PropertyIsEqualTo>")
    if bbox is None:
        return f'<fes:Filter xmlns:fes="http://www.opengis.net/fes/2.0">{kom}</fes:Filter>'
    x0, y0, x1, y1 = bbox
    boks = ('<fes:BBOX><fes:ValueReference>geometri</fes:ValueReference>'
            '<gml:Envelope xmlns:gml="http://www.opengis.net/gml/3.2" srsName="urn:ogc:def:crs:EPSG::25832">'
            f"<gml:lowerCorner>{x0} {y0}</gml:lowerCorner><gml:upperCorner>{x1} {y1}</gml:upperCorner>"
            "</gml:Envelope></fes:BBOX>")
    return f'<fes:Filter xmlns:fes="http://www.opengis.net/fes/2.0"><fes:And>{kom}{boks}</fes:And></fes:Filter>'


def _kald(bbox) -> list[dict]:
    r = daf.kald("POST", URL, params={"service": "WFS", "version": "2.0.0", "request": "GetFeature",
                                      "typeNames": "mat:Jordstykke_Gaeldende", "count": MAKS},
                 data={"FILTER": _filter(bbox)})
    return laes_gml(r.content)


def _kommune_bbox() -> tuple[float, float, float, float]:
    """Kommunens udstrækning i EPSG:25832 (fra DAGI-kommunegrænserne, med 1 km luft)."""
    import lager
    dagi = gpd.read_file(lager.DATA_BASE / "dagi_kommuner_250.gpkg").to_crs(25832)
    dagi["kode"] = dagi["kommunekode"].astype(str).str.zfill(4)
    x0, y0, x1, y1 = dagi[dagi["kode"] == kommune.KODE].total_bounds
    return (x0 - 1000, y0 - 1000, x1 + 1000, y1 + 1000)


def hent_alle() -> list[dict]:
    """Alle kommunens jordstykker: først ét kald; rammer det loftet, hentes felt for felt (rekursivt opdelt)."""
    dele = _kald(None)
    for forsoeg in range(1, 4):  # Datafordeleren svarer af og til tomt for en hel kommune – prøv igen
        if dele:
            break
        print(f"  tomt svar – prøver igen om {60 * forsoeg} sek", flush=True)
        time.sleep(60 * forsoeg)
        dele = _kald(None)
    if not dele:
        print("  Datafordeleren svarede tomt 4 gange – den gamle pakke beholdes", flush=True)
        raise SystemExit(75)
    if len(dele) < MAKS:
        return dele
    print(f"  {len(dele)} = loftet – henter felt for felt", flush=True)
    ud: dict[str, dict] = {}
    koe = [_kommune_bbox()]
    while koe:
        b = koe.pop()
        d = _kald(b)
        for pause in (20, 40, 80, 120):  # et felt svarer af og til 0, selv om der er tusindvis (set 23.-24/12-2026)
            if d:
                break
            print(f"  felt: tomt svar – prøver igen om {pause} sek", flush=True)
            time.sleep(pause)
            d = _kald(b)
        if len(d) >= MAKS:
            x0, y0, x1, y1 = b
            mx, my = (x0 + x1) / 2, (y0 + y1) / 2
            koe += [(x0, y0, mx, my), (mx, y0, x1, my), (x0, my, mx, y1), (mx, my, x1, y1)]
            continue
        for r in d:
            ud[r["jordstykke_id"]] = r
        print(f"  felt: {len(d)} · i alt {len(ud)}", flush=True)
    return list(ud.values())
NS = {"wfs": "http://www.opengis.net/wfs/2.0", "gml": "http://www.opengis.net/gml/3.2",
      "mat": "http://data.gov.dk/schemas/matrikel/1"}
FELTER = {"id.lokalId": "jordstykke_id", "matrikelnummer": "matrikelnummer",
          "ejerlavskode": "ejerlavskode", "samletFastEjendomLokalId": "bfe",
          "registreretAreal": "grundareal", "vejareal": "vejareal",
          # Til kategorien "Ikke boligjord":
          "faelleslod": "faelleslod", "fredskov.omfang": "fredskov", "fredskov.areal": "fredskov_areal",
          "strandbeskyttelse.omfang": "strandbeskyttelse", "strandbeskyttelse.areal": "strandbeskyttelse_areal",
          "klitfredning.omfang": "klitfredning", "klitfredning.areal": "klitfredning_areal"}


def _ring(el) -> list:
    tal = [float(x) for x in el.find(".//gml:posList", NS).text.split()]
    return list(zip(tal[0::2], tal[1::2]))


def _polygon(el) -> Polygon:
    ydre = _ring(el.find("gml:exterior", NS))
    huller = [_ring(i) for i in el.findall("gml:interior", NS)]
    return Polygon(ydre, huller)


def laes_gml(xml: bytes) -> list[dict]:
    """Oversæt en side GML til en liste af rækker (vi parser selv: hurtigt og uden netkald)."""
    rows = []
    for obj in ET.fromstring(xml).iterfind("wfs:member/mat:Jordstykke_Gaeldende", NS):
        row = {ny: (obj.findtext(f"mat:{gl}", namespaces=NS)) for gl, ny in FELTER.items()}
        polys = [_polygon(p) for p in obj.find("mat:geometri", NS).iter(f"{{{NS['gml']}}}Polygon")]
        row["geometry"] = polys[0] if len(polys) == 1 else MultiPolygon(polys)
        rows.append(row)
    return rows


# ---------------------------------------------------------------------------
# Oplysninger pr. samlet fast ejendom: opdelt i ejerlejligheder, udskilt vej, fælleslod.
# Vi slår kun Hørsholms egne BFE-numre op, 100 ad gangen.
# ---------------------------------------------------------------------------
def hent_ejerlejligheder(bfe_numre: list) -> None:
    opdelt, rows = [], []
    for s in range(0, len(bfe_numre), 100):
        led = "".join(f"<fes:PropertyIsEqualTo><fes:ValueReference>BFEnummer</fes:ValueReference>"
                      f"<fes:Literal>{b}</fes:Literal></fes:PropertyIsEqualTo>" for b in bfe_numre[s:s + 100])
        f = f'<fes:Filter xmlns:fes="http://www.opengis.net/fes/2.0"><fes:Or>{led}</fes:Or></fes:Filter>'
        r = daf.kald("POST", URL, params={"service": "WFS", "version": "2.0.0", "request": "GetFeature",
                                          "typeNames": "mat:SamletFastEjendom_Gaeldende", "count": 1000},
                     data={"FILTER": f})
        for obj in ET.fromstring(r.content).iterfind("wfs:member/mat:SamletFastEjendom_Gaeldende", NS):
            bfe = obj.findtext("mat:BFEnummer", namespaces=NS)
            if obj.findtext("mat:hovedejendomOpdeltIEjerlejligheder", namespaces=NS) == "true":
                opdelt.append(bfe)
            rows.append({"bfe": bfe,
                         "udskilt_vej": obj.findtext("mat:udskiltVej", namespaces=NS) == "true",
                         "er_faelleslod": obj.findtext("mat:erFaelleslod", namespaces=NS) == "true",
                         "opdelt_ejerlejligheder": obj.findtext("mat:hovedejendomOpdeltIEjerlejligheder",
                                                                namespaces=NS) == "true"})
        print(f"  {min(s + 100, len(bfe_numre))}/{len(bfe_numre)} ejendomme tjekket", flush=True)
    pd.DataFrame({"bfe": sorted(set(opdelt))}).to_csv(kommune.DATA / "ejerlejligheder.csv", index=False)
    print(f"Gemt {len(set(opdelt))} ejendomme opdelt i ejerlejligheder -> data/ejerlejligheder.csv")
    pd.DataFrame(rows).drop_duplicates("bfe").to_csv(kommune.DATA / "sfe.csv", index=False)
    print("Gemt udskilt vej / fælleslod pr. ejendom -> data/sfe.csv")


if __name__ == "__main__":
    dele = hent_alle()
    print(f"  {len(dele)} jordstykker hentet")

    gdf = gpd.GeoDataFrame(pd.DataFrame(dele), crs="EPSG:25832").drop_duplicates("jordstykke_id")
    for kol in ["grundareal", "vejareal"]:
        gdf[kol] = pd.to_numeric(gdf[kol])
    gdf["bfe"] = pd.to_numeric(gdf["bfe"]).astype("Int64")
    gdf.to_file(kommune.DATA / "grunde.gpkg", driver="GPKG")
    print(f"\nGemt {len(gdf)} jordstykker -> data/grunde.gpkg")
    print(gdf.drop(columns="geometry").head())
    hent_ejerlejligheder(sorted(gdf["bfe"].dropna().astype(str).unique()))
