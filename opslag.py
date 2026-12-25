"""Opslag for én grund i åbne, landsdækkende registre (bruges af rapporten).

Temaer: jordforurening (V1/V2) og områdeklassificering, fredede områder, beskyttet natur (§ 3),
bygge- og beskyttelseslinjer (skov, sø, å, kirke + strandbeskyttelse fra Matriklen), beskyttede
sten- og jorddiger og fredede fortidsminder.

Hvert tema giver {tema, fund: True/False/None, tekst, kilde, link}. None = registret svarede ikke;
så peger teksten på, hvor kunden selv kan se det (aldrig "kunne ikke").
Alle tjenester er åbne og gratis. Kør selv:  ~/.local/bin/uv run python opslag.py "Drosselvej 11"
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import requests
from shapely.geometry import shape

DAI_WFS = "https://arealeditering-dist-geo.miljoeportal.dk/geoserver/wfs"      # Danmarks Miljøportal (åben)
JORD_REST = "https://kort.vd.dk/server/rest/services/Grunddata/Jordforurening/MapServer"  # V1/V2 fra Miljøportalen
FF_WFS = "https://kulturarv.slks.dk/api/ows/ff/wfs"                            # Fund og fortidsminder (åben)
DAI_KORT = "https://arealinformation.miljoeportal.dk"
FF_KORT = "https://www.kulturarv.dk/fundogfortidsminder/"
FORTIDSMINDE_RADIUS_M = 150     # fredede fortidsminder så tæt på grunden nævnes (med afstand)
TIMEOUT = 40

_S = requests.Session()
_S.headers["User-Agent"] = "grundradar-opslag"


def _wfs(url: str, lag: str, g, buffer: float = 0) -> list[dict]:
    """GetFeature i bbox om grunden (+ buffer) – kun objekter inden for buffer. GeoJSON, hvis tjenesten kan; ellers GML 3.2
    (Slots- og Kulturstyrelsens WFS leverer kun GML siden dec. 2026 og svarer 400 på outputFormat=application/json)."""
    x0, y0, x1, y1 = g.buffer(buffer).bounds
    params = {"service": "WFS", "version": "2.0.0", "request": "GetFeature", "typeNames": lag,
              "bbox": f"{x0},{y0},{x1},{y1},EPSG:25832", "srsName": "EPSG:25832", "count": 200}
    r = _S.get(url, timeout=TIMEOUT, params={**params, "outputFormat": "application/json"})
    if r.status_code == 400:
        r = _S.get(url, timeout=TIMEOUT, params=params)
        r.raise_for_status()
        objekter = _gml_objekter(r.content)
    else:
        r.raise_for_status()
        objekter = []
        for f in r.json().get("features", []):
            try:
                objekter.append((f.get("properties") or {}, shape(f["geometry"])))
            except Exception:
                continue
    return [{"p": egn, "geo": geo} for egn, geo in objekter if geo is not None and geo.distance(g) <= buffer]


def _gml_objekter(xml: bytes) -> list[tuple[dict, object]]:
    """(egenskaber, shapely-geometri) for hvert wfs:member i et GML 3.2-svar. Punkter, linjer og flader (også multi)."""
    import xml.etree.ElementTree as ET
    from shapely.geometry import LineString, Point, Polygon
    from shapely.ops import unary_union
    GML = "{http://www.opengis.net/gml/3.2}"
    tal = lambda t: [float(x) for x in (t or "").split()]  # noqa: E731
    par = lambda v: list(zip(v[0::2], v[1::2]))  # noqa: E731

    def geometri(el):
        dele = []
        for poly in el.iter(GML + "Polygon"):
            ringe = [par(tal(pl.text)) for pl in poly.iter(GML + "posList")]
            if ringe and len(ringe[0]) >= 3:
                dele.append(Polygon(ringe[0], [r for r in ringe[1:] if len(r) >= 3]))
        for ls in el.iter(GML + "LineString"):
            pl = next(ls.iter(GML + "posList"), None)
            pk = par(tal(pl.text)) if pl is not None else []
            if len(pk) >= 2:
                dele.append(LineString(pk))
        for pt in el.iter(GML + "Point"):
            pos = next(pt.iter(GML + "pos"), None)
            if pos is not None and len(tal(pos.text)) >= 2:
                dele.append(Point(tal(pos.text)[:2]))
        if not dele:
            return None
        return dele[0] if len(dele) == 1 else unary_union(dele)

    ud = []
    for medlem in ET.fromstring(xml).iter("{http://www.opengis.net/wfs/2.0}member"):
        for obj in medlem:
            egn, geo = {}, None
            for felt in obj:
                navn = felt.tag.split("}")[-1]
                if len(felt):   # et felt med børn er geometrien (fx ff:geometri)
                    geo = geo or geometri(felt)
                elif navn != "boundedBy":
                    egn[navn] = felt.text
            ud.append((egn, geo))
    return ud


def _andel(hits, g) -> float:
    if not hits:
        return 0.0
    from shapely.ops import unary_union
    return unary_union([h["geo"] for h in hits]).intersection(g).area / max(g.area, 1)


def _pct(a: float) -> str:
    return "hele grunden" if a > 0.97 else f"ca. {max(1, round(a * 100))} % af grunden"


# --- Temaerne -------------------------------------------------------------------------------------------
def jordforurening(g) -> dict:
    import json as _json
    gg = g.buffer(-0.5).simplify(0.5)
    polys = list(gg.geoms) if gg.geom_type == "MultiPolygon" else [gg]
    ringe = [list(map(list, p.exterior.coords)) for p in polys if not p.is_empty]
    fund = []
    for lag, navn in ((5, "V1"), (6, "V2")):
        r = _S.post(f"{JORD_REST}/{lag}/query", timeout=TIMEOUT, data={   # serveren tjekker mod grundens polygon
            "geometry": _json.dumps({"rings": ringe, "spatialReference": {"wkid": 25832}}),
            "geometryType": "esriGeometryPolygon", "inSR": 25832, "spatialRel": "esriSpatialRelIntersects",
            "outFields": "lokalitetsnr", "returnGeometry": "false", "f": "json"})
        r.raise_for_status()
        svar = r.json()
        if "error" in svar:
            raise RuntimeError(str(svar["error"])[:100])
        fund += [(navn, (f.get("attributes") or {}).get("lokalitetsnr")) for f in svar.get("features", [])]
    if fund:
        trin = sorted({n for n, _ in fund})
        tekst = ("Grunden er kortlagt som " + " og ".join(trin) + " (" + ", ".join(
            "mulig forurening" if t == "V1" else "konstateret forurening" for t in trin) + "). "
            "Byggeri og jordflytning kræver normalt kommunens tilladelse eller anmeldelse – spørg kommunen, før du graver.")
    else:
        tekst = "Grunden er ikke kortlagt som forurenet (V1/V2)."
    return {"tema": "Jordforurening", "fund": bool(fund), "tekst": tekst,
            "kilde": "Danmarks Miljøportal (jordforurening V1/V2)", "link": DAI_KORT}


def omraadeklassificering(g) -> dict:
    h = _wfs(DAI_WFS, "dai:omr_klassificering", g)
    h = [x for x in h if x["geo"].intersection(g).area > 1]
    tekst = ("Grunden ligger i et område, der er klassificeret som lettere forurenet. Skal du grave jord væk – fx til en "
             "kælder eller et fundament – skal jordflytningen som udgangspunkt anmeldes til kommunen." if h else
             "Grunden ligger ikke i et område, der er klassificeret som lettere forurenet.")
    return {"tema": "Områdeklassificering", "fund": bool(h), "rutine": True, "tekst": tekst,
            "kilde": "Danmarks Miljøportal (områdeklassificering)", "link": DAI_KORT}


def fredning(g) -> dict:
    h = [x for x in _wfs(DAI_WFS, "dai:fredede_omr", g) if x["geo"].intersection(g).area > 1]
    f = [x for x in _wfs(DAI_WFS, "dai:fredede_omr_forslag", g) if x["geo"].intersection(g).area > 1]
    if h:
        p = h[0]["p"]
        tekst = (f"{_pct(_andel(h, g)).capitalize()} er omfattet af fredningen \"{p.get('Fred_navn') or 'ukendt navn'}\""
                 f"{' fra ' + str(p.get('Aar_fredn')) if p.get('Aar_fredn') else ''}. Fredningen kan begrænse byggeri – læs "
                 "fredningskendelsen.")
        link = p.get("Link") if str(p.get("Link") or "").startswith("http") else DAI_KORT
    elif f:
        tekst, link = "Der er et forslag til fredning, der omfatter grunden. Spørg kommunen, hvad det betyder.", DAI_KORT
    else:
        tekst, link = "Grunden er ikke omfattet af en fredning.", DAI_KORT
    return {"tema": "Fredning", "fund": bool(h or f), "tekst": tekst, "kilde": "Danmarks Miljøportal (fredede områder)",
            "link": link}


def natur(g) -> dict:
    h = [x for x in _wfs(DAI_WFS, "dai:bes_naturtyper", g) if x["geo"].intersection(g).area > 5]
    if h:
        typer = sorted({str(x["p"].get("Natyp_navn") or "beskyttet natur").lower() for x in h})
        tekst = (f"Der er beskyttet natur på grunden ({', '.join(typer)}, naturbeskyttelseslovens § 3). Tilstanden må "
                 "ikke ændres uden kommunens dispensation – det gælder også byggeri og terrænændringer.")
    else:
        tekst = "Der er ikke registreret beskyttet natur (§ 3) på grunden."
    return {"tema": "Beskyttet natur (§ 3)", "fund": bool(h), "tekst": tekst,
            "kilde": "Danmarks Miljøportal (beskyttede naturtyper)", "link": DAI_KORT}


LINJER = [("dai:skovbyggelinjer", "skovbyggelinjen"), ("dai:soe_bes_linjer", "søbeskyttelseslinjen"),
          ("dai:aa_bes_linjer", "åbeskyttelseslinjen"), ("dai:kirkebyggelinjer", "kirkebyggelinjen")]


def byggelinjer(g, strand_andel: float = 0.0) -> dict:
    fund = []
    for lag, navn in LINJER:
        h = [x for x in _wfs(DAI_WFS, lag, g) if x["geo"].intersection(g).area > 1]
        if h:
            fund.append(f"{navn} ({_pct(_andel(h, g))})")
    if strand_andel and strand_andel > 0:
        fund.append(f"strandbeskyttelseslinjen ({_pct(strand_andel)})")
    tekst = ("Grunden ligger inden for " + ", ".join(fund) + ". Inden for linjen kræver nyt byggeri og tilbygninger "
             "normalt dispensation – spørg kommunen tidligt." if fund else
             "Grunden ligger ikke inden for en skov-, sø-, å-, kirke- eller strandbeskyttelseslinje.")
    return {"tema": "Bygge- og beskyttelseslinjer", "fund": bool(fund), "tekst": tekst,
            "kilde": "Danmarks Miljøportal og Matriklen", "link": DAI_KORT}


def diger(g) -> dict:
    h = _wfs(DAI_WFS, "dai:bes_sten_jorddiger_2022", g, buffer=1)
    tekst = ("Der går et beskyttet sten- eller jorddige over eller langs grunden. Diget må ikke fjernes eller ændres uden "
             "dispensation." if h else "Der er ikke registreret beskyttede sten- eller jorddiger på grunden.")
    return {"tema": "Sten- og jorddiger", "fund": bool(h), "tekst": tekst,
            "kilde": "Danmarks Miljøportal (beskyttede diger)", "link": DAI_KORT}


def fortidsminder(g) -> dict:
    h = []
    for lag in ("ff:lokalitet_flade_beskyttet", "ff:lokalitet_beskyttet", "ff:lokalitet_linje_beskyttet"):
        h += _wfs(FF_WFS, lag, g, buffer=FORTIDSMINDE_RADIUS_M)
    if h:
        naer = min(h, key=lambda x: x["geo"].distance(g))
        d = naer["geo"].distance(g)
        p = naer["p"]
        hvad = str(p.get("anlaeg_type") or "fredet fortidsminde").lower()
        hvor = "på grunden" if d < 1 else f"ca. {round(d)} m fra grunden"
        tekst = (f"Der er et fredet fortidsminde ({hvad}) {hvor}."
                 + (" Omkring fortidsmindet er der en beskyttelseslinje, hvor byggeri kræver dispensation – spørg kommunen."
                    if str(p.get("beskyttelseslinje")).upper() == "JA" else ""))
        link = p.get("url") if str(p.get("url") or "").startswith("http") else FF_KORT
    else:
        tekst, link = f"Der er ingen fredede fortidsminder inden for {FORTIDSMINDE_RADIUS_M} m af grunden.", FF_KORT
    return {"tema": "Fortidsminder", "fund": bool(h), "tekst": tekst,
            "kilde": "Slots- og Kulturstyrelsen (Fund og Fortidsminder)", "link": link}


SE_SELV = {"Fortidsminder": FF_KORT}


def alle(e) -> list[dict]:
    """Slå alle temaer op for ejendommens geometri – parallelt. Fejler et register, peges der på kortet."""
    g = e.get("geometry") if hasattr(e, "get") else e
    if g is None or getattr(g, "is_empty", True):
        return []
    strand = float(e.get("andel_strandbeskyttelse") or 0) if hasattr(e, "get") else 0.0
    opgaver = [("Jordforurening", lambda: jordforurening(g)), ("Områdeklassificering", lambda: omraadeklassificering(g)),
               ("Fredning", lambda: fredning(g)), ("Beskyttet natur (§ 3)", lambda: natur(g)),
               ("Bygge- og beskyttelseslinjer", lambda: byggelinjer(g, strand)), ("Sten- og jorddiger", lambda: diger(g)),
               ("Fortidsminder", lambda: fortidsminder(g))]
    with ThreadPoolExecutor(max_workers=7) as ex:
        futs = [(navn, ex.submit(f)) for navn, f in opgaver]
    ud = []
    for navn, fu in futs:
        try:
            ud.append(fu.result())
        except Exception as fejl:  # noqa: BLE001 – rapporten laves alligevel
            print(f"  (Opslag '{navn}' svarede ikke: {str(fejl)[:100]})")
            link = SE_SELV.get(navn, DAI_KORT)
            ud.append({"tema": navn, "fund": None, "tekst": f"Se selv på kortet: {link}", "kilde": "", "link": link})
    return ud


# --- Risikotjekket: zone, planforslag, oversvømmelse og støj (Plandata – åben, gratis, hele landet) -----------------
# Dækning (tjekket dec. 2026): zonekortet og planforslag dækker hele landet. Kommuneplanernes retningslinjer for
# oversvømmelse (30 kommuner) og støjbelastede arealer (73 kommuner) findes kun, hvor kommunen har lagt dem ind –
# har kommunen intet lag, svarer vi "?" (ikke "✓"). Holdt ude, fordi de ikke virker uden betalt/særskilt adgang:
# Danmarks Højdemodel (Datafordeler-nøglen giver 403), Miljøstyrelsens støjkort (ingen brugbar WMS/WFS),
# skybrudskort og grundvand nær terræn (Plandatas lag har 0 kommuner; Klimadatastyrelsens kræver token).
PLANDATA_WFS = "https://geoserver.plandata.dk/geoserver/wfs"
PLANDATA_KORT = "https://kort.plandata.dk"
PLANFORSLAG_RADIUS_M = 200   # "grunden og området"
_DAEKNING: dict[str, bool] = {}


def _plandata(lag: str, g, buffer: float = 0) -> list[dict]:
    return _wfs(PLANDATA_WFS, lag, g, buffer)


def _kommune_har(lag: str, komnr: int) -> bool:
    """Har kommunen lagt temaet ind i Plandata? (slås op én gang pr. kørsel)"""
    k = f"{lag}|{komnr}"
    if k not in _DAEKNING:
        r = _S.get(PLANDATA_WFS, timeout=TIMEOUT, params={"service": "WFS", "version": "2.0.0", "request": "GetFeature",
                   "typeNames": lag, "propertyName": "komnr", "outputFormat": "application/json", "count": 1,
                   "CQL_FILTER": f"komnr={int(komnr)}"})
        r.raise_for_status()
        _DAEKNING[k] = bool(r.json().get("features"))
    return _DAEKNING[k]


def zone(g) -> dict:
    h = [x for x in _plandata("pdk:theme_pdk_zonekort_v", g) if x["geo"].intersection(g).area > 1]
    if not h:
        raise RuntimeError("zonekortet gav intet svar for grunden")
    stoerst = max(h, key=lambda x: x["geo"].intersection(g).area)
    z = str(stoerst["p"].get("zonestatus") or "").strip()
    tekst = {"Byzone": "Byzone – almindelige regler for byggeri i by.",
             "Landzone": "Landzone – næsten alt nyt byggeri og ændret brug kræver landzonetilladelse fra kommunen.",
             "Sommerhusområde": "Sommerhusområde – helårsbeboelse er som udgangspunkt ikke tilladt."}.get(z, f"{z}.")
    return {"tema": "Zone", "fund": z != "Byzone", "zone": z, "tekst": tekst,
            "kilde": "Plandata.dk (zonekort)", "link": PLANDATA_KORT}


def _plannavn_rent(p: dict) -> str:
    """Planens navn uden tekniske koder (fx "RL24.66.0.T1"); et enkelt plannummer (fx "172") beholdes."""
    import re as _re
    nr, navn = str(p.get("plannr") or "").strip(), str(p.get("plannavn") or "").strip()
    navn = _re.sub(r"\b\d{1,2}\.[A-ZÆØÅ]{1,2}\d{1,3}(?:\.\d+)*\b|\b[A-ZÆØÅ]{1,3}\d+(?:\.[\dA-Z]+){1,}\b", "", navn)
    navn = _re.sub(r"\s{2,}", " ", navn).strip(" –-.")
    return (f"{nr} {navn}" if _re.fullmatch(r"\d{1,4}[A-Za-z]?", nr) else navn) or "uden navn"


def planforslag(g) -> dict:
    navne = []
    for lag, hvad in (("pdk:theme_pdk_lokalplan_forslag", "Forslag til lokalplan"),
                      ("pdk:theme_pdk_kommuneplantillaeg_forslag_v", "Forslag til kommuneplantillæg"),
                      ("pdk:theme_pdk_kommuneplanramme_forslag_v", "Forslag til ny kommuneplanramme")):
        for x in _plandata(lag, g, buffer=PLANFORSLAG_RADIUS_M):
            p = x["p"]
            navn = _plannavn_rent(p)
            hvor = "for grunden" if x["geo"].intersection(g).area > 1 else f"i området (inden for {PLANFORSLAG_RADIUS_M} m)"
            navne.append(f"{hvad} {navn} {hvor}".replace("  ", " "))
    navne = list(dict.fromkeys(navne))
    tekst = ("; ".join(navne[:3]) + ". Et forslag kan ændre, hvad der må bygges – læs det på Plandata.dk, og spørg "
             "kommunen, hvornår det vedtages." if navne else
             f"Ingen forslag til lokalplan eller kommuneplantillæg for grunden eller inden for {PLANFORSLAG_RADIUS_M} m.")
    return {"tema": "Planforslag", "fund": bool(navne), "tekst": tekst, "kilde": "Plandata.dk (forslag)",
            "link": PLANDATA_KORT}


def _retningslinje(g, lag: str, tema: str, ja: str, nej: str, komnr: int | None) -> dict:
    if komnr is not None and not _kommune_har(lag, komnr):
        return {"tema": tema, "fund": None, "tekst": "Kommunen har ikke lagt temaet ind i Plandata – spørg kommunen.",
                "kilde": "Plandata.dk (kommuneplanens retningslinjer)", "link": PLANDATA_KORT}
    h = [x for x in _plandata(lag, g) if x["geo"].intersection(g).area > 1]
    return {"tema": tema, "fund": bool(h), "tekst": ja if h else nej,
            "kilde": "Plandata.dk (kommuneplanens retningslinjer)", "link": PLANDATA_KORT}


def risiko(e) -> list[dict]:
    """Ekstra datalag til Risikotjekket (zone, planforslag, oversvømmelse, støj). Samme form som alle()."""
    g = e.get("geometry") if hasattr(e, "get") else e
    if g is None or getattr(g, "is_empty", True):
        return []
    try:
        import kommune as _k
        komnr = int(_k.KODE)
    except Exception:  # noqa: BLE001
        komnr = None
    opgaver = [("Zone", lambda: zone(g)), ("Planforslag", lambda: planforslag(g)),
               ("Oversvømmelse", lambda: _retningslinje(
                   g, "pdk:theme_pdk_oversvoemerosion_vedtaget", "Oversvømmelse",
                   "Grunden ligger i et område, som kommuneplanen udpeger som truet af oversvømmelse eller erosion. Spørg "
                   "kommunen, om der stilles krav til fx gulvkote eller sikring, før du bygger.",
                   "Grunden ligger ikke i et område, som kommuneplanen udpeger som truet af oversvømmelse eller erosion.", komnr)),
               ("Støj", lambda: _retningslinje(
                   g, "pdk:theme_pdk_stoejbelastetareal_vedtaget", "Støj",
                   "Grunden ligger i et område, som kommuneplanen udpeger som støjbelastet (fx vej eller jernbane). Ny "
                   "bebyggelse kan kræve støjdæmpning.",
                   "Grunden ligger ikke i et område, som kommuneplanen udpeger som støjbelastet.", komnr))]
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = [(navn, ex.submit(f)) for navn, f in opgaver]
    ud = []
    for navn, fu in futs:
        try:
            ud.append(fu.result())
        except Exception as fejl:  # noqa: BLE001
            print(f"  (Opslag '{navn}' svarede ikke: {str(fejl)[:100]})")
            ud.append({"tema": navn, "fund": None, "tekst": f"Se selv på kortet: {PLANDATA_KORT}", "kilde": "",
                       "link": PLANDATA_KORT})
    return ud


if __name__ == "__main__":
    import importlib
    import sys
    sys.argv, soeg = ["x"], " ".join(sys.argv[1:]) or "Drosselvej 11"
    R = importlib.import_module("09_rapport")
    e = R.find_ejendom(soeg)
    for x in alle(e) + risiko(e):
        print(f"{'!' if x['fund'] else '✓' if x['fund'] is False else '?'} {x['tema']}: {x['tekst']}")
