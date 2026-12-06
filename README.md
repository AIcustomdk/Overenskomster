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

Første kørsel tager 1 til 2 timer (der er ca. 1.500 statslige cirkulærer), fordi scriptet holder 2 sekunders pause mellem hvert kald til samme hjemmeside.

## Gem i Azure i stedet for på pc'en

```powershell
az login
python hent_overenskomster.py --azure https://stoverenskomster.blob.core.windows.net
```

Scriptet logger ind med din Azure-konto (eller med en managed identity, når det kører i Azure). Kontoen skal have rollen **Storage Blob Data Contributor** på lagerkontoen `stoverenskomster`. Alt gemmes i containeren `arkiv`. Kun `log.txt` ligger lokalt.

Du kan også sætte miljøvariablen `OVERENSKOMST_AZURE_URL`, så behøver du ikke `--azure`.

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

Hentningen kører automatisk hver nat ca. kl. 02.23 i GitHub Actions (`.github/workflows/natlig-hentning.yml`), så pc'en ikke skal være tændt. Filerne gemmes i Azure (`stoverenskomster`, container `arkiv`). Den kan også startes manuelt under fanen Actions, "Natlig hentning", "Run workflow".

Login i Azure sker uden gemt adgangskode (OIDC). ID'erne (ikke hemmelige) står i workflowet. App-registreringen `overenskomster-github` i Entra har kun rollen Storage Blob Data Contributor på `stoverenskomster`.

Scriptet spørger kilderne, om filen er ændret, før det henter den. Kørslerne efter den første går derfor hurtigt.

## Manuelt hentede overenskomster (indbakken)

Nogle overenskomster kan robotten ikke eller må ikke hente. Dem kan du hente i din browser og lægge i arkivet:

1. Find filnavnet i `manuelle.csv` og gem PDF'en med præcis det navn. Står den ikke på listen, så kald filen `Organisation - Titel.pdf`, fx `HK - Funktionæroverenskomsten 2025-2028.pdf`.
2. Gå til Azure-portalen: Lagerkonti, `stoverenskomster`, Containere, `arkiv`, Upload. Under Avanceret skriver du `indbakke` i "Upload to folder". Siger portalen, at du ikke har adgang, så klik "Skift til adgangsnøgle" øverst.
3. Næste nat lægges filen ind i arkivet. Kommer der en ny udgave, så upload den med samme navn og vælg "Overskriv". Den gamle version gemmes.

Siden linker altid til kildesiden (kolonnen `kildeside`), ikke til vores kopi. Rækker i `manuelle.csv` uden fil vises på siden med "Kildeside"-link alene.

## Bevidste valg

- **Scriptet giver sig til kende** som "AIcustom-overenskomstarkiv" og overholder robots.txt.
- **DI og Dansk Erhverv er spærret** i koden (`SPÆRREDE_DOMÆNER`), indtil de har givet tilladelse.
- **Fast nøgle pr. overenskomst:** KL bruger nummeret (fx `kl:60.01`), så OK24- og OK26-versionen af samme overenskomst havner samme sted. Staten bruger cirkulærenummeret, og scriptet noterer, hvilket nummer et cirkulære erstatter.
- **Statens cirkulærer** ændres aldrig; en ny version får et nyt nummer. Kendte cirkulærer slås derfor ikke op igen, og natlige kørsler går hurtigt.
- **robots.txt:** Blokerede links skrives i loggen. TEKNIQ forbyder robotter at hente deres PDF'er, så TEKNIQ er slået fra (`TEKNIQ_AKTIV`).
- **Dokumenttype:** Hvert dokument markeres som Overenskomst, Aftale, Cirkulære, Vejledning eller Andet.
- **Kilden giver ingen resultater:** Hvis en kilde pludselig ikke giver noget, markeres dokumenterne ikke som forsvundne. Det sker typisk, fordi hjemmesiden er lavet om. Tjek `log.txt`.

## Mangler i denne version

- **OK-portalen (regioner):** Kræver en browser (Playwright). Det kommer i næste version, eller når Danske Regioner har svaret på mailen.
- **Medst' organisationsaftaler under OAO, CO10, AC og LC:** De fleste er dækket af cirkulærerne.
- **Tekstudtræk og sammenligning mellem versioner:** Det er trin 2 i planen.

## AI-spørgefunktion (første version)

- `lav_tekst.py` laver tekst side for side af nyeste PDF for hvert dokument (`tekst/<nøgle>.json` i lageret). Kører i den natlige hentning; kun nye eller ændrede PDF'er behandles.
- `lav_sitedata.py` markerer nu `gaeldende` (ikke afløst af et nyere cirkulære og ikke fjernet hos kilden), `afloest_af` og `tekst` (antal sider med tekst). Data lægges også i lageret som `site/data.json`, så API'et kan læse det.
- `api/` er spørge-API'et (Azure Functions, Python): `/api/spoerg`, `/api/find`, `/api/feedback`, `/api/status`. Svar bygger kun på det valgte dokument og kommer med citater og sidetal (Claudes citations). Model sættes med indstillingen `MODEL` (standard `claude-haiku-5-5`). 2 gratis spørgsmål pr. dag pr. bruger og et samlet dagligt loft. IP-adresser gemmes ikke, kun et hash pr. dag. Spørgsmål slettes efter 90 dage.
- `infra/opret_api.ps1` opretter function-appen i Azure én gang. Derefter udrulles ny kode automatisk af `.github/workflows/api.yml`, når `api/` ændres på main.
- Test: `cd api && python -m pytest -q` (kører uden Azure og uden Claude).
