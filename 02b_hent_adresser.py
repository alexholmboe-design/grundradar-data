"""Trin 3c: Hent adresser (DAR) for Hørsholms jordstykker fra Datafordeleren.

Vi slår husnumre op ud fra jordstykke-id (fra data/grunde.gpkg), 100 ad gangen,
så vi kun henter Hørsholm. Kun gældende husnumre (status 3) gemmes.
Output: data/adresser.csv  (jordstykke_id, husnummer, adresse)
"""
from datetime import datetime, timezone

import geopandas as gpd
import pandas as pd

import daf
import kommune  # hvilken kommune (kommuner.json)

NU = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
QUERY = """query($j:[String!], $after:String){
  DAR_Husnummer(first:1000, after:$after, virkningstid:"%s", registreringstid:"%s",
                where:{jordstykke:{in:$j}}){
    pageInfo { hasNextPage endCursor }
    nodes { id_lokalId jordstykke status husnummertekst adgangsadressebetegnelse } } }""" % (NU, NU)
GAELDENDE = "3"

if __name__ == "__main__":
    ids = sorted(gpd.read_file(kommune.DATA / "grunde.gpkg", ignore_geometry=True)["jordstykke_id"]
                 .astype(str).unique())
    rows = []
    for s in range(0, len(ids), 100):
        after = None
        while True:
            d = daf.graphql("DAR/v2", QUERY, {"j": ids[s:s + 100], "after": after})["DAR_Husnummer"]
            rows += d["nodes"]
            if not d["pageInfo"]["hasNextPage"]:
                break
            after = d["pageInfo"]["endCursor"]
        if s % 1000 == 0:
            print(f"  {min(s + 100, len(ids))}/{len(ids)} jordstykker slået op", flush=True)
    df = pd.DataFrame(rows).drop_duplicates("id_lokalId", keep="last")
    df = df[df["status"] == GAELDENDE].rename(columns={
        "jordstykke": "jordstykke_id", "husnummertekst": "husnummer", "adgangsadressebetegnelse": "adresse"})
    df[["jordstykke_id", "husnummer", "adresse"]].to_csv(
        kommune.DATA / "adresser.csv", index=False, encoding="utf-8")
    print(f"Gemt {len(df)} adresser på {df['jordstykke_id'].nunique()} jordstykker -> data/adresser.csv")
