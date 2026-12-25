"""Fælles hjælpefunktioner til Datafordeleren.

Nøglen læses fra .env (DATAFORDELER_API_KEY) og står aldrig i koden.
Datafordeleren svarer af og til 401/503 på helt gyldige kald, så alle kald
prøves igen et par gange med pause, før vi giver op.
"""
import os
import re
import time
from pathlib import Path

import requests
from dotenv import load_dotenv

ROOT = Path(__file__).parent
load_dotenv(ROOT / ".env")


def api_key() -> str:
    key = os.environ.get("DATAFORDELER_API_KEY", "").strip()
    if not key or key == "INDSÆT_HER":
        raise SystemExit("Mangler DATAFORDELER_API_KEY i .env")
    return key


def _skjul(tekst: str) -> str:
    """Fjern nøglen fra fejlbeskeder, så den aldrig bliver vist."""
    return tekst.replace(api_key(), "<NØGLE>")


def kald(metode: str, url: str, forsoeg: int = 12, pause: int = 15, **kw) -> requests.Response:
    params = dict(kw.pop("params", {}) or {})
    params["apiKey"] = api_key()
    sidste = ""
    for i in range(forsoeg):
        try:
            r = requests.request(metode, url, params=params, timeout=300, **kw)
            if r.status_code == 200:
                return r
            m = re.search(r"<ows:ExceptionText>(.*?)</ows:ExceptionText>", r.text, re.S)
            sidste = f"HTTP {r.status_code}: {_skjul(m.group(1) if m else r.text[:300])}"
            if r.status_code not in (401, 408, 429) and r.status_code < 500:   # 408 = timeout hos Datafordeleren
                break  # en "rigtig" fejl i forespørgslen; det hjælper ikke at prøve igen
        except requests.RequestException as e:
            sidste = _skjul(str(e))[:200]
        time.sleep(pause)
    raise RuntimeError(f"Datafordeleren gav ingen brugbar respons. Sidste fejl: {sidste}")


def graphql(tjeneste: str, query: str, variables: dict | None = None) -> dict:
    """Kald en GraphQL-tjeneste, fx tjeneste='BBR/v2'."""
    r = kald("POST", f"https://graphql.datafordeler.dk/{tjeneste}",
             json={"query": query, "variables": variables or {}})
    svar = r.json()
    if svar.get("errors"):
        raise RuntimeError(_skjul(str(svar["errors"])[:500]))
    return svar["data"]
