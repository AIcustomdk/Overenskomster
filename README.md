# Hente-script til overenskomster

Scriptet henter overenskomster fra KL, Medarbejder- og Kompetencestyrelsen og en række private kilder. Det gemmer hver version som PDF og fører en liste over, hvad der er nyt eller ændret.

## Første gang (Windows)

1. Installér Python 3.11 eller nyere fra python.org, og installér Git for Windows (`winget install --id Git.Git -e`).
2. Læg mappen `hente-script` i fx `Dokumenter\overenskomster`.
3. Åbn PowerShell i mappen og kør:

```powershell
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python hent_overenskomster.py --tørkørsel --kun kl   # 'python' virker, når .venv er aktiveret
```

Tørkørslen viser, hvad scriptet finder, uden at hente PDF'er. Når den ser rigtig ud, kører du det for alvor:

```powershell
python hent_overenskomster.py
```

Første kørsel tager 15 til 30 minutter, fordi scriptet holder 2 sekunders pause mellem hvert kald til samme hjemmeside.

## Hvad der kommer ud

Alt ligger i mappen `arkiv`:

| Fil | Indhold |
|---|---|
| `katalog.csv` | Alle dokumenter med nummer, runde, antal versioner og seneste fil. Kan åbnes i Excel |
| `aendringer.csv` | Log over nye, ændrede og forsvundne dokumenter |
| `pdf\...` | Én mappe pr. overenskomst med alle versioner. Filnavnet er datoen og et fingeraftryk af filen |
| `indeks.json` | Scriptets egen database |
| `log.txt` | Kørselslog |

## Kør hver nat

Åbn Opgavestyring (Task Scheduler), vælg "Opret grundlæggende opgave" og vælg dagligt kl. 03.00. Som handling vælger du "Start et program" med disse værdier:

- Program: `C:\Users\<dig>\Documents\overenskomster\hente-script\.venv\Scripts\python.exe`
- Argumenter: `hent_overenskomster.py`
- Start i: `C:\Users\<dig>\Documents\overenskomster\hente-script`

Scriptet spørger kilderne, om filen er ændret, før det henter den. Kørslerne efter den første går derfor hurtigt.

## Bevidste valg

- **Scriptet giver sig til kende** som "AIcustom-overenskomstarkiv" og overholder robots.txt.
- **DI og Dansk Erhverv er spærret** i koden (`SPÆRREDE_DOMÆNER`), indtil de har givet tilladelse.
- **Fast nøgle pr. overenskomst:** KL bruger nummeret (fx `kl:60.01`), så OK24- og OK26-versionen af samme overenskomst havner samme sted. Staten bruger cirkulærenummeret, og scriptet noterer, hvilket nummer et cirkulære erstatter.
- **Kilden giver ingen resultater:** Hvis en kilde pludselig ikke giver noget, markeres dokumenterne ikke som forsvundne. Det sker typisk, fordi hjemmesiden er lavet om. Tjek `log.txt`.

## Mangler i denne version

- **OK-portalen (regioner):** Kræver en browser (Playwright). Det kommer i næste version, eller når Danske Regioner har svaret på mailen.
- **Medst' organisationsaftaler under OAO, CO10, AC og LC:** De fleste er dækket af cirkulærerne.
- **Tekstudtræk og sammenligning mellem versioner:** Det er trin 2 i planen.
