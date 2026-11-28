# Deadlock Sverige: Discord-bot

| Kommando | Gör |
|---|---|
| `/hjälp` (eller `/help`) | Förteckning över alla kommandon, byggd ur kommandoträdet (nya kommandon kommer med automatiskt) |
| `/matchdata [status] [publicera]` | Varför matcher saknas eller dröjer, hur man installerar ingest-verktyget, och vilka medlemmar som har insamling igång |
| `/länka` | Kopplar Discord-konto till Deadlock-konto (konto-ID, profil-länk eller Steam-namn), ger rank-badge och skapar profilpost |
| `/synka` | Uppdaterar din rank-badge och profilpost direkt |
| `/profil [medlem]` | Visar din eller någon annans statistik |
| `/jämför spelare [med] [period]` | Jämför två medlemmar sida vid sida |
| `/topplista [period] [mått] [ordning]` | Vinster, matcher, K/D eller vinstprocent, högst eller lägst |
| `/vinstprocent [period]`, `/kd [period]` | Högst och lägst i samma svar |
| `/gravgrävare [period]` | Flest dödsfall under perioden |
| `/skuldfördelning [medlem]` | Formellt ansvarsprotokoll efter förlust, med medåtalad lagkamrat |
| `/lagkamrater [medlem] [period]` | Bästa och sämsta duo-partner inom förbundet, och vanligaste lagkamrater utanför |
| `/stackar [period] [storlek]` | Förbundets duos och trios rangordnade, plus pågående streaks |
| `/hjälte [hjälte] [medlem] [period]` | Vem i förbundet som är bäst på en hjälte, en medlem på en hjälte, eller en medlems alla hjältar |
| `/utmärkelser [period]` | Mest skada, mest skada tagen, mest souls, last hits, assists, bosskada, rekordmatcher |
| `/match [match_id] [medlem]` | Matchprotokoll med alla tolv spelare och medlemmarnas bygge (standard: senaste matchen) |
| `/veckorapport` | Senaste 7 dagarna: MVP, närvaro, gravgrävare, rankrörelser, loss streak, tragiskaste match, bästa duo |
| `/skam [period]` | Skamväggen: längsta loss streaks, pågående streaks, och motvilligt den längsta win streaken |
| `/patchpåverkan [patch]` | Vinstprocent 14 dagar före och efter en patch, per medlem och per hjälte |
| `/satsa medlem utfall belopp` | Satsa förbundskronor på en medlems nästa match (vinst eller förlust) |
| `/plånbok [medlem]` | Saldo, öppna vad och förbundets rikaste |
| `/vad` | Alla öppna vad |
| `/utmaningar` | Veckans tre utmaningar och hur det går |
| `/spelar-nu` | Medlemmar i pågående match (om matchen syns i spelets Watch-flik) och när resten spelade senast |
| `/patchnotes [patch] [hela]` | Valves patchnoter, senaste eller valfri äldre (autocomplete) |

Data kommer från [Deadlock API](https://api.deadlock-api.com/docs) och lagras i SQLite.
K/D och vinstprocent kräver minst 5 matcher för att en medlem ska synas i rankingar.

## 1. Skapa Discord-applikationen

1. https://discord.com/developers/applications → **New Application**.
2. **Bot** → **Reset Token**, kopiera till `DISCORD_TOKEN` i `.env`. Inga privilegierade intents behövs.
3. **OAuth2 → URL Generator**: scopes `bot` och `applications.commands`.
   Bot-rättigheter: *Send Messages*, *Embed Links*, **Manage Roles** (rank-badges),
   *Create Public Threads*, *Send Messages in Threads* (profilposter).
4. Öppna länken och bjud in boten.
5. Slå på **Developer Mode** (Inställningar → Avancerat), högerklicka på servern → **Kopiera server-ID** till `GUILD_ID`.

## 2. Rank-badges (roller)

Boten skapar en roll per rank (Initiate ... Eternus) och ger medlemmen exakt en av dem.
Två saker måste stämma:

- **Botens egen roll måste ligga högre i rollistan** (Serverinställningar → Roller) än rank-rollerna,
  annars får den inte dela ut dem.
- Rollikoner (`display_icon`) kräver serverboost nivå 2. Utan det blir badgen en färgad roll.

## 3. Profilposter med main-taggar (valfritt)

1. Skapa en **forumkanal** (t.ex. `#spelarprofiler`).
2. Högerklicka på kanalen → Kopiera kanal-ID → `PROFILE_FORUM_ID` i `.env`.
3. Ge boten rättigheter i just den kanalen: skicka inlägg, skapa trådar, och **Manage Channel**
   (behövs för att skapa taggar automatiskt). Utan Manage Channel får du skapa taggarna
   (hjältens namn, exakt stavning) själv.

Boten gör ett inlägg per medlem med rank, statistik och de tre mest spelade hjältarna som
taggar. Taggar skapas vid behov. **Discord tillåter max 20 taggar per forum**, och Deadlock har fler
hjältar än så. Taggar för hjältar som inte ryms utelämnas (boten säger till i svaret på `/länka`).

## 3b. Patchnoter (valfritt)

`/patchnotes` fungerar alltid. För automatisk publicering av nya patchar:

1. Välj en text-, nyhets- eller forumkanal (t.ex. `#patchnoter`) och kopiera dess ID till `PATCH_CHANNEL_ID`.
2. Boten behöver *Send Messages*, *Embed Links*, *Create Public Threads* och *Send Messages in Threads* där.
   I en nyhetskanal krävs även *Manage Messages* för att meddelandet ska skickas vidare till följare.

Boten kollar var 30:e minut. Första sammanfattningen postas i kanalen och resten av noterna i en tråd under den.
Vid första start publiceras bara den senaste patchen, inte hela historiken.

## 3c. Matchflöde och rankförändringar (valfritt)

1. Välj en textkanal (t.ex. `#matcher`) och kopiera dess ID till `MATCH_CHANNEL_ID`.
2. Boten behöver *Send Messages* och *Embed Links* där.

Var 10:e minut (`MATCH_FEED_MINUTES`) postas nya matcher med statistik per medlem: K/D/A, souls, skada, skada tagen,
healing, last hits och träffsäkerhet. Medlemmar i samma lag samlas i ett inlägg. Rankförändringar och avslutad
kalibrering postas i samma kanal. Bara matcher från de senaste 3 timmarna postas, så en omstart översvämmar inget.
Detaljstatistiken kan dröja i API:et; boten väntar upp till en timme och postar annars grundsiffrorna.

## 3d. Veckorapport och patchpåverkan (valfritt)

Postas i `REPORT_CHANNEL_ID`, eller i `MATCH_CHANNEL_ID` om den inte är satt. Utan någon av dem postas inget
automatiskt, men `/veckorapport` och `/patchpåverkan` fungerar ändå.

- **Veckorapporten** går måndagar från 09:00 svensk tid och täcker de senaste 7 dagarna.
- **Patchpåverkan** postas en gång per patch, när patchen är en vecka gammal.

## 3e. Förbundskronor, utmaningar och prestationsroller

- **Vadslagning:** alla börjar med 1 000 kr och får 100 kr i veckobidrag på måndagar. Ett vad avgörs av medlemmens
  *nästa* match, alltså den första som startar efter att vadet lades. Oddsen bygger på medlemmens vinstprocent
  senaste 30 dagarna (minus 5 % förvaltningsavgift). Ingen match inom ett dygn ger återbetalning. Vad på egen förlust
  är inte tillåtna.
- **Utmaningar:** tre per vecka (måndag–söndag), dragna ur en pool. Klarade utmaningar belönas automatiskt.
- **Prestationsroller:** *Veckans MVP*, *Gravgrävare*, *Obesegrad* och *Förlustombud* roteras varje måndag 09:00.
  Kräver *Manage Roles* och att botens roll ligger ovanför dem, precis som rank-rollerna.

Avgjorda vad, klarade utmaningar och veckans roller postas i rapportkanalen (`REPORT_CHANNEL_ID` eller `MATCH_CHANNEL_ID`).

## 4. Kör lokalt

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python scripts/probe.py <ditt-konto-id>   # verifiera API-svaren, se nedan
python bot.py
```

## 5. Så använder boten Deadlock API

Alla endpoints är hämtade ur API:ets OpenAPI-spec och samlade i `deadlock_api.py`:

| Behov | Endpoint |
|---|---|
| Matchhistorik (K/D/A, vinst, hjälte) | `GET /v1/players/{id}/match-history` |
| Rank för hela gruppen i ett anrop | `GET /v1/players/rank?account_ids=...` (`badge` = tier·10 + division, 0 = orankad) |
| Mains och hjältestatistik, hela historiken | `GET /v1/players/hero-stats?account_ids=...` |
| Hjältenamn | `GET /v1/assets/heroes` |
| Sök spelare på namn (`/länka`) | `GET /v1/players/steam-search` |

Boten räknar bara matcher i `normal`-läge som är `unranked` eller `ranked`, och bara poängsatta
(`player_match_outcome` 1–4; bestraffade matcher räknas som förlust).

**Gör detta första gången:** kör `python scripts/probe.py <ditt-konto-id>`. Specen förklarar inte
heltalskoderna för `game_mode` och `match_mode` i matchhistoriken. `ALLOWED_GAME_MODES` och
`ALLOWED_MATCH_MODES` i `deadlock_api.py` är härledda ur ordningen i API:ets enum
(1 = Normal; 1 = Unranked, 4 = Ranked). Proben skriver ut hur dina riktiga matcher fördelar sig, och
sista raden säger hur många av dem boten räknar. Räknas för få, justera de två mängderna.

Kontrollera också `stats.RANK_NAMES` mot `GET /v1/assets/ranks` (API:et listar 12 ranker med tier 1–11
plus Obscurus = 0 för orankad).

**Gränser (enligt specen):** matchhistorik för sparade konton 100 anrop/s per IP, men konton som är
Steam-vänner med en av API:ets bottar kostar 10 anrop/h per IP utan nyckel. Rank och hjältestatistik
hämtas i batch (ett anrop för hela gruppen). Med `REFRESH_MINUTES=60` håller sig en vängrupp långt under gränserna.
En API-nyckel (`DEADLOCK_API_KEY`) höjer dem om ni växer.

## 6. Drift

Lokalt med Docker: `docker compose up -d --build` (bygger från källkoden).

I förbundets drift (Proxmox-LXC) hämtas färdiga avbilder som GitHub Actions bygger efter varje merge till `main`,
med automatisk uppdatering och säkerhetskopiering. Se `deploy/README.md`. Vill du bidra: se `CONTRIBUTING.md`.

## 7. Hemsidan

`docker compose up -d --build` startar även hemsidan (tjänsten `web`) på http://127.0.0.1:8000. Den läser samma
databas som boten. Alla länkade medlemmar syns som standard, eftersom statistiken redan är publik i Deadlock API.
Den som inte vill synas kör `/synlighet läge:privat` och försvinner då helt från sidan, även som lagkamrat.

- Ett register med topplistor per period och en akt per medlem (hjältar, senaste matcher, stackar).
- Klicka på en match i en akt för hela protokollet: souls-skillnad över tid, lagjämförelse, scoreboard
  (översikt, strid, precision, ekonomi, bygge), dödsregister, fällda mål, soulskällor och köphistorik. Matchen
  hämtas från Deadlock API första gången någon öppnar den och sparas sedan, så hemsidan behöver nå internet.
- Mörkt läge är standard. Ett eget val sparas i webbläsaren.
- Namnen är medlemmarnas visningsnamn på servern. De sparas vid profilsynken, så en ny medlem får sitt namn
  inom en timme. Hjältenamn och porträtt hämtas av boten en gång per dygn.
- Porten är bara öppen mot värddatorn. Ändra `ports` i `docker-compose.yml` eller lägg en omvänd proxy
  (till exempel Caddy eller nginx med HTTPS) framför för att publicera sidan.

Lokalt utan Docker: `flask --app web.app run --debug` från projektroten.
