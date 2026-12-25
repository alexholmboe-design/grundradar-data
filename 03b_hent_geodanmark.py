"""Trin 3c: Hent GeoDanmark-bygningspolygoner (det fysiske aftryk set fra luften) fra Datafordeleren.

Bruges til at sammenligne det, der står på grunden, med det, der er registreret i BBR
(09_rapport.py: "BBR-afvigelser / mulige uregistrerede bygninger").

Vigtigt om data:
  - GeoDanmark tegner bygninger fra luftfoto, typisk ved TAGKANT (maalestedBygning = "Tag").
    BBR's bebyggede areal måles ved YDERVÆG. GeoDanmark er derfor normalt lidt større – det er
    ikke en afvigelse i sig selv. 09_rapport.py tager højde for det med en tolerance.
  - BBRUUID kobler (når feltet er udfyldt) en GeoDanmark-bygning til BBR-bygningens id.
  - Små bygninger kan mangle (underMinimumBygning), og data opdateres fra luftfoto med års mellemrum.
Vi henter alle bygninger i kommunens bounding box (5000 ad gangen) og gemmer dem i 2D.
"""
import xml.etree.ElementTree as ET

import geopandas as gpd
import pandas as pd
from shapely.geometry import Polygon

import daf
import kommune

URL = "https://wfs.datafordeler.dk/GEODKV/GEODKV_WFS/1.0.0/WFS"
LAG = "geodkv_v001:bygning_current"
SIDE = 5000
NS = {"wfs": "http://www.opengis.net/wfs/2.0", "gml": "http://www.opengis.net/gml/3.2",
      "g": "http://datafordeler.dk/schemas/geodkv/v001/gml3"}
FELTER = ["id_lokalId", "status", "bygningstype", "maalestedBygning", "underMinimumBygning",
          "BBRaktion", "synligBygning", "BBRUUID", "virkningFra"]


def laes(xml: bytes) -> list[dict]:
    rows = []
    for obj in ET.fromstring(xml).iterfind(f"wfs:member/g:bygning_current", NS):
        pg = obj.find("g:geometri//gml:Polygon", NS)
        if pg is None:
            continue
        dim = int(pg.get("srsDimension") or 3)
        def ring(el):
            tal = [float(x) for x in el.find(".//gml:posList", NS).text.split()]
            return list(zip(tal[0::dim], tal[1::dim]))
        geo = Polygon(ring(pg.find("gml:exterior", NS)), [ring(i) for i in pg.findall("gml:interior", NS)])
        row = {f: obj.findtext(f"g:{f}", namespaces=NS) for f in FELTER}
        row["geometry"] = geo if geo.is_valid else geo.buffer(0)
        rows.append(row)
    return rows


if __name__ == "__main__":
    x0, y0, x1, y1 = gpd.read_file(kommune.DATA / "grunde.gpkg").total_bounds
    bbox = f"{x0 - 50},{y0 - 50},{x1 + 50},{y1 + 50},urn:ogc:def:crs:EPSG::25832"
    alle, start = [], 0
    while True:
        r = daf.kald("GET", URL, params={"service": "WFS", "version": "2.0.0", "request": "GetFeature",
                                         "typeNames": LAG, "bbox": bbox, "count": SIDE, "startIndex": start,
                                         "sortBy": "objectid"})
        side = laes(r.content)
        alle += side
        print(f"  {len(alle)} bygninger hentet", flush=True)
        if len(side) < SIDE:
            break
        start += SIDE
    gdf = gpd.GeoDataFrame(pd.DataFrame(alle), crs="EPSG:25832").drop_duplicates("id_lokalId")
    gdf["underMinimumBygning"] = gdf["underMinimumBygning"] == "true"
    gdf["BBRUUID"] = gdf["BBRUUID"].str.lower()
    gdf["areal"] = gdf.area.round(1)
    gdf.to_file(kommune.DATA / "bygninger_geodk.gpkg", driver="GPKG")
    print(f"Gemt {len(gdf)} GeoDanmark-bygninger -> {kommune.DATA / 'bygninger_geodk.gpkg'}")
    for k in ["bygningstype", "maalestedBygning", "BBRaktion", "status"]:
        print(gdf[k].value_counts(dropna=False).head(8).to_string(), "\n")
