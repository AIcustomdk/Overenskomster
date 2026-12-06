"""Kører testspørgsmålene mod spørge-API'et og gemmer svar, citater, sidetal og forbrug.

Brug: TEST_NOEGLE=... python tests/koer_test.py --modeller claude-haiku-5-5 claude-sonnet-5-5 --ud resultater
"""
import argparse
import json
import os
import time
from pathlib import Path

import requests

API = os.environ.get("OK_API", "https://func-overenskomster.azurewebsites.net/api")
PRIS = {"claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01), "claude-sonnet-5-5": (2, 10, 2.5, 0.10),
        "claude-opus-5-5": (4, 20, 5, 0.20)}   # USD pr. mio.: ind, ud, cache-skriv (5 min), cache-læs
KR_PR_USD = 6.5


def pris_kr(model: str, t: dict) -> float:
    navn = next((m for m in PRIS if model.startswith(m)), None)
    if not navn:
        return 0.0
    ind, ud, skriv, læs = PRIS[navn]
    usd = (t["ind"] * ind + t["ud"] * ud + t["cache_skriv"] * skriv * 1.6 + t["cache_laes"] * læs) / 1e6  # 1-times cache koster 2x i stedet for 1,25x
    return round(usd * KR_PR_USD, 3)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--modeller", nargs="+", default=["claude-haiku-5-5"])
    ap.add_argument("--ud", default="resultater")
    a = ap.parse_args()
    spm = json.loads((Path(__file__).parent / "testspoergsmaal.json").read_text(encoding="utf-8"))
    ud = Path(a.ud)
    ud.mkdir(parents=True, exist_ok=True)
    alle = []
    for model in a.modeller:
        for i, s in enumerate(spm, 1):
            t0 = time.time()
            r = requests.post(f"{API}/spoerg", json={**s, "model": model},
                              headers={"X-Test-Noegle": os.environ["TEST_NOEGLE"]}, timeout=240)
            sek = round(time.time() - t0, 1)
            d = r.json() if r.headers.get("content-type", "").startswith("application/json") else {"fejl": r.text[:300]}
            rad = {"nr": i, "model": model, **s, "status": r.status_code, "sekunder": sek}
            if r.ok:
                rad.update(svar="".join(p["tekst"] for p in d["dele"]),
                           kilder=[k for p in d["dele"] for k in p["kilder"]],
                           tokens=d["tokens"], kr=pris_kr(d["model"], d["tokens"]))
            else:
                rad["fejl"] = d.get("fejl")
            alle.append(rad)
            print(f"{model} {i:2} {r.status_code} {sek:5}s {rad.get('kr', '')} kr  {s['spoergsmaal'][:60]}", flush=True)
    (ud / "resultater.json").write_text(json.dumps(alle, ensure_ascii=False, indent=1), encoding="utf-8")
    linjer = ["| Model | Svar ok | Med kilde | Snit sek | Snit kr | Maks kr |", "|---|---|---|---|---|---|"]
    for model in a.modeller:
        m = [x for x in alle if x["model"] == model]
        ok = [x for x in m if x["status"] == 200]
        if ok:
            linjer.append(f"| {model} | {len(ok)}/{len(m)} | {sum(1 for x in ok if x['kilder'])} | "
                          f"{sum(x['sekunder'] for x in ok) / len(ok):.1f} | {sum(x['kr'] for x in ok) / len(ok):.3f} | {max(x['kr'] for x in ok):.3f} |")
    (ud / "oversigt.md").write_text("\n".join(linjer) + "\n", encoding="utf-8")
    print("\n".join(linjer))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
