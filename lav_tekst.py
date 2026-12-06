"""Laver tekst side for side af nyeste PDF for hvert dokument i arkivet.

Brug: python lav_tekst.py --azure https://stoverenskomster.blob.core.windows.net [--maks 50] [--alle]

Resultatet gemmes som tekst/<nøgle>.json i lageret:
  {"noegle", "sha256", "titel", "sider": ["tekst side 1", ...], "tegn", "scannet", "lavet"}
Kun dokumenter, hvis nyeste PDF har skiftet siden sidst, behandles igen (sammenlignes på sha256
via tekst/indeks.json). Spørge-API'et læser filerne herfra.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor

import pymupdf

from hent_overenskomster import ARKIV, AzureLager, LokaltLager, læs_indeks, nu, slug

log = logging.getLogger("tekst")
MIN_TEGN_PR_SIDE = 40   # færre tegn i snit = sandsynligvis scannet uden tekstlag


def tekststi(nøgle: str) -> str:
    return f"tekst/{slug(nøgle.replace(':', '-'))}.json"


def ryd(t: str) -> str:
    t = t.replace("­", "")                      # bløde bindestreger
    t = re.sub(r"(\w)-\n(\w)", r"\1\2", t)            # orddeling ved linjeskift
    t = re.sub(r"[ \t]+\n", "\n", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def udtræk(pdf: bytes) -> list[str]:
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        return [ryd(side.get_text("text", sort=True)) for side in doc]


def behandl(lager, nøgle: str, post: dict) -> tuple[str, dict | None, str]:
    v = post["versioner"][-1]
    pdf = lager.læs(v["fil"])
    if not pdf:
        return nøgle, None, "PDF mangler i lageret"
    try:
        sider = udtræk(pdf)
    except Exception as e:  # ødelagt eller krypteret PDF
        return nøgle, None, f"kunne ikke læses: {e}"
    tegn = sum(len(s) for s in sider)
    data = {
        "noegle": nøgle, "sha256": v["sha256"], "titel": post.get("titel", ""),
        "sider": sider, "tegn": tegn,
        "scannet": bool(sider) and tegn / len(sider) < MIN_TEGN_PR_SIDE,
        "lavet": nu(),
    }
    lager.skriv(tekststi(nøgle), json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json")
    return nøgle, {"sha256": v["sha256"], "sider": len(sider), "tegn": tegn, "scannet": data["scannet"]}, ""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--azure", default=os.environ.get("OVERENSKOMST_AZURE_URL"))
    ap.add_argument("--container", default="arkiv")
    ap.add_argument("--maks", type=int, default=0, help="behandl højst så mange (0 = alle)")
    ap.add_argument("--alle", action="store_true", help="lav tekst igen for alle dokumenter")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    lager = AzureLager(a.azure, a.container) if a.azure else LokaltLager(ARKIV)
    indeks = læs_indeks(lager)
    rå = lager.læs("tekst/indeks.json")
    tindeks: dict = json.loads(rå) if rå else {}

    opgaver = [(k, p) for k, p in sorted(indeks.items())
               if p.get("versioner") and (a.alle or tindeks.get(k, {}).get("sha256") != p["versioner"][-1]["sha256"])]
    if a.maks:
        opgaver = opgaver[:a.maks]
    log.info("%d dokumenter skal have tekst (af %d)", len(opgaver), len(indeks))

    fejl = 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        for i, (nøgle, info, besked) in enumerate(pool.map(lambda kp: behandl(lager, *kp), opgaver), 1):
            if info:
                tindeks[nøgle] = info
            else:
                fejl += 1
                log.warning("%s: %s", nøgle, besked)
            if i % 100 == 0:
                log.info("%d/%d", i, len(opgaver))
                lager.skriv("tekst/indeks.json", json.dumps(tindeks, ensure_ascii=False).encode("utf-8"), "application/json")

    lager.skriv("tekst/indeks.json", json.dumps(tindeks, ensure_ascii=False).encode("utf-8"), "application/json")
    scannede = sum(1 for t in tindeks.values() if t.get("scannet"))
    log.info("Færdig: %d med tekst, %d scannede uden tekst, %d fejl", len(tindeks), scannede, fejl)
    return 0


if __name__ == "__main__":
    sys.exit(main())
