# grundradar-data

Daglig hentning af **åbne danske ejendomsdata** for alle 98 kommuner – brugt af [grundradar.dk](https://grundradar.dk).

Hver nat henter en GitHub Action ændringerne og lægger én pakke pr. kommune i releasen
[`raadata`](../../releases/tag/raadata) (`r-<kommunekode>.tgz` + `manifest.json` med kontrolsummer).

| Data | Kilde | Licens |
|---|---|---|
| Jordstykker, ejendomme | Matriklen (Datafordeleren) | Åbne data, Klimadatastyrelsen |
| Bygninger, etager, enheder | BBR (Datafordeleren) | Åbne data |
| Adresser | DAR (Datafordeleren) | Åbne data |
| Bygningsomrids, vejmidter | GeoDanmark (Datafordeleren) | Åbne data |
| Ejendomsvurderinger | Vurderingsstyrelsen (Datafordeleren) | Åbne data |
| Lokalplaner, kommuneplanrammer | Plandata.dk | Åbne data |
| Støjkort (vej og tog) | Miljøstyrelsen (miljoegis) | Åbne data |
| Veje | OpenStreetMap | © OpenStreetMap-bidragydere, ODbL |
| Kommunegrænser | DAGI (Datafordeleren) | Åbne data |

Bagefter beregnes byggeretten for hver kommune (bebyggelsesprocent, ledig byggeret,
udstykning …) ud fra pakkerne og bygningsreglementet og lægger resultatet i releasen
[`beregnet`](../../releases/tag/beregnet) (`b-<kommunekode>.tgz`). Det er de data, grundradar.dk viser.

Selve beregningen er ikke åben kildekode: den ligger krypteret i `kerne.enc` og pakkes kun ud under kørslen.

Pakkerne indeholder ingen navne på ejere.

## Sikkerhed
Falder antallet af jordstykker, adresser eller bygninger i en kommune mere end 5 % fra den ene dag til den næste,
eller fejler et trin, beholdes den sidste gode pakke.

## Kør selv
```
KOMMUNE=0751 uv run python 02_hent_grunde.py      # kræver DATAFORDELER_API_KEY
uv run python raa.py koer --kommune 0751 --maade fuld
```

© Grundradar. Koden er offentlig til gennemsyn; alle rettigheder forbeholdes.
