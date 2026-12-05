# Färdplan

Godkända idéer för boten, grupperade efter typ. Ordningen inom varje grupp är ungefärlig prioritet.

**Teckenförklaring**
- ✅ Bygger på endpoints vi redan använder eller som CLAUDE.md listar som kända.
- 🔍 Kräver att endpointen verifieras i `/openapi.json` (och med `scripts/probe.py`) först.
- Insats: **S** (en kväll), **M** (några kvällar), **L** (större arbete eller kräver annat först).

## Rekommenderad startordning

1. **Rank-förändringar i kanal**: liten insats, och alla medlemmar kalibrerar just nu, så de första rankerna kommer snart.
2. **`/spelar-nu` + matchresultatflöde**: får boten att kännas levande.
3. **Veckorapport**: återkommande innehåll utan att någon behöver köra ett kommando.

---

## 1. Socialt: vem spelar med vem ✔ klart

Byggt i `cogs/social.py` och `cogs/fun.py`. Lärdomar: `mate-stats` ger alla lagkamrater i hela historiken
(229 st för en medlem, mest slumpade spelare), och samma `match_id` betyder inte samma lag. Därför sparas nu `matches.team`.

### `/lagkamrater [medlem] [period]` ✔
Bästa och sämsta duo-partner efter vinstprocent när medlemmen spelat tillsammans med dem.
- **API:** `/v1/players/{id}/mate-stats`.
- **Ton:** "Styrelsen rekommenderar att X och Y aldrig köar tillsammans igen."
- **Not:** filtrera fram medlemmar på servern, men visa gärna även okända lagkamrater som "icke-medlem".

### Mate-stats i `/blame` ✔
Skuldprotokollet pekar ut lagkamraten med sämst gemensam statistik. Står redan på önskelistan i CLAUDE.md.
- **Beror på:** samma anrop som `/lagkamrater`; bygg dem tillsammans.

### Serverstack-statistik ✔ (`/stacks`)
När två eller fler medlemmar har samma `match_id` i `matches` var det en serverstack.
- Bästa duo och trio på servern, sämsta femstack, nuvarande loss streak för stacken.
- **Data:** finns redan i vår databas, inga nya anrop.
- **Ton:** "Femstacken har förlorat 7 i rad. Styrelsen överväger tvångsupplösning."

## 2. Live: det som händer just nu ✔ klart

Byggt i `cogs/live.py`. Lärdomar: `/matches/active` ser bara topp 200 i Watch-fliken, så `/spelar-nu` visar även
"senast spelat". Matchstatistik hämtas filtrerat via bulk-metadata (~16 kB per match i stället för 1,5 MB).
Spellägena (`ALLOWED_*`) blev verifierade på vägen.

### `/spelar-nu` ✔
Vilka medlemmar som är i en match just nu, med hjälte och lobby.
- **API:** `/v1/matches/active`.
- **Not:** endpointen returnerar alla aktiva matcher; filtrera på våra `account_id`. Kolla svarsstorlek och cacha kort.

### Matchresultatflöde ✔ (med matchstatistik per medlem)
Post i en kanal när en medlem avslutar en match.
- Dåliga matcher blir automatiskt ett "förlustärende": "Ärende 2026/114: 14 dödsfall, Haze. Ärendet är under utredning."
- **Beror på:** bakgrundsjobbet ser nya `match_id` vid varje varv. Jämför före och efter `refresh_history`.
- **Ny inställning:** `MATCH_CHANNEL_ID`.
- **Not:** samla flera medlemmar i samma match i ett inlägg (se serverstack).

### Rank-förändringar ✔
Meddelande när bakgrundsjobbet ser att en badge har ändrats, uppåt eller nedåt.
- "Styrelsen noterar att X befordrats till Archon 3. Beslutet kan inte överklagas."
- **Data:** jämför gammal och ny badge i `stats.refresh_overview`.
- **Not:** första ranken efter kalibrering ska få ett eget, högtidligare meddelande.

## 3. Djupare statistik ✔ klart

Byggt i `cogs/deep.py`. Lärdomar: `RANK_NAMES` var fel för tier 3–7 och är rättade mot `/v1/assets/ranks`
(rankfärgerna kommer nu också därifrån). Scoreboarden ger ett mått per anrop. `/match` gick att bygga eftersom
bulk-metadata ger alla tolv spelare med items för ~160 kB.

### `/hero [hero] [medlem] [period]` ✔
Statistik per hjälte, och vem på servern som är bäst på en viss hjälte.
- Titel: "Förbundets ansvarige för Haze".
- **Data:** `hero_totals` (finns redan). Autocomplete på hjältenamn från `api.hero_names()`.

### Rank-bild i `/profil` ✔ (även i profilposter och rankmeddelanden)
Badge-bilden som thumbnail i profil-embed och profilpost.
- **API:** `/v1/players/{id}/rank/image`.
- **Not:** kontrollera om endpointen ger en bild-URL eller själva bilden. I det senare fallet behöver bilden laddas upp som bilaga.

### Serverrankningar med riktiga mått ✔ (`/utmärkelser`)
Utmärkelser utöver K/D: mest skada, mest healing, minst farmat, bästa support.
- **API:** `/v1/analytics/scoreboards/players` filtrerat på `account_ids`, 60+ sorteringsmått.
- **Not:** utvärdera om den ska ersätta delar av vår egen SQL i `stats.leaderboard`. Är även bra underlag för Flask-hemsidan.

### `/match [id]` ✔ (verifierat: bulk-metadata med items)
Djupdykning i en match: köpta items, skada, tidslinje.
- **API:** per-match-metadata, om API:et exponerar det. Verifiera först.
- **Not:** standard bör vara medlemmens senaste match.

## 4. Återkommande innehåll ✔ klart

Byggt i `cogs/reports.py`. Rapporten täcker rullande 7 dagar i stället för kalendervecka, så att samma
statistikfunktioner kan återanvändas. Rankrörelser kräver `rank_history`, som infördes här: rörelser före
2026-11-28 finns inte.

### Veckorapport ✔ (`/veckorapport` + automatiskt måndagar)
Schemalagd post varje måndag: veckans MVP, feeder, största klättrare, längsta loss streak, "veckans mest tragiska match".
- **Data:** allt finns i `matches` och `ranks`; återanvänd `stats.leaderboard` och `stats.gravediggers`.
- **Ny inställning:** `REPORT_CHANNEL_ID` (eller återanvänd patchkanalen).
- **Not:** spara när senaste rapporten skickades, så att en omstart inte ger dubbla rapporter.

### Patchpåverkan ✔ (`/patchpåverkan` + automatiskt efter en vecka)
Efter en patch: vinstprocent på varje medlems mains före och efter patchen.
- **Beror på:** patchflödet (finns) och `matches` per hjälte runt patchens `published`-tid.
- **Not:** kräver några dagars matcher efter patchen innan siffrorna betyder något. Posta förslagsvis en vecka efter.

### Streaks ✔ (`/skam` + streak i `/profil`)
Nuvarande vinst- och loss streaks, och en skamvägg för den längsta loss streaken någonsin.
- **Kommando:** `/skam` (eller som del av `/profil`).
- **Data:** sortera `matches` på `start_time` per medlem.

## 5. Nöje och engagemang ✔ klart

Byggt i `cogs/economy.py`. Ändringar mot planen: vadslagningen gäller medlemmens **nästa match** i stället för en
pågående (API:et ser nästan aldrig pågående matcher), och prestationsrollerna roteras **varje vecka** (ägarens beslut).

### Bets med kronor ✔ (på nästa match, `/satsa`)
Medlemmar satsar låtsasvaluta på att en pågående match slutar i vinst eller förlust. Vadet avgörs automatiskt från matchhistoriken.
- **Beror på:** `/spelar-nu` och matchresultatflödet.
- **Ny tabell:** saldon och vad.
- **Not:** stäng vadet efter några minuter in i matchen så att ingen satsar när utgången redan syns.

### Utmaningar ✔ (`/utmaningar`)
Veckomål, till exempel "vinn 3 matcher med en hjälte du aldrig spelat", som kontrolleras automatiskt.
- **Data:** `matches` + `hero_totals`.
- **Not:** kan ge kronor om vadslagningen finns.

### Prestationsroller ✔ (roteras varje vecka)
Roller som roteras automatiskt varje måndag: "Veckans MVP", "Feeder" (veckans flest deaths per match), "Unstoppable"
(5 vinster i rad) och "Tiltad" (3 förluster i rad). Hette tidigare Gravgrävare, Obesegrad och Förlustombud.
- **Data:** återanvänd rollkoden från rank-badges i `profile_sync.py`.
- **Not:** samma krav som rank-roller: *Manage Roles* och botens roll överst.

## 6. Infrastruktur

### `/synlighet` ✔
Medlemmen sätter `members.public_stats` själv (offentligt som standard sedan 2026-11-28, ändras när som helst).
Hemsidan hämtar medlemmar via `stats.public_members()`.

### Riktiga tester ✔
`tests/test_all.py`: 24 tester utan nätverkstrafik. Den falska API-klienten ärver `DeadlockAPI` och byter bara
`_get`, så den riktiga parsningen testas. Inte täckt än: profilposter och rollsynk (`profile_sync.py`),
veckorapport och patchpåverkan, `/match`.

### Flask-hemsida ✔
Byggd i `web/`: register med topplistor per period och en akt per medlem. Medlemmar som valt privat syns inte.
Matchsida ✔ (`/match/<id>`, klickbar från akten). Möjliga tillägg: utmärkelser (`scoreboard`) och stackar
mellan samtyckta medlemmar på förstasidan, dödspositioner på karta (`death_pos` finns i API:et men sparas inte än).
