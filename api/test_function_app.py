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
    assert d["dele"][0]["kilder"] == [{"citat": "Der ydes et tillæg på 1.234 kr. pr. måned.", "side": 2}]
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
