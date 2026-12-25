"""Hent energimærker for kommunen fra Energistyrelsens EMOData -> data/.../energi.json.

Kilde: EMOData (emoweb.dk), metoden SearchEnergyLabelsMunicipality – ét kald pr. kommune (Basic Auth med
EMO_BRUGER / EMO_KODE fra .env eller GitHub-secrets). Energistyrelsen ønsker store udtræk mellem kl. 21 og 05,
og det offentlige data-repo kører om natten.

Kun det, siden bruger, gemmes: {BFE: [klasse, gyldig fra, gyldig til]} – det nyeste mærke pr. ejendom.
Svaret indeholder ingen navne, og der gemmes heller ingen.

Ærlighed: mangler adgangen, eller svarer kilden ikke, beholdes den gamle fil (eller der skrives ingen) – så viser
siden intet energimærke i stedet for et forkert.

  KOMMUNE=0751 ~/.local/bin/uv run python 03d_hent_energi.py
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import requests

import kommune

URL = "https://emoweb.dk/emodata/emodata.svc/SearchEnergyLabelsMunicipality/{komnr}"
UD = kommune.DATA / "energi.json"


def dato(s: str | None) -> str | None:
    """'23-01-2009' -> '2009-01-23'."""
    if not s or len(s) < 10:
        return None
    d, m, a = s[:10].split("-")
    return f"{a}-{m}-{d}"


def main() -> int:
    try:
        from dotenv import load_dotenv
        load_dotenv(Path(__file__).parent / ".env")
    except ImportError:
        pass
    bruger, kode = os.environ.get("EMO_BRUGER", "").strip(), os.environ.get("EMO_KODE", "").strip()
    if not bruger or not kode:
        print("Ingen EMOData-adgang (EMO_BRUGER/EMO_KODE) – energimærker springes over.")
        return 0
    d = None
    for forsoeg in range(3):
        try:
            r = requests.get(URL.format(komnr=kommune.KOMNR), auth=(bruger, kode), timeout=300,
                             headers={"User-Agent": "grundradar-energi", "Accept": "application/json"})
            d = r.json() if r.ok else None
        except (requests.RequestException, ValueError) as e:
            print(f"  forsøg {forsoeg + 1}: {e}")
        if d and (d.get("ResponseStatus") or {}).get("StatusCode") == 3:
            break
        d = None
        time.sleep(20)
    if not d:
        print("✗ EMOData svarede ikke – den gamle fil beholdes.")
        return 0
    nyeste: dict[str, list] = {}
    for x in d.get("EnergyLabels") or []:
        bfe, klasse = str(x.get("BFENumber") or "").strip(), str(x.get("EnergyLabelClassification") or "").strip()
        if not bfe.isdigit() or not klasse:
            continue
        post = [klasse, dato(x.get("ValidFrom")), dato(x.get("ValidTo"))]
        if bfe not in nyeste or (post[1] or "") > (nyeste[bfe][1] or ""):
            nyeste[bfe] = post
    UD.write_text(json.dumps(nyeste, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Energimærker: {len(nyeste)} ejendomme ({len(d.get('EnergyLabels') or [])} mærker) -> {UD.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
