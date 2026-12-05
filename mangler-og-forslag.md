# Overenskomster: hvad blev hentet, og hvad mangler

Status 5. december 2026. Hentet er en liste over dokumenter med titel, nummer og link ([katalog.csv](katalog.csv)), ikke selve PDF-filerne.

## Hentet

| Område | Kilde | Antal | Dækning |
|---|---|---|---|
| Kommune | KL | 174 | Næsten komplet. Alle fagområder, tværgående aftaler og døgnarbejdstid |
| Stat | Medarbejder- og Kompetencestyrelsen | 60 | Det meste fra 2026 (OK26) plus et udvalg fra 2025 |
| Privat | TEKNIQ, HORESTA, Finans Danmark, 3F, Blik & Rør, DM, Coop m.fl. | 40 | De store: Industriens Overenskomst, Butiksoverenskomsten, Bygningsoverenskomsten m.fl. Ikke komplet |
| Folkekirke | KA | 1 | Stikprøve |

## Ikke hentet

| Hvad | Hvorfor | Forslag |
|---|---|---|
| **Regioner** (OK-portalen) | Listen bygges i browseren med JavaScript, så den kan ikke læses som almindelig tekst | Hent med en rigtig browser (fx Playwright) på din pc, eller spørg Danske Regioner (ok-portal@regioner.dk) om et dataudtræk |
| **DI** (ca. 122 overenskomster) | DI afviser automatiske opslag | Spørg DI om tilladelse eller en datafil. Mange DI-overenskomster findes også hos 3F, HK og Dansk Metal |
| **Dansk Erhverv** | Samme som DI | Samme som DI. HK og 3F har mange af dem |
| **Statens organisationsaftaler under OAO, CO10, AC og LC** | Undersiderne indlæses med JavaScript | Cirkulærelisten dækker det meste. Den fulde liste kan hentes med en browser |
| **Statens cirkulærer 038-042, 045, 054-057, 023, 025, 026, 028** | Sidetællingen på Medst skifter mellem opslag | Fanges, når scriptet henter alle sider |
| **3F's samlede liste** ("Find din overenskomst") | Linket kunne ikke findes automatisk | Find det manuelt én gang. Derefter følger 3F's PDF'er et fast mønster |
| **HK, Dansk Metal, Dansk El-Forbund, Fødevareforbundet NNF, Serviceforbundet** | Ikke nået endnu | Næste runde |
| **Virksomhedsoverenskomster** (fx Netto, ISS, Espresso House) | Er sjældent offentlige. Nogle ligger hos 3F | Tag dem med, når de findes. Skriv på sitet, at listen ikke er komplet |
| **Tiltrædelsesoverenskomster** | Er ikke offentlige | Kan ikke hentes |
| **Selve PDF-filerne** | Min cloud-maskine må ikke hente fra KL, Medst m.fl. | Kør hente-scriptet på din pc eller på en server |

## Forslag til næste skridt

1. **Hente-script på din pc.** Det henter alle PDF'er fra listen, gemmer dem med nummer og dato og kører igen hver nat. Det kan også bruge en browser til OK-portalen og Medst.
2. **Spørg om lov.** Skriv til KL, Danske Regioner, Medarbejder- og Kompetencestyrelsen, DI og Dansk Erhverv. Spørg både om genbrug og om de kan levere data direkte. Jeg kan skrive udkastet til mailen.
3. **Private: start med de 20-30 største.** Brug FAOS' oversigt over hovedområderne som tjekliste, og hent først fra 3F, HK og arbejdsgiverne, der ikke blokerer.
