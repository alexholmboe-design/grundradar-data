"""Hvilken kommune scripts arbejder på – ét sted (kommuner.json).

Standard er Hørsholm (0223). En anden kommune vælges med miljøvariablen KOMMUNE, fx
  KOMMUNE=0219 uv run python 02_hent_grunde.py
Hørsholms data ligger i data/ (som hidtil); andre kommuner i data/kommuner/<kode>/.
Data for en kommune, der IKKE er gratis, må aldrig skrives under web/ (se web_sti()).
Miljøvariablen DATA_DIR flytter data (fx til en ekstern disk): DATA_DIR=/Volumes/LaCie/byggetjek-data
"""
import json
import os
from pathlib import Path

ROOT = Path(__file__).parent
KONFIG = json.loads((ROOT / "kommuner.json").read_text(encoding="utf-8"))
KOMMUNER = KONFIG["kommuner"]
STANDARD = "0223"

KODE = os.environ.get("KOMMUNE", STANDARD).strip().zfill(4)
if KODE not in KOMMUNER:
    raise SystemExit(f"Ukendt kommune {KODE} – tilføj den i kommuner.json.")
KOMNR = int(KODE)
NAVN = KOMMUNER[KODE]["navn"]
GRATIS = bool(KOMMUNER[KODE]["gratis"])
# DATA_DIR fra .env (fx /Volumes/LaCie/Byggetjek/data) – ellers data/ i projektet. Stopper, hvis disken mangler.
import lager  # noqa: E402
_BASE = lager.kraev(lager.DATA_BASE, "DATA_DIR")
DATA = _BASE if KODE == STANDARD else _BASE / "kommuner" / KODE
DATA.mkdir(parents=True, exist_ok=True)   # kun undermapper i en datamappe, der findes
WEB = ROOT / "web"


def er_gratis(kode: str) -> bool:
    return bool(KOMMUNER.get(kode, {}).get("gratis"))


def web_sti(sti: Path, kode: str = KODE) -> Path:
    """Spærre: kun gratis kommuner må have filer under web/ (alt der ligger der er offentligt)."""
    if not er_gratis(kode) and WEB.resolve() in Path(sti).resolve().parents:
        raise SystemExit(f"STOP: {NAVN} ({kode}) er ikke gratis – data må ikke lægges i web/ ({sti}).")
    return sti
