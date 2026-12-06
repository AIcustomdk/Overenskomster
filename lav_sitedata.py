"""Laver site/data.json til hjemmesiden ud fra indeks.json og aendringer.csv i lageret.

Brug: python lav_sitedata.py --azure https://stoverenskomster.blob.core.windows.net [--ud site/data.json]
Siden linker til kildernes egne PDF'er, så lageret kan forblive privat.
"""
import argparse
import csv
import io
import json
import os
import re
from collections import Counter
from email.utils import parsedate_to_datetime
from pathlib import Path

from hent_overenskomster import ARKIV, AzureLager, LokaltLager, dokumenttype, læs_indeks, nu
from lav_tekst import tekststi

KILDENAVNE = {"kl": "KL", "medst": "Medarbejder- og Kompetencestyrelsen", "privat": "Arbejdsmarkedets parter",
              "manuel": "Arbejdsmarkedets parter"}
MAKS_ÆNDRINGER = 300


def kildedato(v: dict) -> str:
    """Hvornår kilden sidst ændrede filen (Last-Modified), som ÅÅÅÅ-MM-DD, ellers tom."""
    try:
        return parsedate_to_datetime(v.get("last_modified") or "").date().isoformat()
    except (TypeError, ValueError, IndexError):
        return ""


# Når mange filer fra samme kilde har samme Last-Modified, er det typisk datoen for en flytning af
# kildens website, ikke en ændring af overenskomsten. Så viser siden "uændret siden" i stedet for "opdateret".
MASSEDATO_GRÆNSE = 25
MEDST_UDSTEDT = re.compile(r"/cirkulaerer/(\d{4})/([a-zæøå]+)/", re.I)


def dokumenter(indeks: dict) -> list[dict]:
    ud = []
    for nøgle, p in sorted(indeks.items()):
        if not p.get("versioner") and not p.get("kun_link"):
            continue
        v = p["versioner"][-1] if p.get("versioner") else {}
        ud.append({
            "id": nøgle,
            "omraade": p.get("område", ""),
            "type": p.get("type") or ("Cirkulære" if p.get("kilde") == "medst" else dokumenttype(p.get("titel", ""))),
            "kilde": KILDENAVNE.get(p.get("kilde", ""), p.get("kilde", "")),
            "gruppe": p.get("gruppe", ""),
            "nummer": p.get("nummer", ""),
            "runde": p.get("runde", ""),
            "titel": p.get("titel", ""),
            "pdf": v.get("url") or p.get("url", ""),
            "side": p.get("side", ""),
            "versioner": len(p["versioner"]),
            "aendret": (v.get("hentet") or "")[:10],   # hvornår vi fik denne version
            "kildedato": kildedato(v),                 # hvornår kilden sidst ændrede filen
            "erstatter": (p.get("ekstra") or {}).get("erstatter", []),
            "forsvundet": (p.get("forsvundet") or "")[:10],
            "udstedt": " ".join(reversed(m.groups())).lower() if (m := MEDST_UDSTEDT.search(p.get("side", ""))) else "",
        })
    antal = Counter((d["kilde"], d["kildedato"]) for d in ud if d["kildedato"])
    for d in ud:
        d["kildedato_usikker"] = antal[(d["kilde"], d["kildedato"])] > MASSEDATO_GRÆNSE
    return ud


def marker_gældende(ud: list[dict], tindeks: dict) -> None:
    """Et dokument er gældende, hvis det ikke er fjernet hos kilden og intet nyere cirkulære
    siger, at det erstatter det. 'tekst' er antal sider, AI'en kan svare ud fra (0 = ingen tekst)."""
    pr_nummer = {(d["kilde"], d["nummer"]): d for d in ud if d["nummer"]}
    for d in ud:
        for nr in d["erstatter"]:
            gammel = pr_nummer.get((d["kilde"], nr))
            if gammel and gammel is not d:
                gammel.setdefault("afloest_af", []).append(d["nummer"])
    for d in ud:
        d["gaeldende"] = not d["forsvundet"] and not d.get("afloest_af")
        t = tindeks.get(d["id"]) or {}
        d["tekst"] = 0 if t.get("scannet") else t.get("sider", 0)


NUMMER = re.compile(r"(?<![\d.])\d{1,2}(?:\.\d{2}){1,2}(?![\d])")
MAKS_NYERE = 3


def rundeår(runde: str) -> int | None:
    """OK24 -> 2024, OK99 -> 1999. Andet (tomt, 'Forlænget') -> None."""
    m = re.fullmatch(r"OK(\d\d)", runde or "")
    if not m:
        return None
    år = int(m.group(1))
    return 2000 + år if år < 50 else 1900 + år


def marker_nyere(ud: list[dict], læs_tekst) -> None:
    """Find nyere forlig, der kan ændre et dokument fra en ældre overenskomstrunde.
    Fx et OK24-dokument med nr. 41.21 og OK26-forliget 'Forlig - Rengøring ... (41.21, 75.01)'.
    Forlig, der nævner nummeret i titlen, kommer først; derefter forlig, der nævner det i teksten.
    Resultatet er feltet 'nyere' (højst MAKS_NYERE id'er). AI'en får dem med som ekstra kilder."""
    forlig = [d for d in ud if "forlig" in d["titel"].lower() and rundeår(d["runde"]) and d["tekst"] and d["gaeldende"]]
    tekster: dict[str, str] = {}
    for d in ud:
        år = rundeår(d["runde"])
        if not (d["nummer"] and år and d["gaeldende"]) or d in forlig:
            continue
        kand = [f for f in forlig if f["kilde"] == d["kilde"] and rundeår(f["runde"]) > år]
        titel = [f for f in kand if d["nummer"] in NUMMER.findall(f["titel"])]
        rest = []
        for f in kand:
            if f in titel:
                continue
            if f["id"] not in tekster:
                tekster[f["id"]] = læs_tekst(f["id"]) or ""
            if d["nummer"] in NUMMER.findall(tekster[f["id"]]):
                rest.append(f)
        rest.sort(key=lambda f: f["tekst"])
        valgt = (titel + rest)[:MAKS_NYERE]
        if valgt:
            d["nyere"] = [f["id"] for f in valgt]


def ændringer(rå: bytes | None) -> list[dict]:
    if not rå:
        return []
    rækker = list(csv.reader(io.StringIO(rå.decode("utf-8-sig")), delimiter=";"))[1:]
    rækker = [r for r in rækker if len(r) >= 6]
    rækker.sort(key=lambda r: r[0], reverse=True)
    return [{"tid": r[0][:16].replace("T", " "), "haendelse": r[1], "id": r[2], "omraade": r[3], "titel": r[4], "pdf": r[5]}
            for r in rækker[:MAKS_ÆNDRINGER]]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--azure", default=os.environ.get("OVERENSKOMST_AZURE_URL"))
    ap.add_argument("--container", default="arkiv")
    ap.add_argument("--ud", default="site/data.json")
    a = ap.parse_args()
    lager = AzureLager(a.azure, a.container) if a.azure else LokaltLager(ARKIV)
    docs = dokumenter(læs_indeks(lager))
    rå = lager.læs("tekst/indeks.json")
    marker_gældende(docs, json.loads(rå) if rå else {})

    def læs_tekst(nøgle: str) -> str:
        t = lager.læs(tekststi(nøgle))
        return "\n".join(json.loads(t)["sider"]) if t else ""

    marker_nyere(docs, læs_tekst)
    print(f"{sum(1 for d in docs if d.get('nyere'))} dokumenter har nyere forlig")
    data = {"opdateret": nu(), "dokumenter": docs, "aendringer": ændringer(lager.læs("aendringer.csv"))}
    ud = Path(a.ud)
    ud.parent.mkdir(parents=True, exist_ok=True)
    ud.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{ud}: {len(data['dokumenter'])} dokumenter, {len(data['aendringer'])} ændringer")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
