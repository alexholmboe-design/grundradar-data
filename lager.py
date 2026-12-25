"""Hvor data og arkiv ligger (fase L) – ét sted.

Læses fra .env (aldrig i git):
  DATA_DIR    – data, lokalplan-PDF'er, udtrukne regler og ordresvar (standard: data/ i projektet)
  REPORT_DIR  – arkivet med alle leverede rapporter (standard: ~/Byggetjek/arkiv)
  BACKUP_DIR  – hvor backup lægges (fx /Volumes/LaCie/Byggetjek-backup)

Ligger en sti på en ekstern disk (/Volumes/...), og disken er ikke tilsluttet, stopper scriptet med en tydelig
besked. Der oprettes ALDRIG en tom mappe i stedet – ellers ville data stille og roligt havne et forkert sted.
Skift placering: ret .env og flyt det eksisterende med  `uv run python arkiv.py flyt ...`.
"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

PLADS_GRAENSE_GB = 5      # advar, når arkiv eller data på Mac'en passerer dette


def _sti(navn: str, standard: Path) -> Path:
    v = (os.environ.get(navn) or "").strip()
    return Path(v).expanduser() if v else standard


DATA_BASE = _sti("DATA_DIR", ROOT / "data")
REPORT_DIR = _sti("REPORT_DIR", Path.home() / "Byggetjek" / "arkiv")
BACKUP_DIR = _sti("BACKUP_DIR", Path("/Volumes/LaCie/Byggetjek-backup")) if os.environ.get("BACKUP_DIR") else None


def paa_ekstern_disk(p: Path) -> bool:
    return str(p.resolve() if p.exists() else p).startswith("/Volumes/")


def kraev(p: Path, navn: str) -> Path:
    """Stop tydeligt, hvis stien ikke findes (fx disken er ikke tilsluttet). Opretter intet."""
    if p.exists():
        return p
    dele = Path(p).parts
    if len(dele) > 2 and dele[1] == "Volumes" and not Path("/Volumes", dele[2]).exists():
        raise SystemExit(f"STOP: Disken '{dele[2]}' er ikke tilsluttet ({navn} = {p}).\n"
                         f"Tilslut disken og prøv igen – eller ret {navn} i .env.")
    raise SystemExit(f"STOP: {navn} findes ikke: {p}\nOpret mappen selv (eller ret {navn} i .env) og prøv igen.")


def stoerrelse_gb(p: Path) -> float:
    if not p.exists():
        return 0.0
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) / 1024 ** 3
