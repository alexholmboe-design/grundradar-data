"""Pakker beregningen ud, så den kun findes under kørslen.

Selve beregningen af byggeretten er ikke offentlig. Den ligger krypteret i kerne.enc (AES-256) og pakkes ud her med
nøglen KERNE_NOEGLE (GitHub secret). Uden nøglen kan beregningen ikke køres. Hentningen af offentlige data er åben.

  python3 kerne.py
"""
import io
import os
import subprocess
import sys
import tarfile
from pathlib import Path

ROD = Path(__file__).resolve().parent


def main() -> int:
    if not os.environ.get("KERNE_NOEGLE"):
        print("KERNE_NOEGLE mangler – beregningen kan ikke pakkes ud.")
        return 1
    p = subprocess.run(["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-iter", "200000", "-md", "sha256",
                        "-in", str(ROD / "kerne.enc"), "-pass", "env:KERNE_NOEGLE"], capture_output=True)
    if p.returncode:
        print("Beregningen kunne ikke pakkes ud (forkert nøgle eller ødelagt fil).")
        return 1
    with tarfile.open(fileobj=io.BytesIO(p.stdout), mode="r:gz") as t:
        t.extractall(ROD, filter="data")
        antal = len(t.getnames())
    # Fejl i loggen må ikke vise linjer fra koden: stille/sitecustomize.py slår kildelinjer fra i alle Python-processer
    if os.environ.get("GITHUB_ENV"):
        with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as f:
            f.write(f"PYTHONPATH={ROD / 'stille'}\n")
    print(f"✓ {antal} filer pakket ud")
    return 0


if __name__ == "__main__":
    sys.exit(main())
