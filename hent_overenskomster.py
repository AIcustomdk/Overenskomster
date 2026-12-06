"""
Henter danske overenskomster fra offentlige kilder og gemmer alle versioner.

Kilder i denne version:
  - KL (kommuner): alle PDF'er på KL's overenskomstsider
  - Medarbejder- og Kompetencestyrelsen (stat): alle cirkulærer med PDF
  - Private: faste PDF-links + TEKNIQ's overenskomstsider
  - Manuel: PDF'er, som er hentet i hånden og lagt i indbakke/ (se manuelle.csv)

Ikke med (se README): OK-portalen (regioner), DI og Dansk Erhverv.

Kør:  python hent_overenskomster.py            (alle kilder, gem i mappen arkiv)
      python hent_overenskomster.py --azure https://stoverenskomster.blob.core.windows.net
                                               (gem i Azure-containeren "arkiv")
      python hent_overenskomster.py --kun kl   (kun én kilde: kl, medst, privat, manuel)
      python hent_overenskomster.py --tørkørsel (find dokumenter, men hent ikke PDF'er)
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import logging
import os
import re
import sys
import time
import urllib.robotparser
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

# ---------------------------------------------------------------- indstillinger

USER_AGENT = "AIcustom-overenskomstarkiv/0.1 (+https://aicustom.dk)"
PAUSE_SEKUNDER = 2.0          # pause mellem kald til samme server
TIMEOUT = 60
ARKIV = Path(__file__).resolve().parent / "arkiv"

KL_SIDER = [
    "https://www.kl.dk/arbejdsgiver/overenskomster-og-aftaler/overenskomster-paa-fagomraader/paedagogisk-omraade",
    "https://www.kl.dk/arbejdsgiver/overenskomster-og-aftaler/overenskomster-paa-fagomraader/aeldre-sundhed-og-service",
    "https://www.kl.dk/arbejdsgiver/overenskomster-og-aftaler/overenskomster-paa-fagomraader/undervisningsomraadet",
    "https://www.kl.dk/arbejdsgiver/overenskomster-og-aftaler/overenskomster-paa-fagomraader/administrativt-omraade",
    "https://www.kl.dk/arbejdsgiver/overenskomster-og-aftaler/overenskomster-paa-fagomraader/teknisk-omraade",
    "https://www.kl.dk/arbejdsgiver/overenskomster-og-aftaler/oevrige-overenskomstgrupper",
    "https://www.kl.dk/arbejdsgiver/overenskomster-og-aftaler/tvaergaaende-aftaler",
    "https://www.kl.dk/arbejdsgiver/overenskomster-og-aftaler/doegnarbejdstid",
    "https://www.kl.dk/arbejdsgiver/overenskomster-og-aftaler/overenskomstforhandlinger-2026",
]
# Grupper på KL's sider, der ikke er overenskomster eller aftaler
KL_SPRING_OVER_GRUPPER = {"vejledninger", "faq", "genveje", "historiske vejledninger"}

MEDST_LISTE = "https://cirkulaere.medst.dk/love-regler-og-aftaler/cirkulaerer/"
MEDST_MAKS_SIDER = 400       # listen går tilbage til ca. 2007
MEDST_STOP_EFTER_KENDTE = 3  # stop, når så mange sider i træk kun har kendte cirkulærer
# Skift navnet, hvis en fejl har gemt en forkert "læst helt"-markering (v1 blev sat for tidligt)
MEDST_STATUS_NØGLE = "medst_fuld_v2"

TEKNIQ_LISTE = "https://www.tekniq.dk/dit-personale/overenskomster-og-lokalaftaler/se-alle-overenskomster/"
# TEKNIQ's robots.txt forbyder /media/, hvor PDF'erne ligger. Slås til, hvis TEKNIQ giver lov.
TEKNIQ_AKTIV = False

# Private overenskomster, der ligger som faste PDF-links (udvides løbende).
# Fjernet 2026-12-05 pga. døde links eller blokering: HORESTA koncept- og hoteloverenskomst,
# 3F kantine- og industrioverenskomst (byggeri), Finans Danmark STOK (403).
PRIVATE_PDF = [
    ("HORESTA", "HORESTA-HK overenskomst 2025-2028", "https://www.horesta.dk/media/qf1dopbc/horesta_hk_overenskomst_2025-2028_samlet_final.pdf"),
    ("HORESTA", "Elevoverenskomsten 2025-2028", "https://horesta.dk/media/kz0bsou2/2025-2028-elevoverenskomsten_final.pdf"),
    ("HORESTA", "Caféoverenskomst 2025-2028", "https://www.horesta.dk/media/tzln4j2g/cafeoverenskomst-2025-2028_final_samlet.pdf"),
    ("3F", "Bygningsoverenskomsten 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/byggegruppen/overenskomster/bygningsoverenskomsten-2025-2028_002.pdf"),
    ("3F", "Gulvoverenskomsten 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/byggegruppen/overenskomster/gulvoverenskomsten-2025-2028.pdf"),
    ("3F", "Industri- og VVS-overenskomsten 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/industrigruppen/overenskomster/industri--og-vvs-overenskomsten-2025-2028.pdf"),
    ("3F", "Industriens Funktionæroverenskomst", "https://www.3f.dk/-/media/files/artikler/overenskomst/industrigruppen/overenskomster/industriens-funktionaeroverenskomst.pdf"),
    ("3F", "Industriens organisationsaftaler", "https://www.3f.dk/-/media/files/artikler/overenskomst/industrigruppen/overenskomster/industriens_organisationsaftaler.pdf"),
    ("3F", "Skadeserviceoverenskomsten (3F og DI) 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/privat-service/overenskomster/skadeserviceoverenskomsten-mellem-3f-og-di-2025-2028.pdf"),
    ("3F", "Restaurantoverenskomst, fastløn (DE) 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/privat-service/overenskomster/restaurantoverenskomst-fastloen-de-2025-2028.pdf"),
    ("3F", "Cafeterieroverenskomst 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/privat-service/overenskomster/cafeterier-overenskomst-2025-28.pdf"),
    ("3F", "DE-overenskomst for Netto 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/transportgruppen/dea---overenskomst-for-netto-2025-2028.pdf"),
    ("Blik & Rør", "Industri- og VVS-overenskomsten 2025-2028", "https://blikroer.dk/sites/default/files/2026-06/Endelig%20Industri-%20og%20VVS%20overenskomst%202025-2028_1.pdf"),
    ("Dansk Journalistforbund", "Industriens Overenskomst 2025-2028", "https://www.djf.dk/wp-content/uploads/2025/06/industriens_OK_1025-28.pdf"),
    ("Coop", "Butiksoverenskomsten 2025-2028", "https://coop.dk/media/0jadsbh0/butiksoverenskomsten-2025-2028.pdf"),
    ("Coop", "Coop håndværkeroverenskomst 2025", "https://coop.dk/media/1vfejysa/coop-haandvaerkeroverenskomst-2025.pdf"),
    ("3F", "SKANOL transport- og logistikoverenskomst 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/transportgruppen/skanol---transport--og-logistikoverenskomst-2025-2028.pdf"),
    ("3F", "DIO II overenskomst for Hjem-IS 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/transportgruppen/dio-ii-overenskomst-for-hjem-is-2025-2028.pdf"),
    ("Blik & Rør", "Særoverenskomst VVS-området 2025-2028", "https://blikroer.dk/sites/default/files/2026-06/S%C3%A6roverenskomst%20VVS-omr%C3%A5det%202025%20-%202028.pdf"),
    ("DM", "Arkitektoverenskomsten 2025-2028", "https://dm.dk/media/l3nch4oe/arkitektoverenskomsten-2025-2028.pdf"),
    # Tilføjet 2026-12-06: de største private områder (FAOS' hovedforhandlingsområder OK25)
    ("3F", "Bygge- og anlægsoverenskomsten 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/byggegruppen/overenskomster/bygge--og-anlaegsoverenskomsten-2025-2028.pdf"),
    ("3F", "Murer- og murerarbejdsmandsarbejde 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/byggegruppen/overenskomster/murer--og-murerarbejdsmandsarbejde-2025-2028_001.pdf"),
    ("3F", "Industrioverenskomsten (byggeri) 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/byggegruppen/overenskomster/industrioverenskomsten-2025-2028_001.pdf"),
    ("3F", "Fællesoverenskomst for lagerarbejdere, chauffører og havnearbejdere 2025-2028", "https://3f.dk/-/media/files/artikler/overenskomst/transportgruppen/fllesoverenskomst-for-lagerarbejdere-chauffrer-og-havnearbejdere-20252028.pdf"),
    ("3F", "Transport- og logistikoverenskomst 2025-2028, bog II (organisationsaftaler og bilag)", "https://www.3f.dk/-/media/files/artikler/overenskomst/transportgruppen/transport-og-logistikoverenskomst-2025-2028---bog-ii----organisationsaftaler-og-bilag.pdf"),
    ("3F", "DE Fællesoverenskomst for provinsen (DMA) 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/transportgruppen/dea-faellesoverenskomst-for-provinsen-dma-2025-2028.pdf"),
    ("3F", "Lærlingeoverenskomst (transport) 2025-2028", "https://3f.dk/-/media/files/artikler/overenskomst/transportgruppen/laerlingeoverenskomst-2025-2028.pdf"),
    ("3F", "Drivkraft Danmark landsoverenskomst for chauffører og lagerarbejdere 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/transportgruppen/drivkraft-danmark-landsoverenskomst-for-chauffoerer-og-lagerarbejdere-2025-2028.pdf"),
    ("3F", "Serviceoverenskomsten (DI) 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/privat-service/overenskomster/serviceoverenskomsten---2025-2028.pdf"),
    ("3F", "DE Serviceoverenskomst 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/privat-service/overenskomster/dea-serviceoverenskomt-2025-2028.pdf"),
    ("3F", "DE Elevoverenskomst (service) 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/privat-service/overenskomster/dea---elevoverenskomst-2025-2028.pdf"),
    ("3F", "Kantineoverenskomst 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/privat-service/overenskomster/kantineoverenskomst---2025-2028.pdf"),
    ("3F", "Vinduespolereroverenskomsten (DI) 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/transportgruppen/2025-2028-di-vinduespolereroverenskomsten.pdf"),
    ("3F", "Vikaroverenskomst (HORESTA) 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/privat-service/overenskomster/vikaroverenskomst-horesta-2025-2028.pdf"),
    ("3F", "McDonald's overenskomst 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/privat-service/overenskomster/mcdonalds-2025-2028.pdf"),
    ("3F", "Espresso House overenskomst 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/privat-service/overenskomster/espresso-house-2025-2028.pdf"),
    ("3F", "Gartneroverenskomst (GLS-A) 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/den-groenne-gruppe/overenskomster/4009---gartneroverenskomst-2025-2028.pdf"),
    ("3F", "Agroindustri (GLS-A) 2026-2029", "https://www.3f.dk/-/media/files/artikler/overenskomst/den-groenne-gruppe/overenskomster/4012---agroindustri--2026-2029---endelig-07,-d-,07,-d-,26---web.pdf"),
    ("HORESTA", "Hoteloverenskomst, fastløn 2025-2028", "https://shop.horesta.dk/media/l0rn3zju/hoteloverenskomst-fastloen-2025-2028_final_samlet-20-05-25.pdf"),
    ("HORESTA", "Hoteloverenskomst, provisionsløn 2025-2028", "https://shop.horesta.dk/media/4qnlje0v/horesta-hoteloverenskomst-provisionsloen-2025-2028_final_samlet.pdf"),
    ("HORESTA", "Konceptoverenskomst 2025-2028", "https://www.horesta.dk/media/ebibawfl/konceptoverenskomst-2025-2028-final-samlet.pdf"),
    ("Fødevareforbundet NNF", "Slagterindustriens overenskomst 2025-2028", "https://nnf.dk/media/rygghoaq/slagterindustri-2025-2028.pdf"),
    ("Fødevareforbundet NNF", "Den Fødevareindustrielle Overenskomst (DFO) 2025-2028", "https://nnf.dk/media/hcogdmv2/dfo-2025-2028-14082026.pdf"),
    ("Fødevareforbundet NNF", "Mejeribranchens fællesoverenskomst 2025-2028", "https://www.nnf.dk/media/eaejga20/mejeribranchens-faellesoverenskomst-2025-2028-v2.pdf"),
    ("Fødevareforbundet NNF", "HORESTA bageroverenskomsten 2025-2028", "https://nnf.dk/media/wslj3u40/horesta-bageroverenskomsten-ok-2025-2028-v1.pdf"),
    ("Finans Danmark", "Standardoverenskomsten for finanssektoren (STOK) 2025-2028", "https://arbejdsgiver.finansdanmark.dk/system/files/documents/2025-05/Stok_2025-2028.pdf"),
    ("Coop", "Teknikeroverenskomsten 2025-2028", "https://coop.dk/media/0wucdtrl/teknikeroverenskomsten-2025-2028.pdf"),
]

# Manuelt hentede PDF'er: læg dem i mappen "indbakke/" i lageret (Azure-containeren arkiv).
# Titel, organisation og kildeside slås op i manuelle.csv ud fra filnavnet. Ukendte filer
# skal hedde "Organisation - Titel.pdf". Rækker uden fil vises på siden som "kun link".
INDBAKKE = "indbakke/"
MANUELLE_CSV = Path(__file__).resolve().parent / "manuelle.csv"

# Domæner vi bevidst ikke henter fra, før der er givet tilladelse
SPÆRREDE_DOMÆNER = {"danskindustri.dk", "www.danskindustri.dk", "danskerhverv.dk", "www.danskerhverv.dk"}

log = logging.getLogger("overenskomster")


# ---------------------------------------------------------------- datamodel

@dataclass
class Dokument:
    kilde: str            # kl, medst, privat
    nøgle: str            # fast id på tværs af versioner, fx "kl:60.01"
    titel: str
    url: str              # direkte link til PDF
    område: str           # Kommune, Stat, Privat
    gruppe: str = ""
    nummer: str = ""
    runde: str = ""       # OK24, OK26, 2025-2028 ...
    side: str = ""        # siden, hvor linket blev fundet
    ekstra: dict = field(default_factory=dict)
    type: str = ""        # Overenskomst, Aftale, Cirkulære, Vejledning, Andet


# ---------------------------------------------------------------- netværk

class Henter:
    """Høflig HTTP-klient: identificerer sig, overholder robots.txt og holder pause."""

    def __init__(self) -> None:
        self.s = requests.Session()
        self.s.headers["User-Agent"] = USER_AGENT
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self._sidst: dict[str, float] = {}

    def _må_hente(self, url: str) -> bool:
        host = urlparse(url).netloc
        if host in SPÆRREDE_DOMÆNER:
            log.info("Springer over (ingen tilladelse endnu): %s", url)
            return False
        if host not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                r = self.s.get(f"https://{host}/robots.txt", timeout=TIMEOUT)
                rp.parse(r.text.splitlines() if r.status_code == 200 else [])
                self._robots[host] = rp
            except requests.RequestException:
                self._robots[host] = None  # ingen robots.txt = tilladt
        rp = self._robots[host]
        if rp is not None and not rp.can_fetch(USER_AGENT, url):
            log.warning("Blokeret af robots.txt: %s", url)
            return False
        return True

    def _vent(self, url: str) -> None:
        host = urlparse(url).netloc
        dt = time.monotonic() - self._sidst.get(host, 0)
        if dt < PAUSE_SEKUNDER:
            time.sleep(PAUSE_SEKUNDER - dt)
        self._sidst[host] = time.monotonic()

    def get(self, url: str, headers: dict | None = None) -> requests.Response | None:
        if not self._må_hente(url):
            return None
        self._vent(url)
        try:
            r = self.s.get(url, timeout=TIMEOUT, headers=headers or {})
        except requests.RequestException as e:
            log.warning("Fejl ved %s: %s", url, e)
            return None
        if r.status_code not in (200, 304):
            log.warning("HTTP %s ved %s", r.status_code, url)
            return None
        return r

    def html(self, url: str) -> BeautifulSoup | None:
        r = self.get(url)
        return BeautifulSoup(r.text, "html.parser") if r is not None else None


# ---------------------------------------------------------------- hjælpere

def rens_url(url: str) -> str:
    """Fjern KL's '?format=noformat' og lignende, så samme fil får samme URL."""
    return url.split("?")[0]


def slug(tekst: str) -> str:
    t = tekst.lower()
    for a, b in (("æ", "ae"), ("ø", "oe"), ("å", "aa")):
        t = t.replace(a, b)
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:80]


def forrige_overskrift(tag) -> str:
    h = tag.find_previous(["h2", "h3", "h4"])
    return h.get_text(" ", strip=True) if h else ""


KL_STØRRELSE = re.compile(r"\s+\d+,\d+\s*MB\s*\w*\s*$", re.I)
KL_NUMMER = re.compile(
    r"^(?P<forl>Forlænget\s+)?(?P<runde>O\.?\s?\d{2}|OK\s?\d{2})?\s*(?P<nr>\d{1,2}(?:[.\s]\d{2}){1,2}[a-z]?)\b",
    re.I,
)


def tolk_kl_linktekst(tekst: str) -> tuple[str, str, str]:
    """Returnér (nummer, runde, titel) fra fx 'OK26 60.01 Overenskomst for ... 0,98 MB pdf'."""
    tekst = KL_STØRRELSE.sub("", tekst).strip()
    m = KL_NUMMER.match(tekst)
    if not m:
        runde = ""
        m2 = re.match(r"^(OK\s?\d{2}|O\.?\d{2})\s+", tekst, re.I)
        if m2:
            runde = m2.group(1)
            tekst = tekst[m2.end():]
        m4 = re.match(r"^(\d{2})(\d{2})\s+", tekst)   # fx "2801 aftale ..." -> 28.01
        if m4:
            return f"{m4.group(1)}.{m4.group(2)}", normaliser_runde(runde), tekst[m4.end():]
        return "", normaliser_runde(runde), tekst
    nr = m.group("nr").replace(" ", ".")
    runde = "Forlænget" if m.group("forl") else normaliser_runde(m.group("runde") or "")
    return nr, runde, tekst[m.end():].strip(" -–")


def normaliser_runde(r: str) -> str:
    m = re.search(r"(\d{2})", r or "")
    return f"OK{m.group(1)}" if m else ""


VEJLEDNING_ORD = ("vejledning", "faq", "præsentation", "pjece", "plakat", "brev ", "brev til", "materialesamling",
                  "årshjul", "q&a", "orientering", "lpnyt", "fælles billeder", "håndbog", "vejledende")


def dokumenttype(titel: str) -> str:
    t = titel.lower()
    if any(o in t for o in VEJLEDNING_ORD):
        return "Vejledning"
    if "overenskomst" in t:
        return "Overenskomst"
    if re.search(r"aftale|protokollat|reglement|forlig", t):
        return "Aftale"
    return "Andet"


# ---------------------------------------------------------------- kilder

def find_kl(h: Henter) -> list[Dokument]:
    docs: dict[str, Dokument] = {}
    for side in KL_SIDER:
        soup = h.html(side)
        if soup is None:
            continue
        docs_før = len(docs)
        for a in soup.select("a[href]"):
            href = a["href"]
            if ".pdf" not in href.lower():
                continue
            gruppe = forrige_overskrift(a)
            if gruppe.lower() in KL_SPRING_OVER_GRUPPER:
                continue
            url = rens_url(urljoin(side, href))
            nr, runde, titel = tolk_kl_linktekst(a.get_text(" ", strip=True))
            nøgle = f"kl:{nr}" if nr else f"kl:{slug(titel)}"
            # Samme nummer kan stå i flere runder (fx OK21 og OK24). Behold den nyeste.
            gl = docs.get(nøgle)
            if gl and gl.runde >= runde:
                continue
            docs[nøgle] = Dokument("kl", nøgle, titel, url, "Kommune", gruppe, nr, runde, side,
                                   type=dokumenttype(titel))
        log.info("KL %s: %d dokumenter", side.rsplit("/", 1)[-1], len(docs) - docs_før)
    return list(docs.values())


MEDST_NR = re.compile(r"/(\d{3}-\d{2})(?:-|/|$)")
# Cirkulærer fra 2008 og før har datoer i stedet for numre (fx /20081212-titel/). Vi henter fra 2009 og frem,
# så en side kun med den slags links betyder, at listen er læst så langt, vi vil.
MEDST_GAMMEL = re.compile(r"/(?:19|20)\d{6}(?:-|/|$)")
MEDST_ERSTATTER = re.compile(r"(?:afløser|erstatter|ophæver)[^.]{0,200}?(\d{3}-\d{2})", re.I)


def find_medst(h: Henter, indeks: dict | None = None, tidlig_stop: bool = False,
               maks_sider: int = MEDST_MAKS_SIDER) -> tuple[list[Dokument], bool]:
    """Gennemgår cirkulærelisten. Kendte cirkulærer (fra indekset) slås ikke op igen.
    tidlig_stop: stop efter nogle sider kun med kendte cirkulærer. Bruges kun, når listen
    tidligere er gennemgået helt. Returnerer (dokumenter, om listen blev læst helt til bunden)."""
    indeks = indeks or {}
    komplet = False
    kendte = {k.split(":", 1)[1]: p for k, p in indeks.items() if k.startswith("medst:") and p.get("versioner")}
    cirkulærer: dict[str, tuple[str, str]] = {}
    sider_uden_nye = 0
    for n in range(1, maks_sider + 1):
        soup = h.html(f"{MEDST_LISTE}?pageNumber={n}")
        if soup is None:
            break
        links = soup.select("a[href*='/cirkulaerer/']")
        nye = ukendte = genkendte = 0
        for a in links:
            url = urljoin(MEDST_LISTE, a["href"])
            m = MEDST_NR.search(url)
            if not m:
                continue
            genkendte += 1
            if m.group(1) not in cirkulærer:
                cirkulærer[m.group(1)] = (url, a.get_text(" ", strip=True))
                nye += 1
                ukendte += m.group(1) not in kendte
        log.info("Medst side %d: %d nye cirkulærer", n, nye)
        if genkendte and nye == 0:   # kun gentagelser: vi er forbi sidste side
            komplet = True
            break
        if not genkendte:
            if not links:   # tom side: listen er slut
                komplet = True
            elif any(MEDST_GAMMEL.search(a["href"]) for a in links):   # nået cirkulærer fra før 2009
                log.info("Medst side %d: kun cirkulærer fra før 2009, listen er læst så langt, vi henter", n)
                komplet = True
            else:   # links, vi ikke kan tolke: stop, men marker ikke listen som læst helt
                log.warning("Medst side %d: %d links uden genkendeligt nummer, stopper uden at markere listen som komplet", n, len(links))
            break
        sider_uden_nye = 0 if ukendte else sider_uden_nye + 1
        if tidlig_stop and sider_uden_nye >= MEDST_STOP_EFTER_KENDTE:
            log.info("Medst: %d sider i træk uden nye cirkulærer, stopper", sider_uden_nye)
            break

    docs = []
    for nr, (side, titel) in sorted(cirkulærer.items()):
        if nr in kendte:   # brug det, vi allerede ved, i stedet for at slå siden op igen
            p = kendte[nr]
            docs.append(Dokument("medst", f"medst:{nr}", p.get("titel") or titel, p["versioner"][-1]["url"], "Stat",
                                 "Cirkulære", nr, p.get("runde", ""), p.get("side", side),
                                 p.get("ekstra", {}), type="Cirkulære"))
            continue
        soup = h.html(side)
        if soup is None:
            continue
        pdf = next((urljoin(side, a["href"]) for a in soup.select("a[href]") if a["href"].lower().split("?")[0].endswith(".pdf")), None)
        if not pdf:
            log.warning("Ingen PDF på %s", side)
            continue
        tekst = soup.get_text(" ", strip=True)
        erstatter = sorted({x for x in MEDST_ERSTATTER.findall(tekst) if x != nr})
        år = ("19" if int(nr[-2:]) > 50 else "20") + nr[-2:]
        docs.append(Dokument("medst", f"medst:{nr}", titel or nr, rens_url(pdf), "Stat",
                             "Cirkulære", nr, år, side, {"erstatter": erstatter}, type="Cirkulære"))
    return docs, komplet


def find_privat(h: Henter) -> list[Dokument]:
    docs = [Dokument("privat", f"privat:{slug(org)}:{slug(t)}", t, u, "Privat", org, type=dokumenttype(t))
            for org, t, u in PRIVATE_PDF]
    soup = h.html(TEKNIQ_LISTE) if TEKNIQ_AKTIV else None
    if soup is not None:
        undersider = {urljoin(TEKNIQ_LISTE, a["href"]) for a in soup.select("a[href*='se-alle-overenskomster/']")}
        undersider.discard(TEKNIQ_LISTE)
        for side in sorted(undersider):
            s = h.html(side)
            if s is None:
                continue
            for a in s.select("a[href]"):
                if a["href"].lower().split("?")[0].endswith(".pdf"):
                    t = a.get_text(" ", strip=True) or Path(urlparse(a["href"]).path).stem
                    docs.append(Dokument("privat", f"privat:tekniq:{slug(t)}", t,
                                         rens_url(urljoin(side, a["href"])), "Privat", "TEKNIQ", side=side,
                                         type=dokumenttype(t)))
    return docs


def fjern_dubletter(docs: list[Dokument]) -> list[Dokument]:
    """Samme PDF kan stå flere steder under forskellige linktekster. Behold den første."""
    set_: set[str] = set()
    ud = []
    for d in docs:
        if d.url in set_:
            continue
        set_.add(d.url)
        ud.append(d)
    if len(ud) < len(docs):
        log.info("Fjernede %d dubletter", len(docs) - len(ud))
    return ud


KILDER = {"kl": find_kl, "medst": lambda h: find_medst(h)[0], "privat": find_privat, "manuel": None}


# ---------------------------------------------------------------- lager

class Lager:
    """Hvor arkivet gemmes: en lokal mappe eller en Azure-container. Stier er altid med '/'."""

    def læs(self, sti: str) -> bytes | None: ...
    def skriv(self, sti: str, data: bytes, indholdstype: str = "application/octet-stream") -> None: ...
    def beskrivelse(self) -> str: ...
    def liste(self, præfiks: str) -> set[str]: ...


class LokaltLager(Lager):
    def __init__(self, rod: Path) -> None:
        self.rod = rod
        rod.mkdir(parents=True, exist_ok=True)

    def læs(self, sti: str) -> bytes | None:
        f = self.rod / sti
        return f.read_bytes() if f.exists() else None

    def skriv(self, sti: str, data: bytes, indholdstype: str = "application/octet-stream") -> None:
        f = self.rod / sti
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f.name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(f)

    def beskrivelse(self) -> str:
        return str(self.rod)

    def liste(self, præfiks: str) -> set[str]:
        mappe = self.rod / præfiks
        if not mappe.exists():
            return set()
        return {f.relative_to(self.rod).as_posix() for f in mappe.rglob("*") if f.is_file()}


class AzureLager(Lager):
    """Logger ind med DefaultAzureCredential: 'az login' på en pc, managed identity i Azure."""

    def __init__(self, konto_url: str, container: str = "arkiv") -> None:
        from azure.identity import DefaultAzureCredential
        from azure.storage.blob import BlobServiceClient
        self.c = BlobServiceClient(konto_url, credential=DefaultAzureCredential()).get_container_client(container)
        self.navn = f"{konto_url.rstrip('/')}/{container}"

    def læs(self, sti: str) -> bytes | None:
        from azure.core.exceptions import ResourceNotFoundError
        try:
            return self.c.download_blob(sti).readall()
        except ResourceNotFoundError:
            return None

    def skriv(self, sti: str, data: bytes, indholdstype: str = "application/octet-stream") -> None:
        from azure.storage.blob import ContentSettings
        self.c.upload_blob(sti, data, overwrite=True, content_settings=ContentSettings(content_type=indholdstype))

    def beskrivelse(self) -> str:
        return self.navn

    def liste(self, præfiks: str) -> set[str]:
        return {b.name for b in self.c.list_blobs(name_starts_with=præfiks)}


# ---------------------------------------------------------------- arkiv

def nu() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def læs_indeks(lager: Lager) -> dict:
    data = lager.læs("indeks.json")
    indeks = json.loads(data.decode("utf-8")) if data else {}
    for p in indeks.values():   # ældre kørsler på Windows gemte stier med '\'
        for v in p.get("versioner", []):
            v["fil"] = v.get("fil", "").replace("\\", "/")
    # Første version oprettede tomme poster for fejlede hentninger. De ryddes væk.
    return {k: p for k, p in indeks.items() if p.get("versioner") or p.get("titel")}


def læs_status(lager: Lager) -> dict:
    data = lager.læs("status.json")
    return json.loads(data.decode("utf-8")) if data else {}


def gem_indeks(lager: Lager, indeks: dict) -> None:
    lager.skriv("indeks.json", json.dumps(indeks, ensure_ascii=False, indent=1).encode("utf-8"), "application/json")


def csv_bytes(rækker: list[list]) -> bytes:
    buf = io.StringIO()
    csv.writer(buf, delimiter=";", lineterminator="\r\n").writerows(rækker)
    return ("﻿" + buf.getvalue()).encode("utf-8")   # BOM, så Excel viser æøå rigtigt


FORSVUNDET = "Forsvundet fra kilden"


def log_ændring(lager: Lager, rækker: list[list[str]], genfundne: set[str] | None = None) -> None:
    """Tilføj rækker til aendringer.csv. Dokumenter, der er dukket op igen, får deres
    'forsvundet'-rækker fjernet, så loggen ikke viser falske forsvindinger."""
    genfundne = genfundne or set()
    if not rækker and not genfundne:
        return
    hoved = ["Tidspunkt", "Hændelse", "Nøgle", "Område", "Titel", "URL"]
    gammel = lager.læs("aendringer.csv")
    eksisterende = list(csv.reader(io.StringIO(gammel.decode("utf-8-sig")), delimiter=";")) if gammel else [hoved]
    eksisterende = [r for r in eksisterende if not (len(r) > 2 and r[1] == FORSVUNDET and r[2] in genfundne)]
    lager.skriv("aendringer.csv", csv_bytes(eksisterende + rækker), "text/csv; charset=utf-8")


def hent_og_gem(h: Henter, lager: Lager, d: Dokument, indeks: dict, ændringer: list) -> bool:
    """Returnerer True, hvis indekset er ændret."""
    post = indeks.setdefault(d.nøgle, {"versioner": []})
    sidste = post["versioner"][-1] if post["versioner"] else None

    headers = {}
    if sidste and sidste.get("url") == d.url:
        if sidste.get("etag"):
            headers["If-None-Match"] = sidste["etag"]
        if sidste.get("last_modified"):
            headers["If-Modified-Since"] = sidste["last_modified"]

    r = h.get(d.url, headers)
    post.update(titel=d.titel, område=d.område, gruppe=d.gruppe, nummer=d.nummer, runde=d.runde,
                kilde=d.kilde, side=d.side, type=d.type, url=d.url, ekstra=d.ekstra)
    if r is None:
        post["fejl"] = nu()
        return True
    post.pop("fejl", None)
    post["set_senest"] = nu()
    if r.status_code == 304:
        return True
    if not r.content.startswith(b"%PDF"):
        log.warning("Ikke en PDF: %s", d.url)
        post["fejl"] = nu()
        return True

    sha = hashlib.sha256(r.content).hexdigest()
    if sidste and sidste["sha256"] == sha:
        sidste.update(url=d.url, etag=r.headers.get("ETag"), last_modified=r.headers.get("Last-Modified"))
        return True

    sti = f"pdf/{slug(d.nøgle.replace(':', '-'))}/{datetime.now():%Y-%m-%d}_{sha[:10]}.pdf"
    lager.skriv(sti, r.content, "application/pdf")
    post["versioner"].append({
        "sha256": sha, "fil": sti, "url": d.url, "hentet": nu(),
        "etag": r.headers.get("ETag"), "last_modified": r.headers.get("Last-Modified"),
        "runde": d.runde, "titel": d.titel,
    })
    hændelse = "Ny" if sidste is None else "Ændret"
    ændringer.append([nu(), hændelse, d.nøgle, d.område, d.titel, d.url])
    log.info("%s: %s (%s)", hændelse, d.titel, d.nøgle)
    return True


def læs_manuelle_csv() -> dict[str, dict]:
    if not MANUELLE_CSV.exists():
        return {}
    rækker = csv.DictReader(io.StringIO(MANUELLE_CSV.read_text(encoding="utf-8-sig")), delimiter=";")
    return {r["filnavn"].strip().lower(): r for r in rækker if (r.get("filnavn") or "").strip()}


def gæt_fra_filnavn(navn: str) -> dict:
    """'HK - Funktionæroverenskomsten 2025-2028.pdf' -> organisation HK, titel resten."""
    stamme = Path(navn).stem
    org, _, titel = stamme.partition(" - ")
    return {"organisation": org.strip() if titel else "Andet", "titel": (titel or stamme).strip(),
            "kildeside": "", "runde": ""}


def indlæs_manuelle(lager: Lager, indeks: dict, ændringer: list, tørkørsel: bool = False) -> set[str]:
    """Læg manuelt hentede PDF'er fra indbakken i arkivet. Returnerer de fundne nøgler.
    Filerne bliver liggende i indbakken; en fil med samme navn og nyt indhold bliver en ny version."""
    meta = læs_manuelle_csv()
    filer = {Path(s).name.lower(): s for s in lager.liste(INDBAKKE) if s.lower().endswith(".pdf")}
    fundne: set[str] = set()
    for navn in sorted(set(meta) | set(filer)):
        sti = filer.get(navn)
        m = meta.get(navn) or gæt_fra_filnavn(Path(sti).name)
        org, titel, side = m["organisation"].strip(), m["titel"].strip(), (m.get("kildeside") or "").strip()
        if sti is None and not side:
            continue   # hverken fil eller link: intet at vise
        nøgle = f"manuel:{slug(org)}:{slug(titel)}"
        fundne.add(nøgle)
        if tørkørsel:
            print(f"Privat;{dokumenttype(titel)};{nøgle};{m.get('runde', '')};{titel};{'fil' if sti else 'kun link'}")
            continue
        post = indeks.setdefault(nøgle, {"versioner": []})
        post.update(titel=titel, område="Privat", gruppe=org, nummer="", runde=(m.get("runde") or "").strip(),
                    kilde="manuel", side=side, type=dokumenttype(titel), url="", ekstra={},
                    kun_link=sti is None, set_senest=nu())
        if sti is None:
            continue
        data = lager.læs(sti)
        if not data or not data.startswith(b"%PDF"):
            log.warning("Manuel fil er ikke en PDF: %s", sti)
            post["fejl"] = nu()
            continue
        post.pop("fejl", None)
        sha = hashlib.sha256(data).hexdigest()
        sidste = post["versioner"][-1] if post["versioner"] else None
        if sidste and sidste["sha256"] == sha:
            continue
        ny = f"pdf/{slug(nøgle.replace(':', '-'))}/{datetime.now():%Y-%m-%d}_{sha[:10]}.pdf"
        lager.skriv(ny, data, "application/pdf")
        post["versioner"].append({"sha256": sha, "fil": ny, "url": "", "hentet": nu(), "etag": None,
                                  "last_modified": None, "runde": post["runde"], "titel": titel, "indbakke": sti})
        hændelse = "Ny" if sidste is None else "Ændret"
        ændringer.append([nu(), hændelse, nøgle, "Privat", titel, side])
        log.info("Manuel %s: %s (%s)", hændelse.lower(), titel, nøgle)
    log.info("manuel: %d dokumenter (%d med fil)", len(fundne), len(filer))
    return fundne


def marker_forsvundne(indeks: dict, fundne: set[str], kilder: list[str], ændringer: list) -> set[str]:
    """Markér dokumenter fra de fuldt gennemgåede kilder, som ikke blev fundet. Returnerer genfundne."""
    genfundne = set()
    for nøgle, post in indeks.items():
        if nøgle in fundne:
            if post.pop("forsvundet", None):
                genfundne.add(nøgle)
        elif post.get("kilde") in kilder and not post.get("forsvundet"):
            post["forsvundet"] = nu()
            ændringer.append([nu(), FORSVUNDET, nøgle, post.get("område", ""), post.get("titel", ""), ""])
    return genfundne


def skriv_katalog(lager: Lager, indeks: dict) -> None:
    rækker = [["Område", "Type", "Kilde", "Gruppe", "Nummer", "Runde", "Titel", "Versioner",
               "Seneste fil", "URL", "Forsvundet", "Fejl"]]
    for nøgle, p in sorted(indeks.items()):
        v = p["versioner"][-1] if p["versioner"] else {}
        if not p.get("versioner") and not p.get("titel"):
            continue
        type_ = p.get("type") or ("Cirkulære" if p.get("kilde") == "medst" else dokumenttype(p.get("titel", "")))
        rækker.append([p.get("område"), type_, p.get("kilde"), p.get("gruppe"), p.get("nummer"),
                       p.get("runde"), p.get("titel"), len(p["versioner"]), v.get("fil", ""),
                       v.get("url") or p.get("url", ""), p.get("forsvundet", ""), p.get("fejl", "")])
    lager.skriv("katalog.csv", csv_bytes(rækker), "text/csv; charset=utf-8")


# ---------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--kun", choices=sorted(KILDER), action="append", help="kun denne kilde (kan gentages)")
    ap.add_argument("--tørkørsel", action="store_true", help="find dokumenter, men hent ingen PDF'er")
    ap.add_argument("--azure", metavar="KONTO_URL", default=os.environ.get("OVERENSKOMST_AZURE_URL"),
                    help="gem i Azure, fx https://stoverenskomster.blob.core.windows.net (ellers mappen arkiv)")
    ap.add_argument("--container", default=os.environ.get("OVERENSKOMST_CONTAINER", "arkiv"))
    args = ap.parse_args()

    ARKIV.mkdir(exist_ok=True)
    kørselslog = io.StringIO()   # denne kørsels log, som også gemmes i lageret
    handlers = [logging.StreamHandler(sys.stdout), logging.StreamHandler(kørselslog)]
    if not args.azure:
        handlers.append(logging.FileHandler(ARKIV / "log.txt", encoding="utf-8"))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)
    logging.getLogger("azure").setLevel(logging.WARNING)   # Azure-pakken logger ellers hvert HTTP-kald
    lager: Lager = AzureLager(args.azure, args.container) if args.azure else LokaltLager(ARKIV)
    log.info("Gemmer i %s", lager.beskrivelse())
    try:
        return kør(lager, args.kun or list(KILDER), args.tørkørsel)
    finally:
        if args.azure and not args.tørkørsel:
            gammel = (lager.læs("log.txt") or b"").decode("utf-8", "replace")
            lager.skriv("log.txt", (gammel + kørselslog.getvalue()).encode("utf-8"), "text/plain; charset=utf-8")


def kør(lager: Lager, kilder: list[str], tørkørsel: bool = False) -> int:
    h = Henter()
    indeks = læs_indeks(lager)
    ændringer: list[list[str]] = []
    fundne: set[str] = set()

    status = læs_status(lager)
    for k in list(kilder):
        if k == "manuel":
            fundne |= indlæs_manuelle(lager, indeks, ændringer, tørkørsel)
            continue
        if k == "medst":
            docs, komplet = find_medst(h, indeks, tidlig_stop=bool(status.get(MEDST_STATUS_NØGLE)))
            if komplet:
                status[MEDST_STATUS_NØGLE] = nu()
            else:
                log.info("Medst: listen er ikke læst helt, så ingen cirkulærer markeres som forsvundne")
                kilder.remove(k)
        else:
            docs = KILDER[k](h)
        docs = fjern_dubletter(docs)
        log.info("%s: %d dokumenter fundet", k, len(docs))
        if not docs:
            log.error("%s: intet fundet. Har siden ændret sig?", k)
            if k in kilder:
                kilder.remove(k)   # markér ikke alt som forsvundet
            continue
        for i, d in enumerate(docs, 1):
            fundne.add(d.nøgle)
            if tørkørsel:
                print(f"{d.område};{d.type};{d.nøgle};{d.runde};{d.titel};{d.url}")
                continue
            if d.kilde == "medst" and indeks.get(d.nøgle, {}).get("versioner"):
                indeks[d.nøgle].update(type="Cirkulære", set_senest=nu())
                continue   # et cirkulære ændres ikke; en ny version får et nyt nummer
            hent_og_gem(h, lager, d, indeks, ændringer)
            if i % 25 == 0:
                gem_indeks(lager, indeks)   # så et afbrudt run ikke mister det hele

    if not tørkørsel:
        genfundne = marker_forsvundne(indeks, fundne, kilder, ændringer)
        gem_indeks(lager, indeks)
        lager.skriv("status.json", json.dumps(status, ensure_ascii=False).encode("utf-8"), "application/json")
        log_ændring(lager, ændringer, genfundne)
        skriv_katalog(lager, indeks)
        log.info("Færdig. %d ændringer. Arkiv: %s", len(ændringer), lager.beskrivelse())
    return 0


if __name__ == "__main__":
    sys.exit(main())
