"""
Henter danske overenskomster fra offentlige kilder og gemmer alle versioner.

Kilder i denne version:
  - KL (kommuner): alle PDF'er på KL's overenskomstsider
  - Medarbejder- og Kompetencestyrelsen (stat): alle cirkulærer med PDF
  - Private: faste PDF-links + TEKNIQ's overenskomstsider

Ikke med (se README): OK-portalen (regioner), DI og Dansk Erhverv.

Kør:  python hent_overenskomster.py            (alle kilder)
      python hent_overenskomster.py --kun kl   (kun én kilde: kl, medst, privat)
      python hent_overenskomster.py --tørkørsel (find dokumenter, men hent ikke PDF'er)
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import logging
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
MEDST_MAKS_SIDER = 40

TEKNIQ_LISTE = "https://www.tekniq.dk/dit-personale/overenskomster-og-lokalaftaler/se-alle-overenskomster/"

# Private overenskomster, der ligger som faste PDF-links (udvides løbende)
PRIVATE_PDF = [
    ("HORESTA", "HORESTA-HK overenskomst 2025-2028", "https://www.horesta.dk/media/qf1dopbc/horesta_hk_overenskomst_2025-2028_samlet_final.pdf"),
    ("HORESTA", "Konceptoverenskomst 2025-2028", "https://www.horesta.dk/media/ebibawfl/konceptoverenskomst-2025-2028-final-samlet.pdf"),
    ("HORESTA", "Elevoverenskomsten 2025-2028", "https://horesta.dk/media/kz0bsou2/2025-2028-elevoverenskomsten_final.pdf"),
    ("HORESTA", "Caféoverenskomst 2025-2028", "https://www.horesta.dk/media/tzln4j2g/cafeoverenskomst-2025-2028_final_samlet.pdf"),
    ("Finans Danmark", "Standardoverenskomsten for finanssektoren (STOK) 2025-2028", "https://arbejdsgiver.finansdanmark.dk/system/files/documents/2025-05/Stok_2025-2028.pdf"),
    ("3F", "Bygningsoverenskomsten 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/byggegruppen/overenskomster/bygningsoverenskomsten-2025-2028_002.pdf"),
    ("3F", "Gulvoverenskomsten 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/byggegruppen/overenskomster/gulvoverenskomsten-2025-2028.pdf"),
    ("3F", "Industri- og VVS-overenskomsten 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/industrigruppen/overenskomster/industri--og-vvs-overenskomsten-2025-2028.pdf"),
    ("3F", "Industriens Funktionæroverenskomst", "https://www.3f.dk/-/media/files/artikler/overenskomst/industrigruppen/overenskomster/industriens-funktionaeroverenskomst.pdf"),
    ("3F", "Industriens organisationsaftaler", "https://www.3f.dk/-/media/files/artikler/overenskomst/industrigruppen/overenskomster/industriens_organisationsaftaler.pdf"),
    ("3F", "Skadeserviceoverenskomsten (3F og DI) 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/privat-service/overenskomster/skadeserviceoverenskomsten-mellem-3f-og-di-2025-2028.pdf"),
    ("3F", "Restaurantoverenskomst, fastløn (DE) 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/privat-service/overenskomster/restaurantoverenskomst-fastloen-de-2025-2028.pdf"),
    ("3F", "Kantineoverenskomst 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/privat-service/overenskomster/kantineoverenskomst---2025-2028.pdf"),
    ("3F", "Cafeterieroverenskomst 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/privat-service/overenskomster/cafeterier-overenskomst-2025-28.pdf"),
    ("3F", "DE-overenskomst for Netto 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/transportgruppen/dea---overenskomst-for-netto-2025-2028.pdf"),
    ("Blik & Rør", "Industri- og VVS-overenskomsten 2025-2028", "https://blikroer.dk/sites/default/files/2026-06/Endelig%20Industri-%20og%20VVS%20overenskomst%202025-2028_1.pdf"),
    ("Dansk Journalistforbund", "Industriens Overenskomst 2025-2028", "https://www.djf.dk/wp-content/uploads/2025/06/industriens_OK_1025-28.pdf"),
    ("Coop", "Butiksoverenskomsten 2025-2028", "https://coop.dk/media/0jadsbh0/butiksoverenskomsten-2025-2028.pdf"),
    ("Coop", "Coop håndværkeroverenskomst 2025", "https://coop.dk/media/1vfejysa/coop-haandvaerkeroverenskomst-2025.pdf"),
    ("3F", "Industrioverenskomsten (byggeri) 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/byggegruppen/overenskomster/industrioverenskomsten-2025-2028_001.pdf"),
    ("3F", "SKANOL transport- og logistikoverenskomst 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/transportgruppen/skanol---transport--og-logistikoverenskomst-2025-2028.pdf"),
    ("3F", "DIO II overenskomst for Hjem-IS 2025-2028", "https://www.3f.dk/-/media/files/artikler/overenskomst/transportgruppen/dio-ii-overenskomst-for-hjem-is-2025-2028.pdf"),
    ("Blik & Rør", "Særoverenskomst VVS-området 2025-2028", "https://blikroer.dk/sites/default/files/2026-06/S%C3%A6roverenskomst%20VVS-omr%C3%A5det%202025%20-%202028.pdf"),
    ("HORESTA", "Hoteloverenskomst, fastløn 2025-2028", "https://shop.horesta.dk/media/l0rn3zju/hoteloverenskomst-fastloen-2025-2028_final_samlet-20-05-25.pdf"),
    ("DM", "Arkitektoverenskomsten 2025-2028", "https://dm.dk/media/l3nch4oe/arkitektoverenskomsten-2025-2028.pdf"),
]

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
        return rp is None or rp.can_fetch(USER_AGENT, url)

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
            docs[nøgle] = Dokument("kl", nøgle, titel, url, "Kommune", gruppe, nr, runde, side)
        log.info("KL %s: %d dokumenter", side.rsplit("/", 1)[-1], len(docs) - docs_før)
    return list(docs.values())


MEDST_NR = re.compile(r"/(\d{3}-\d{2})-")
MEDST_ERSTATTER = re.compile(r"(?:afløser|erstatter|ophæver)[^.]{0,200}?(\d{3}-\d{2})", re.I)


def find_medst(h: Henter, maks_sider: int = MEDST_MAKS_SIDER) -> list[Dokument]:
    cirkulærer: dict[str, tuple[str, str]] = {}
    for n in range(1, maks_sider + 1):
        soup = h.html(f"{MEDST_LISTE}?pageNumber={n}")
        if soup is None:
            break
        nye = 0
        links = soup.select("a[href*='/cirkulaerer/20']")
        for a in links:
            url = urljoin(MEDST_LISTE, a["href"])
            m = MEDST_NR.search(url)
            if m and m.group(1) not in cirkulærer:
                cirkulærer[m.group(1)] = (url, a.get_text(" ", strip=True))
                nye += 1
        log.info("Medst side %d: %d nye cirkulærer", n, nye)
        if not links:   # Medst' sideopdeling er ustabil, så stop først når en side er tom
            break

    docs = []
    for nr, (side, titel) in sorted(cirkulærer.items()):
        soup = h.html(side)
        if soup is None:
            continue
        pdf = next((urljoin(side, a["href"]) for a in soup.select("a[href]") if a["href"].lower().split("?")[0].endswith(".pdf")), None)
        if not pdf:
            log.warning("Ingen PDF på %s", side)
            continue
        tekst = soup.get_text(" ", strip=True)
        erstatter = sorted({x for x in MEDST_ERSTATTER.findall(tekst) if x != nr})
        år = "20" + nr[-2:]
        docs.append(Dokument("medst", f"medst:{nr}", titel or nr, rens_url(pdf), "Stat",
                             "Cirkulære", nr, år, side, {"erstatter": erstatter}))
    return docs


def find_privat(h: Henter) -> list[Dokument]:
    docs = [Dokument("privat", f"privat:{slug(org)}:{slug(t)}", t, u, "Privat", org)
            for org, t, u in PRIVATE_PDF]
    soup = h.html(TEKNIQ_LISTE)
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
                                         rens_url(urljoin(side, a["href"])), "Privat", "TEKNIQ", side=side))
    return docs


KILDER = {"kl": find_kl, "medst": find_medst, "privat": find_privat}


# ---------------------------------------------------------------- arkiv

def nu() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def læs_indeks() -> dict:
    f = ARKIV / "indeks.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def gem_indeks(indeks: dict) -> None:
    f = ARKIV / "indeks.json"
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(indeks, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(f)


def log_ændring(rækker: list[list[str]]) -> None:
    if not rækker:
        return
    f = ARKIV / "aendringer.csv"
    ny = not f.exists()
    with f.open("a", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh, delimiter=";")
        if ny:
            w.writerow(["Tidspunkt", "Hændelse", "Nøgle", "Område", "Titel", "URL"])
        w.writerows(rækker)


def hent_og_gem(h: Henter, d: Dokument, indeks: dict, ændringer: list) -> None:
    post = indeks.setdefault(d.nøgle, {"versioner": []})
    sidste = post["versioner"][-1] if post["versioner"] else None

    headers = {}
    if sidste and sidste.get("url") == d.url:
        if sidste.get("etag"):
            headers["If-None-Match"] = sidste["etag"]
        if sidste.get("last_modified"):
            headers["If-Modified-Since"] = sidste["last_modified"]

    r = h.get(d.url, headers)
    if r is None:
        return
    post.update(titel=d.titel, område=d.område, gruppe=d.gruppe, nummer=d.nummer,
                runde=d.runde, kilde=d.kilde, side=d.side, set_senest=nu(), ekstra=d.ekstra)
    if r.status_code == 304:
        return
    if not r.content.startswith(b"%PDF"):
        log.warning("Ikke en PDF: %s", d.url)
        return

    sha = hashlib.sha256(r.content).hexdigest()
    if sidste and sidste["sha256"] == sha:
        sidste.update(url=d.url, etag=r.headers.get("ETag"), last_modified=r.headers.get("Last-Modified"))
        return

    mappe = ARKIV / "pdf" / slug(d.nøgle.replace(":", "-"))
    mappe.mkdir(parents=True, exist_ok=True)
    fil = mappe / f"{datetime.now():%Y-%m-%d}_{sha[:10]}.pdf"
    fil.write_bytes(r.content)
    post["versioner"].append({
        "sha256": sha, "fil": str(fil.relative_to(ARKIV)), "url": d.url, "hentet": nu(),
        "etag": r.headers.get("ETag"), "last_modified": r.headers.get("Last-Modified"),
        "runde": d.runde, "titel": d.titel,
    })
    hændelse = "Ny" if sidste is None else "Ændret"
    ændringer.append([nu(), hændelse, d.nøgle, d.område, d.titel, d.url])
    log.info("%s: %s (%s)", hændelse, d.titel, d.nøgle)


def marker_forsvundne(indeks: dict, fundne: set[str], kilder: list[str], ændringer: list) -> None:
    for nøgle, post in indeks.items():
        if post.get("kilde") in kilder and nøgle not in fundne and not post.get("forsvundet"):
            post["forsvundet"] = nu()
            ændringer.append([nu(), "Forsvundet fra kilden", nøgle, post.get("område", ""), post.get("titel", ""), ""])
        elif nøgle in fundne and post.get("forsvundet"):
            post.pop("forsvundet")


def skriv_katalog(indeks: dict) -> None:
    with (ARKIV / "katalog.csv").open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(["Område", "Kilde", "Gruppe", "Nummer", "Runde", "Titel", "Versioner", "Seneste fil", "URL", "Forsvundet"])
        for nøgle, p in sorted(indeks.items()):
            v = p["versioner"][-1] if p["versioner"] else {}
            w.writerow([p.get("område"), p.get("kilde"), p.get("gruppe"), p.get("nummer"), p.get("runde"),
                        p.get("titel"), len(p["versioner"]), v.get("fil", ""), v.get("url", ""), p.get("forsvundet", "")])


# ---------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--kun", choices=sorted(KILDER), action="append", help="kun denne kilde (kan gentages)")
    ap.add_argument("--tørkørsel", action="store_true", help="find dokumenter, men hent ingen PDF'er")
    args = ap.parse_args()

    ARKIV.mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.StreamHandler(sys.stdout), logging.FileHandler(ARKIV / "log.txt", encoding="utf-8")],
    )
    kilder = args.kun or list(KILDER)
    h = Henter()
    indeks = læs_indeks()
    ændringer: list[list[str]] = []
    fundne: set[str] = set()

    for k in kilder:
        docs = KILDER[k](h)
        log.info("%s: %d dokumenter fundet", k, len(docs))
        if not docs:
            log.error("%s: intet fundet. Har siden ændret sig?", k)
            kilder = [x for x in kilder if x != k]   # markér ikke alt som forsvundet
            continue
        for d in docs:
            fundne.add(d.nøgle)
            if args.tørkørsel:
                print(f"{d.område};{d.nøgle};{d.runde};{d.titel};{d.url}")
            else:
                hent_og_gem(h, d, indeks, ændringer)
                gem_indeks(indeks)

    if not args.tørkørsel:
        marker_forsvundne(indeks, fundne, kilder, ændringer)
        gem_indeks(indeks)
        log_ændring(ændringer)
        skriv_katalog(indeks)
        log.info("Færdig. %d ændringer. Arkiv: %s", len(ændringer), ARKIV)
    return 0


if __name__ == "__main__":
    sys.exit(main())
