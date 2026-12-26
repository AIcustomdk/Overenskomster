"""Tester spørge-API'et uden Azure og uden Claude: lager, tabeller og Claude erstattes af falske objekter.
Kør: cd api && python -m pytest -q
"""
import json
import os
from types import SimpleNamespace as NS

os.environ.setdefault("ANTHROPIC_API_KEY", "test")
import azure.functions as func
import pytest
from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError

import function_app as fa


class FalskTabel:
    def __init__(self):
        self.rækker = {}

    def get_entity(self, pk, rk):
        if (pk, rk) not in self.rækker:
            raise ResourceNotFoundError("mangler")
        e = dict(self.rækker[(pk, rk)])
        return _Entity(e)

    def create_entity(self, e):
        k = (e["PartitionKey"], e["RowKey"])
        if k in self.rækker:
            raise ResourceExistsError("findes")
        self.rækker[k] = dict(e)

    def update_entity(self, e, **kw):
        self.rækker[(e["PartitionKey"], e["RowKey"])] = dict(e)


class _Entity(dict):
    metadata = {"etag": "x"}


class FalskeTabeller:
    def __init__(self):
        self.t = {}

    def get_table_client(self, navn):
        return self.t.setdefault(navn, FalskTabel())

    def create_table(self, navn):
        raise ResourceExistsError("findes")


SIDER = ["§ 1. Område\nOverenskomsten gælder for dagplejere.", "§ 7. Tillæg\nDer ydes et tillæg på 1.234 kr. pr. måned."]
KATALOG = {"dokumenter": [{"id": "kl:66.01", "titel": "Overenskomst for dagplejere", "omraade": "Kommune",
                           "nummer": "66.01", "runde": "OK26", "pdf": "https://eks.dk/a.pdf", "gaeldende": True}]}


class FalskClaude:
    def __init__(self):
        self.kald = []
        self.messages = self

    def create(self, **kw):
        self.kald.append(kw)
        data = kw["messages"][0]["content"][0]["source"]["data"]
        start = data.index("Der ydes")
        cit = NS(type="char_location", cited_text="Der ydes et tillæg på 1.234 kr. pr. måned.", start_char_index=start)
        return NS(stop_reason="end_turn", model=kw["model"],
                  usage=NS(input_tokens=100, cache_read_input_tokens=0, cache_creation_input_tokens=0, output_tokens=20),
                  content=[NS(type="thinking"), NS(type="text", text="Tillægget er 1.234 kr. om måneden.", citations=[cit])])


@pytest.fixture(autouse=True)
def falsk(monkeypatch):
    fa._cache.clear()
    monkeypatch.setattr(fa, "_tabeller", FalskeTabeller())
    monkeypatch.setattr(fa, "_claude", FalskClaude())
    filer = {"site/data.json": KATALOG,
             "tekst/kl-66-01.json": {"sider": SIDER, "tegn": 80, "scannet": False, "titel": "x"}}
    monkeypatch.setattr(fa, "_læs_json", lambda sti, levetid=0: filer.get(sti))


def kald(f, krop, ip="1.2.3.4"):
    req = func.HttpRequest("POST", "/api/x", headers={"X-Forwarded-For": ip}, body=json.dumps(krop).encode())
    r = f.build().get_user_function()(req)
    return r.status_code, json.loads(r.get_body())


def test_svar_med_citat_og_sidetal():
    s, d = kald(fa.spoerg, {"id": "kl:66.01", "spoergsmaal": "Hvor stort er tillægget?"})
    assert s == 200
    k = d["dele"][0]["kilder"]
    assert len(k) == 1 and k[0]["citat"] == "Der ydes et tillæg på 1.234 kr. pr. måned." and k[0]["side"] == 2
    assert k[0]["pdf"] == "https://eks.dk/a.pdf" and k[0]["forlig"] is False
    assert d["tilbage"] == 1
    blok = fa._claude.kald[0]["messages"][0]["content"][0]
    assert blok["citations"] == {"enabled": True} and blok["cache_control"]["type"] == "ephemeral"


def test_to_gratis_pr_dag():
    for forventet in (200, 200, 429):
        s, _ = kald(fa.spoerg, {"id": "kl:66.01", "spoergsmaal": "Hej?"})
        assert s == forventet
    s, _ = kald(fa.spoerg, {"id": "kl:66.01", "spoergsmaal": "Hej?"}, ip="5.6.7.8")
    assert s == 200


def test_opfoelgning_holder_dokument_forrest():
    s, _ = kald(fa.spoerg, {"id": "kl:66.01", "spoergsmaal": "Og om året?",
                            "tidligere": [{"spoergsmaal": "Hvor stort?", "svar": "1.234 kr."}]})
    assert s == 200
    m = fa._claude.kald[0]["messages"]
    assert [x["role"] for x in m] == ["user", "assistant", "user"]
    assert m[0]["content"][0]["type"] == "document" and m[2]["content"][0]["type"] == "text"


def test_ukendt_dokument():
    s, _ = kald(fa.spoerg, {"id": "kl:99.99", "spoergsmaal": "Hej?"})
    assert s == 404


def test_sidetal():
    assert fa._side([0, 50, 120], 0) == 1
    assert fa._side([0, 50, 120], 50) == 2
    assert fa._side([0, 50, 120], 500) == 3


def test_testnoegle_springer_loft_over_og_vaelger_model(monkeypatch):
    monkeypatch.setenv("TEST_NOEGLE", "x" * 40)
    req = lambda: func.HttpRequest("POST", "/api/x", headers={"X-Test-Noegle": "x" * 40},
                                   body=json.dumps({"id": "kl:66.01", "spoergsmaal": "Hej?", "model": "claude-sonnet-5-5"}).encode())
    for _ in range(4):
        assert fa.spoerg.build().get_user_function()(req()).status_code == 200
    assert fa._claude.kald[-1]["model"] == "claude-sonnet-5-5"


def test_forkert_testnoegle_giver_ingen_fordele(monkeypatch):
    monkeypatch.setenv("TEST_NOEGLE", "x" * 40)
    s, _ = kald(fa.spoerg, {"id": "kl:66.01", "spoergsmaal": "Hej?", "model": "claude-opus-5-5"})
    assert s == 200 and fa._claude.kald[-1]["model"] == fa.MODEL


def hent(f):
    r = f.build().get_user_function()(func.HttpRequest("GET", "/api/x", body=b""))
    return r.status_code, r.get_body()


def test_forhaandsvisning_og_data(monkeypatch, tmp_path):
    html = tmp_path / "side.html"
    html.write_text("<!DOCTYPE html><p>hej</p>", encoding="utf-8")
    monkeypatch.setattr(fa, "_SIDE", str(html))
    s, b = hent(fa.side)
    assert s == 200 and b"hej" in b
    s, b = hent(fa.sitedata)
    assert s == 200 and json.loads(b) == KATALOG
    monkeypatch.setattr(fa, "_SIDE", str(tmp_path / "mangler.html"))
    assert hent(fa.side)[0] == 404


def test_nyere_forlig_sendes_med_og_citater_peger_paa_forliget(monkeypatch):
    gammel = {"id": "kl:41.21", "titel": "Overenskomst for rengøring", "kilde": "KL", "nummer": "41.21",
              "runde": "OK24", "pdf": "https://eks.dk/ok24.pdf", "gaeldende": True, "nyere": ["kl:forlig-x"]}
    forlig = {"id": "kl:forlig-x", "titel": "Forlig - Rengøring (41.21)", "kilde": "KL", "nummer": "",
              "runde": "OK26", "pdf": "https://eks.dk/forlig.pdf", "gaeldende": True}
    filer = {"site/data.json": {"dokumenter": [gammel, forlig]},
             "tekst/kl-41-21.json": {"sider": ["Gammel tekst."], "tegn": 20},
             "tekst/kl-forlig-x.json": {"sider": ["Forside", "Der ydes et tillæg på 1.234 kr. pr. måned."], "tegn": 60}}
    monkeypatch.setattr(fa, "_læs_json", lambda sti, levetid=0: filer.get(sti))

    class ForligClaude(FalskClaude):
        def create(self, **kw):
            self.kald.append(kw)
            data = kw["messages"][0]["content"][1]["source"]["data"]
            cit = NS(type="char_location", cited_text="Der ydes et tillæg på 1.234 kr. pr. måned.",
                     start_char_index=data.index("Der ydes"), document_index=1)
            return NS(stop_reason="end_turn", model=kw["model"],
                      usage=NS(input_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=0, output_tokens=1),
                      content=[NS(type="text", text="Efter OK26 er tillægget 1.234 kr.", citations=[cit])])

    monkeypatch.setattr(fa, "_claude", ForligClaude())
    s, d = kald(fa.spoerg, {"id": "kl:41.21", "spoergsmaal": "Hvad er tillægget?"})
    assert s == 200
    indhold = fa._claude.kald[0]["messages"][0]["content"]
    assert indhold[1]["title"].startswith("Nyere forlig (OK26)")
    assert "cache_control" not in indhold[0] and "cache_control" in indhold[1]
    k = d["dele"][0]["kilder"][0]
    assert k["side"] == 2 and k["pdf"] == "https://eks.dk/forlig.pdf" and k["forlig"] is True
    assert d["nyere_forlig"][0]["id"] == "kl:forlig-x"


def test_aeldre_runde_uden_forlig_faar_markering(monkeypatch):
    gammel = {"id": "kl:6.30.11", "titel": "Frederiksberg", "kilde": "KL", "nummer": "6.30.11", "runde": "OK24",
              "pdf": "p", "gaeldende": True}
    ny = {"id": "kl:30.12", "titel": "Ny", "kilde": "KL", "nummer": "30.12", "runde": "OK26", "pdf": "q", "gaeldende": True}
    filer = {"site/data.json": {"dokumenter": [gammel, ny]},
             "tekst/kl-6-30-11.json": {"sider": ["x", "Der ydes et tillæg på 1.234 kr. pr. måned."], "tegn": 50}}
    monkeypatch.setattr(fa, "_læs_json", lambda sti, levetid=0: filer.get(sti))
    s, d = kald(fa.spoerg, {"id": "kl:6.30.11", "spoergsmaal": "Tillæg?"})
    assert s == 200 and d["nyere_forlig"] == []
    blok = fa._claude.kald[0]["messages"][0]["content"][0]
    assert json.loads(blok["context"])["nyere_runde_findes"] is True and "cache_control" in blok


def test_spoerg_paa_tvaers_af_valgte(monkeypatch):
    a = {"id": "kl:66.01", "titel": "Dagplejere", "kilde": "KL", "runde": "OK26", "pdf": "a.pdf", "gaeldende": True}
    b = {"id": "kl:41.21", "titel": "Rengøring", "kilde": "KL", "runde": "OK26", "pdf": "b.pdf", "gaeldende": True}
    filer = {"site/data.json": {"dokumenter": [a, b]},
             "tekst/kl-66-01.json": {"sider": SIDER, "tegn": 80},
             "tekst/kl-41-21.json": {"sider": ["Rengøring."], "tegn": 10}}
    monkeypatch.setattr(fa, "_læs_json", lambda sti, levetid=0: filer.get(sti))
    s, d = kald(fa.spoerg, {"ids": ["kl:66.01", "kl:41.21"], "spoergsmaal": "Tillæg?"})
    assert s == 200
    indhold = fa._claude.kald[0]["messages"][0]["content"]
    assert [b["title"] for b in indhold[:2]] == ["Valgt overenskomst: Dagplejere", "Valgt overenskomst: Rengøring"]
    assert "cache_control" in indhold[1] and "cache_control" not in indhold[0]
    assert [x["id"] for x in d["dokumenter"]] == ["kl:66.01", "kl:41.21"]


def test_for_mange_valgte():
    s, d = kald(fa.spoerg, {"ids": [f"kl:{i}" for i in range(11)], "spoergsmaal": "x"})
    assert s == 400


class FindClaude(FalskClaude):
    def create(self, **kw):
        self.kald.append(kw)
        svar = json.dumps({"forslag": [{"id": "kl:66.01", "begrundelse": "Passer"}], "bemaerkning": ""})
        return NS(content=[NS(type="text", text=svar)])


def _find(ip="1.2.3.4"):
    return kald(fa.find, {"beskrivelse": "dagplejer i en kommune"}, ip=ip)


def test_find_samlet_loft_gaelder_paa_tvaers_af_adresser(monkeypatch):
    monkeypatch.setattr(fa, "_claude", FindClaude())
    monkeypatch.setattr(fa, "FIND_LOFT_PR_DAG", 2)
    assert [_find(f"10.0.0.{i}")[0] for i in range(4)] == [200, 200, 429, 429]
    assert len(fa._claude.kald) == 2


def test_find_brugerloft_bruger_ikke_af_det_samlede(monkeypatch):
    monkeypatch.setattr(fa, "_claude", FindClaude())
    monkeypatch.setattr(fa, "FIND_PR_DAG", 1)
    monkeypatch.setattr(fa, "FIND_LOFT_PR_DAG", 2)
    assert [_find()[0], _find()[0], _find("5.6.7.8")[0]] == [200, 429, 200]


def test_find_fejl_hos_claude_taeller_ikke(monkeypatch):
    class Nede(FalskClaude):
        def create(self, **kw):
            raise fa.anthropic.APIError("nede", request=None, body=None)
    monkeypatch.setattr(fa, "FIND_LOFT_PR_DAG", 1)
    monkeypatch.setattr(fa, "_claude", Nede())
    assert _find()[0] == 502
    monkeypatch.setattr(fa, "_claude", FindClaude())
    assert _find()[0] == 200
