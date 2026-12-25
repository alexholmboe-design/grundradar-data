"""Trin 4: Hent offentlige ejendomsvurderinger (VUR) for ejendommene i Hørsholm.

Kæde: BFE-nummer (fra matriklen) -> VUR_BFEKrydsreference -> VUR_Ejendomsvurdering.
Hver ejendom har mange historiske vurderinger; vi beholder den nyeste med beløb.
Ejernavne findes ikke i disse data, og vi henter dem ikke.
"""
import geopandas as gpd
import pandas as pd

import daf
import kommune  # hvilken kommune (kommuner.json)

BATCH = 100  # Datafordeleren tillader højst 100 numre pr. forespørgsel

Q_KRYDS = """query($b:[Long!], $after:String){
  VUR_BFEKrydsreference(first:1000, after:$after, where:{BFEnummer:{in:$b}}){
    pageInfo { hasNextPage endCursor }
    nodes { BFEnummer fkEjendomsvurderingID } } }"""

Q_VUR = """query($i:[Long!], $after:String){
  VUR_Ejendomsvurdering(first:1000, after:$after, where:{id:{in:$i}}){
    pageInfo { hasNextPage endCursor }
    nodes { id aar ejendomvaerdiBeloeb grundvaerdiBeloeb benyttelseKode } } }"""


SAMTIDIGE = 4   # bidder, der hentes på samme tid (svartiden er lang, ikke båndbredden); daf.kald prøver igen ved 429


def _hent_bid(query: str, navn: str, var: str, bid: list) -> list:
    rows, after = [], None
    while True:
        d = daf.graphql("VUR/v2", query, {var: bid, "after": after})[navn]
        rows += d["nodes"]
        if not d["pageInfo"]["hasNextPage"]:
            return rows
        after = d["pageInfo"]["endCursor"]


def hent_alle(query: str, navn: str, var: str, vaerdier: list) -> list:
    from concurrent.futures import ThreadPoolExecutor
    bidder = [vaerdier[s:s + BATCH] for s in range(0, len(vaerdier), BATCH)]
    rows = []
    with ThreadPoolExecutor(max_workers=SAMTIDIGE) as ex:
        for i, r in enumerate(ex.map(lambda b: _hent_bid(query, navn, var, b), bidder), 1):   # map: samme rækkefølge
            rows += r
            if i % 10 == 0 or i == len(bidder):
                print(f"  {navn}: {min(i * BATCH, len(vaerdier))}/{len(vaerdier)} opslag, {len(rows)} rækker", flush=True)
    return rows


if __name__ == "__main__":
    grunde = gpd.read_file(kommune.DATA / "grunde.gpkg", ignore_geometry=True)
    bfe = sorted(grunde["bfe"].dropna().astype("int64").unique().tolist())
    print(f"{len(bfe)} ejendomme (BFE) at slå op")

    kryds = pd.DataFrame(hent_alle(Q_KRYDS, "VUR_BFEKrydsreference", "b", bfe))
    ids = kryds["fkEjendomsvurderingID"].drop_duplicates().tolist()
    vur = pd.DataFrame(hent_alle(Q_VUR, "VUR_Ejendomsvurdering", "i", ids))

    df = kryds.merge(vur, left_on="fkEjendomsvurderingID", right_on="id")
    df = df[(df["ejendomvaerdiBeloeb"].fillna(0) > 0) | (df["grundvaerdiBeloeb"].fillna(0) > 0)]
    nyeste = (df.sort_values(["aar", "id"]).groupby("BFEnummer").tail(1)
                .rename(columns={"BFEnummer": "bfe", "aar": "vurderingsaar",
                                 "ejendomvaerdiBeloeb": "ejendomsvaerdi",
                                 "grundvaerdiBeloeb": "grundvaerdi"})
                [["bfe", "vurderingsaar", "ejendomsvaerdi", "grundvaerdi", "benyttelseKode"]])
    nyeste.to_csv(kommune.DATA / "vurderinger.csv", index=False)
    print(f"\nGemt {len(nyeste)} vurderinger -> data/vurderinger.csv")
    print("Vurderingsår:", nyeste["vurderingsaar"].value_counts().sort_index().to_dict())
