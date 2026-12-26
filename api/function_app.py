"""Spørge-API til overenskomster.aicustom.dk (Azure Functions, Python v2).

POST /api/spoerg    {"id": "kl:60.01", "spoergsmaal": "...", "tidligere": [{"spoergsmaal", "svar"}]}
POST /api/find      {"beskrivelse": "SOSU-assistent i en kommune"}
POST /api/feedback  {"svar_id": "...", "vurdering": "op" | "ned", "kommentar": "..."}
GET  /api/status    -> hvor mange gratis spørgsmål der er tilbage i dag

Indstillinger (Application settings):
  ANTHROPIC_API_KEY       nøglen fra console.anthropic.com
  LAGER_URL               https://stoverenskomster.blob.core.windows.net (blob + tabeller, managed identity)
  MODEL                   standard claude-haiku-5-5
  FIND_MODEL              standard claude-haiku-5-5
  GRATIS_PR_DAG           standard 2
  LOFT_PR_DAG             standard 500 (alle brugere tilsammen)
  FIND_LOFT_PR_DAG        standard 500 (alle brugere tilsammen i "Find din overenskomst")
  HASH_SALT               tilfældig tekst; bruges til at gøre IP-adresser uigenkendelige
  TEST_NOEGLE             sættes kun midlertidigt af test-workflowet: kald med headeren
                          X-Test-Noegle springer brugerloftet over og må vælge model
"""
from __future__ import annotations

import bisect
import hashlib
import json
import logging
import os
import time
import uuid
from datetime import datetime, timedelta, timezone

import anthropic
import azure.functions as func
from azure.core import MatchConditions
from azure.core.exceptions import ResourceExistsError, ResourceModifiedError, ResourceNotFoundError
from azure.data.tables import TableServiceClient, UpdateMode
from azure.identity import DefaultAzureCredential
from azure.storage.blob import BlobServiceClient

app = func.FunctionApp(http_auth_level=func.AuthLevel.ANONYMOUS)
log = logging.getLogger("spoerg")

MODEL = os.environ.get("MODEL", "claude-haiku-5-5")
FIND_MODEL = os.environ.get("FIND_MODEL", "claude-haiku-5-5")
GRATIS_PR_DAG = int(os.environ.get("GRATIS_PR_DAG", "2"))
FIND_PR_DAG = int(os.environ.get("FIND_PR_DAG", "10"))
LOFT_PR_DAG = int(os.environ.get("LOFT_PR_DAG", "500"))
FIND_LOFT_PR_DAG = int(os.environ.get("FIND_LOFT_PR_DAG", "500"))
TEST_MODELLER = {"claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"}
MAKS_SPØRGSMÅL = 1000          # tegn
MAKS_TIDLIGERE = 3              # opfølgende spørgsmål i samme samtale
MAKS_DOKUMENT = 800_000         # tegn (ca. 200.000 tokens) i alt pr. spørgsmål
MAKS_VALGTE = 10                # "Mine overenskomster": spørg i op til 10 ad gangen
GEM_DAGE = 90

SYSTEM = """Du hjælper med at slå op i danske overenskomster, aftaler og cirkulærer.

Regler:
- Svar kun ud fra det udleverede dokument. Brug ikke din egen viden om overenskomster, love eller praksis.
- Underbyg hver påstand med citater fra dokumentet.
- Står svaret ikke i dokumentet, så sig det klart: "Det kan jeg ikke finde i dette dokument." Foreslå gerne, hvor det kan stå (fx en rammeaftale eller lokalaftale, dokumentet selv henviser til), men gæt ikke.
- Henviser dokumentet til en anden aftale, så nævn den ved navn.
- Regn ikke løn eller tillæg ud for en bestemt person. Gengiv satser og regler, som de står, med angivelse af hvilket år/hvilken dato satsen gælder fra, hvis dokumentet siger det.
- Skriv på klart, kort dansk uden juridisk fagsprog, med mindre det står sådan i teksten. Brug korte afsnit.
- Nævn ikke sidetal; dem viser siden selv ud fra dine citater.
- Er dokumentet markeret som afløst eller fjernet, så start svaret med at sige det.

Nyere forlig:
- Det første dokument er det, brugeren har valgt. Følger der dokumenter med "Nyere forlig" i titlen, er det forlig fra en senere overenskomstrunde, som kan ændre det første dokument.
- Tjek altid forligene for det, der spørges om. Ændrer et forlig det, så skriv først, hvad der gælder nu ifølge forliget (med citat fra forliget), og derefter kort, hvad der stod i det oprindelige dokument (med citat). Det nyeste forlig går forud ved uenighed.
- Nævner forligene ikke emnet, så svar ud fra det første dokument og skriv i én sætning, at du ikke har fundet ændringer til emnet i de nyere forlig.
- Er der flere dokumenter med "Valgt overenskomst" i titlen, har brugeren valgt dem selv. Svar ud fra dem alle: sig for hver relevant overenskomst, hvad den siger (nævn den ved navn), og sig tydeligt, hvis de er forskellige. Spring dem over, der ikke handler om emnet, og nævn kort hvilke det var. Hvilken der gælder for en bestemt medarbejder, afhænger af ansættelsen; sig det, men gæt ikke.
- Er det første dokument fra en ældre runde (se "nyere_runde_findes" i dets kontekst), og følger der ingen forlig med, så skriv i én sætning, at en nyere overenskomstrunde kan have ændret satser og regler, og at brugeren bør tjekke det hos kilden."""

FIND_SYSTEM = """Du hjælper med at finde den overenskomst, der sandsynligvis gælder for en stilling.
Du får en liste over gældende dokumenter (id, område, nummer, titel) og en beskrivelse fra brugeren.
Vælg højst 3 dokumenter fra listen, der bedst passer. Vælg kun id'er, der står i listen.
Forklar kort på dansk, hvorfor hvert dokument kan passe, og hvad der afgør, om det gælder
(fx om arbejdsgiveren er kommune, region, stat eller privat, og om virksomheden er medlem af en arbejdsgiverforening).
Passer intet, så returnér en tom liste og forklar hvorfor i 'bemaerkning'."""

FIND_SKEMA = {
    "type": "object",
    "properties": {
        "forslag": {"type": "array", "items": {
            "type": "object",
            "properties": {"id": {"type": "string"}, "begrundelse": {"type": "string"}},
            "required": ["id", "begrundelse"], "additionalProperties": False}},
        "bemaerkning": {"type": "string"},
    },
    "required": ["forslag", "bemaerkning"], "additionalProperties": False,
}

# ------------------------------------------------------------------ forbindelser (genbruges mellem kald)

_cred = DefaultAzureCredential()
_lager_url = os.environ.get("LAGER_URL", "https://stoverenskomster.blob.core.windows.net")
_blob = BlobServiceClient(_lager_url, credential=_cred).get_container_client("arkiv")
_tabeller = TableServiceClient(_lager_url.replace(".blob.", ".table."), credential=_cred)
_claude = anthropic.Anthropic()
_cache: dict[str, tuple[float, object]] = {}


def _tabel(navn: str):
    t = _tabeller.get_table_client(navn)
    if navn not in _cache:
        try:
            _tabeller.create_table(navn)
        except ResourceExistsError:
            pass
        _cache[navn] = (time.time(), True)
    return t


def _læs_json(sti: str, levetid: int = 3600):
    """Læs JSON fra lageret med en cache i hukommelsen."""
    hit = _cache.get(sti)
    if hit and time.time() - hit[0] < levetid:
        return hit[1]
    try:
        data = json.loads(_blob.download_blob(sti).readall())
    except ResourceNotFoundError:
        data = None
    _cache[sti] = (time.time(), data)
    return data


def _katalog() -> dict[str, dict]:
    data = _læs_json("site/data.json") or {"dokumenter": []}
    return {d["id"]: d for d in data["dokumenter"]}


def _tekststi(nøgle: str) -> str:
    import re
    t = nøgle.replace(":", "-").lower()
    for a, b in (("æ", "ae"), ("ø", "oe"), ("å", "aa")):
        t = t.replace(a, b)
    return "tekst/" + re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:80] + ".json"


# ------------------------------------------------------------------ svar og loft

def _svar(data: dict | list, status: int = 200) -> func.HttpResponse:
    return func.HttpResponse(json.dumps(data, ensure_ascii=False), status_code=status,
                             mimetype="application/json", charset="utf-8")


def _fejl(besked: str, status: int = 400) -> func.HttpResponse:
    return _svar({"fejl": besked}, status)


def _dag() -> str:
    return datetime.now(timezone(timedelta(hours=1))).strftime("%Y-%m-%d")


def _bruger(req: func.HttpRequest) -> str:
    """Uigenkendelig nøgle for brugeren i dag: hash af IP + salt + dato. IP'en gemmes aldrig."""
    ip = (req.headers.get("X-Forwarded-For") or "").split(",")[0].split(":")[0].strip() or "ukendt"
    return hashlib.sha256(f"{os.environ.get('HASH_SALT', '')}|{ip}|{_dag()}".encode()).hexdigest()[:32]


def _tæl(række: str, felt: str, loft: int, kun_læs: bool = False) -> int | None:
    """Tæl ét op i dagens tæller. Returnerer antal tilbage efter optælling, eller None hvis loftet er nået."""
    t = _tabel("forbrug")
    for _ in range(5):
        try:
            e = t.get_entity(_dag(), række)
            brugt = int(e.get(felt, 0))
        except ResourceNotFoundError:
            e, brugt = None, 0
        if kun_læs:
            return max(loft - brugt, 0)
        if brugt >= loft:
            return None
        ny = {"PartitionKey": _dag(), "RowKey": række, **({k: v for k, v in e.items()} if e else {}), felt: brugt + 1}
        try:
            if e is None:
                t.create_entity(ny)
            else:
                t.update_entity(ny, mode=UpdateMode.REPLACE, etag=e.metadata["etag"],
                                match_condition=MatchConditions.IfNotModified)
            return loft - brugt - 1
        except (ResourceExistsError, ResourceModifiedError):
            continue   # en anden forespørgsel kom først; prøv igen
    return None


def _giv_tilbage(række: str, felt: str) -> None:
    """Træk en optælling tilbage, hvis Claude-kaldet fejlede, så brugeren ikke mister et spørgsmål."""
    t = _tabel("forbrug")
    try:
        e = t.get_entity(_dag(), række)
        e[felt] = max(int(e.get(felt, 0)) - 1, 0)
        t.update_entity(e, mode=UpdateMode.REPLACE)
    except Exception:
        log.exception("Kunne ikke give optælling tilbage")


def _er_test(req: func.HttpRequest) -> bool:
    import hmac
    nøgle = os.environ.get("TEST_NOEGLE", "")
    return len(nøgle) >= 32 and hmac.compare_digest(req.headers.get("X-Test-Noegle", ""), nøgle)


def _json_ind(req: func.HttpRequest) -> dict:
    try:
        d = req.get_json()
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


# ------------------------------------------------------------------ /api/spoerg

MAKS_FORLIG_TEGN = 400_000      # samlet tekst fra nyere forlig pr. spørgsmål


def _rundeår(runde: str | None) -> int:
    import re
    m = re.fullmatch(r"OK(\d\d)", runde or "")
    return (2000 + int(m.group(1)) if int(m.group(1)) < 50 else 1900 + int(m.group(1))) if m else 0


def _nyere_runde_findes(meta: dict) -> bool:
    år = _rundeår(meta.get("runde"))
    return bool(år) and any(d.get("kilde") == meta.get("kilde") and _rundeår(d.get("runde")) > år
                            for d in _katalog().values())


def _nyere_forlig(meta: dict) -> list[tuple[dict, dict]]:
    """Nyere forlig (fra data.json-feltet 'nyere') med tekst, inden for MAKS_FORLIG_TEGN."""
    katalog, ud, tegn = _katalog(), [], 0
    for nid in meta.get("nyere") or []:
        fm = katalog.get(nid)
        ft = _læs_json(_tekststi(nid), levetid=6 * 3600) if fm else None
        if not ft or not ft.get("sider") or ft.get("scannet"):
            continue
        if tegn + ft.get("tegn", 0) > MAKS_FORLIG_TEGN:
            continue
        tegn += ft.get("tegn", 0)
        ud.append((fm, ft))
    return ud


def _kort(meta: dict) -> dict:
    return {"id": meta.get("id"), "titel": meta.get("titel"), "pdf": meta.get("pdf"), "runde": meta.get("runde")}


def _dokumentblok(meta: dict, tekst: dict, cache: bool = True, forlig: bool = False,
                  nyere_runde: bool = False, valgt: bool = False) -> tuple[dict, list[int]]:
    """Hele dokumentet som én tekstblok med citater slået til. Returnerer også, hvor hver side starter."""
    starter, dele, pos = [], [], 0
    for side in tekst["sider"]:
        starter.append(pos)
        dele.append(side)
        pos += len(side) + 2
    kontekst = {
        "område": meta.get("omraade"), "nummer": meta.get("nummer"), "runde": meta.get("runde"),
        "type": meta.get("type"), "kilde": meta.get("kilde"),
        "status": "gældende" if meta.get("gaeldende", True)
        else ("afløst af " + ", ".join(meta["afloest_af"]) if meta.get("afloest_af") else "fjernet hos kilden"),
    }
    if nyere_runde:
        kontekst["nyere_runde_findes"] = True
    titel = (meta.get("titel") or tekst.get("titel") or "")
    if forlig:
        titel = f"Nyere forlig ({meta.get('runde')}): {titel}"
    elif valgt:
        titel = f"Valgt overenskomst: {titel}"
    blok = {
        "type": "document",
        "source": {"type": "text", "media_type": "text/plain", "data": "\n\n".join(dele)},
        "title": titel[:250],
        "context": json.dumps(kontekst, ensure_ascii=False),
        "citations": {"enabled": True},
    }
    if cache:
        blok["cache_control"] = {"type": "ephemeral", "ttl": "1h"}
    return blok, starter


def _side(starter: list[int], tegn: int) -> int:
    return bisect.bisect_right(starter, tegn)   # 1-baseret sidetal


@app.route(route="spoerg", methods=["POST"])
def spoerg(req: func.HttpRequest) -> func.HttpResponse:
    ind = _json_ind(req)
    ids = ind.get("ids") if isinstance(ind.get("ids"), list) else [ind.get("id", "")]
    ids = list(dict.fromkeys(str(i) for i in ids if i))
    if not ids or len(ids) > MAKS_VALGTE:
        return _fejl(f"Vælg mellem 1 og {MAKS_VALGTE} overenskomster.")
    nøgle = ids[0]
    spm = str(ind.get("spoergsmaal", "")).strip()
    if not spm or len(spm) > MAKS_SPØRGSMÅL:
        return _fejl(f"Skriv et spørgsmål på højst {MAKS_SPØRGSMÅL} tegn.")
    valgte, tegn = [], 0
    for i in ids:
        meta = _katalog().get(i)
        tekst = _læs_json(_tekststi(i), levetid=6 * 3600) if meta else None
        navn = (meta or {}).get("titel") or i
        if not meta or not tekst or not tekst.get("sider"):
            return _fejl(f"Der er ikke tekst til {navn} endnu.", 404)
        if tekst.get("scannet"):
            return _fejl(f"{navn} er en scannet PDF uden tekst, så AI'en kan ikke læse den.", 422)
        tegn += tekst.get("tegn", 0)
        valgte.append((meta, tekst))
    if tegn > MAKS_DOKUMENT:
        return _fejl("Dokumentet er for stort til at spørge i endnu." if len(ids) == 1
                     else "De valgte overenskomster er tilsammen for store. Vælg færre ad gangen.", 422)
    meta = valgte[0][0]

    test = _er_test(req)
    model = ind.get("model") if test and ind.get("model") in TEST_MODELLER else MODEL
    bruger = "_test" if test else _bruger(req)
    if _tæl("_i_alt", "spoerg", LOFT_PR_DAG) is None:
        return _fejl("Der er stillet mange spørgsmål i dag. Prøv igen i morgen.", 429)
    tilbage = _tæl(bruger, "spoerg", 10_000 if test else GRATIS_PR_DAG)
    if tilbage is None:
        _giv_tilbage("_i_alt", "spoerg")
        return _fejl(f"Du har brugt dine {GRATIS_PR_DAG} gratis spørgsmål i dag. Prøv igen i morgen.", 429)

    # Valgte dokumenter først, derefter nyere forlig til dem (uden dubletter), så længe der er plads.
    flere = len(valgte) > 1
    forlig, sete = [], set(ids)
    for m, _ in valgte:
        for fm, ft in _nyere_forlig(m):
            if fm["id"] not in sete and tegn + ft.get("tegn", 0) <= MAKS_DOKUMENT:
                sete.add(fm["id"])
                tegn += ft.get("tegn", 0)
                forlig.append((fm, ft))
    alle = [(m, t, False) for m, t in valgte] + [(fm, ft, True) for fm, ft in forlig]
    kilder_meta, alle_starter, blokke = [], [], []
    for i, (m, t, er_forlig) in enumerate(alle):
        b, st = _dokumentblok(m, t, cache=i == len(alle) - 1, forlig=er_forlig, valgt=flere and not er_forlig,
                              nyere_runde=not er_forlig and not m.get("nyere") and _nyere_runde_findes(m))
        blokke.append(b)
        kilder_meta.append(m)
        alle_starter.append(st)
    beskeder: list[dict] = []
    tidligere = [t for t in (ind.get("tidligere") or []) if isinstance(t, dict)][-MAKS_TIDLIGERE:]
    for i, t in enumerate(tidligere):
        indhold = [{"type": "text", "text": str(t.get("spoergsmaal", ""))[:MAKS_SPØRGSMÅL]}]
        beskeder += [{"role": "user", "content": (blokke if i == 0 else []) + indhold},
                     {"role": "assistant", "content": str(t.get("svar", ""))[:4000] or "-"}]
    beskeder.append({"role": "user", "content": ([] if tidligere else blokke) + [{"type": "text", "text": spm}]})

    try:
        r = _claude.messages.create(model=model, max_tokens=4000, system=SYSTEM, messages=beskeder)
    except anthropic.APIError:
        log.exception("Claude-kald fejlede")
        _giv_tilbage(bruger, "spoerg")
        _giv_tilbage("_i_alt", "spoerg")
        return _fejl("AI'en svarede ikke. Prøv igen om lidt; spørgsmålet er ikke trukket fra.", 502)
    if r.stop_reason == "refusal":
        return _fejl("AI'en ville ikke svare på det spørgsmål.", 422)

    dele = []
    for b in r.content:
        if b.type != "text":
            continue
        kilder = []
        for c in b.citations or []:
            if c.type == "char_location":
                di = getattr(c, "document_index", 0) or 0
                di = di if 0 <= di < len(kilder_meta) else 0
                km = kilder_meta[di]
                kilder.append({"citat": c.cited_text.strip(), "side": _side(alle_starter[di], c.start_char_index),
                               "id": km.get("id"), "pdf": km.get("pdf"), "runde": km.get("runde"),
                               "forlig": di > 0})
        dele.append({"tekst": b.text, "kilder": kilder})

    svar_id = uuid.uuid4().hex
    try:
        _tabel("spoergsmaal").create_entity({
            "PartitionKey": _dag(), "RowKey": svar_id, "dokument": ",".join(ids)[:1000], "spoergsmaal": spm,
            "svar": "".join(d["tekst"] for d in dele)[:30000], "model": r.model,
            "tokens_ind": r.usage.input_tokens, "tokens_cache": r.usage.cache_read_input_tokens or 0,
            "tokens_ud": r.usage.output_tokens,
        })
    except Exception:
        log.exception("Kunne ikke gemme spørgsmål")

    if test:
        tilbage = GRATIS_PR_DAG
    return _svar({
        "svar_id": svar_id, "dele": dele, "tilbage": tilbage, "model": r.model,
        "tokens": {"ind": r.usage.input_tokens, "cache_skriv": r.usage.cache_creation_input_tokens or 0,
                   "cache_laes": r.usage.cache_read_input_tokens or 0, "ud": r.usage.output_tokens},
        "dokument": {"id": nøgle, "titel": meta.get("titel"), "pdf": meta.get("pdf"),
                     "gaeldende": meta.get("gaeldende", True), "afloest_af": meta.get("afloest_af", [])},
        "nyere_forlig": [_kort(fm) for fm, _ in forlig],
        "dokumenter": [_kort(m) for m, _ in valgte],
    })


# ------------------------------------------------------------------ /api/find

@app.route(route="find", methods=["POST"])
def find(req: func.HttpRequest) -> func.HttpResponse:
    beskrivelse = str(_json_ind(req).get("beskrivelse", "")).strip()
    if not beskrivelse or len(beskrivelse) > 500:
        return _fejl("Beskriv stilling og arbejdsplads på højst 500 tegn.")
    bruger = _bruger(req)
    if _tæl("_i_alt", "find", FIND_LOFT_PR_DAG) is None:
        return _fejl("Der er lavet mange søgninger i dag. Prøv igen i morgen.", 429)
    if _tæl(bruger, "find", FIND_PR_DAG) is None:
        _giv_tilbage("_i_alt", "find")
        return _fejl("Du har brugt dagens søgninger. Prøv igen i morgen.", 429)
    katalog = _katalog()
    liste = "\n".join(f"{d['id']} | {d['omraade']} | {d.get('nummer', '')} | {d['titel']}"
                      for d in katalog.values() if d.get("gaeldende", True) and d.get("type") != "Vejledning")
    try:
        r = _claude.messages.create(
            model=FIND_MODEL, max_tokens=2000,
            system=[{"type": "text", "text": FIND_SYSTEM},
                    {"type": "text", "text": "Gældende dokumenter:\n" + liste, "cache_control": {"type": "ephemeral", "ttl": "1h"}}],
            messages=[{"role": "user", "content": beskrivelse}],
            output_config={"format": {"type": "json_schema", "schema": FIND_SKEMA}},
        )
        data = json.loads(next(b.text for b in r.content if b.type == "text"))
    except (anthropic.APIError, StopIteration, ValueError) as fejl:
        log.exception("Find fejlede")
        if isinstance(fejl, anthropic.APIError):   # intet svar fra Claude, så søgningen tæller ikke med
            _giv_tilbage(bruger, "find")
            _giv_tilbage("_i_alt", "find")
        return _fejl("Søgningen virkede ikke lige nu. Prøv igen om lidt.", 502)
    forslag = [{**katalog[f["id"]], "begrundelse": f["begrundelse"]} for f in data["forslag"] if f["id"] in katalog][:3]
    return _svar({"forslag": forslag, "bemaerkning": data.get("bemaerkning", "")})


# ------------------------------------------------------------------ /api/feedback og /api/status

@app.route(route="feedback", methods=["POST"])
def feedback(req: func.HttpRequest) -> func.HttpResponse:
    ind = _json_ind(req)
    svar_id, vurdering = str(ind.get("svar_id", "")), ind.get("vurdering")
    if vurdering not in ("op", "ned") or len(svar_id) != 32:
        return _fejl("Ugyldig vurdering.")
    t = _tabel("spoergsmaal")
    for dag in (_dag(), (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")):
        try:
            e = t.get_entity(dag, svar_id)
        except ResourceNotFoundError:
            continue
        e["vurdering"] = vurdering
        e["kommentar"] = str(ind.get("kommentar", ""))[:1000]
        t.update_entity(e, mode=UpdateMode.MERGE)
        return _svar({"ok": True})
    return _fejl("Svaret findes ikke.", 404)


@app.route(route="status", methods=["GET"])
def status(req: func.HttpRequest) -> func.HttpResponse:
    return _svar({"tilbage": _tæl(_bruger(req), "spoerg", GRATIS_PR_DAG, kun_læs=True), "gratis_pr_dag": GRATIS_PR_DAG})


# ------------------------------------------------------------------ forhåndsvisning

_SIDE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "side.html")


@app.route(route="side", methods=["GET"])
def side(req: func.HttpRequest) -> func.HttpResponse:
    """Forhåndsvisning af hjemmesiden på samme vært som API'et (ingen CORS).
    side.html kopieres fra site/index.html ved udrulning. Siden henter
    data.json relativt, dvs. /api/data.json nedenfor."""
    try:
        with open(_SIDE, "rb") as f:
            html = f.read()
    except FileNotFoundError:
        return _fejl("Siden er ikke udrullet.", 404)
    return func.HttpResponse(html, mimetype="text/html", charset="utf-8",
                             headers={"Cache-Control": "no-cache", "X-Robots-Tag": "noindex"})


@app.route(route="data.json", methods=["GET"])
def sitedata(req: func.HttpRequest) -> func.HttpResponse:
    data = _læs_json("site/data.json", 600)
    if data is None:
        return _fejl("Data findes ikke endnu.", 404)
    return _svar(data)


# ------------------------------------------------------------------ oprydning hver nat

@app.timer_trigger(schedule="0 30 3 * * *", arg_name="timer", run_on_startup=False)
def ryd_op(timer: func.TimerRequest) -> None:
    """Slet spørgsmål ældre end GEM_DAGE og forbrugstællere ældre end 2 dage."""
    grænse = (datetime.now(timezone.utc) - timedelta(days=GEM_DAGE)).strftime("%Y-%m-%d")
    for navn, før in (("spoergsmaal", grænse), ("forbrug", (datetime.now(timezone.utc) - timedelta(days=2)).strftime("%Y-%m-%d"))):
        t = _tabel(navn)
        for e in t.query_entities(f"PartitionKey lt '{før}'", select=["PartitionKey", "RowKey"]):
            t.delete_entity(e["PartitionKey"], e["RowKey"])
