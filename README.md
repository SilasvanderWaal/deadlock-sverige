# Deadlock Sverige: Discord-bot

| Kommando | Gör |
|---|---|
| `/hjälp` (eller `/help`) | Förteckning över alla kommandon, byggd ur kommandoträdet (nya kommandon kommer med automatiskt) |
| `/matchdata [status] [publicera]` | Varför matcher saknas eller dröjer, hur man installerar ingest-verktyget, och vilka medlemmar som har insamling igång |
| `/länka` | Kopplar Discord-konto till Deadlock-konto (konto-ID, profil-länk eller Steam-namn), ger rank-badge och skapar profilpost |
| `/synka` | Uppdaterar din rank-badge och profilpost direkt |
| `/profil [medlem]` | Visar din eller någon annans statistik |
| `/jämför spelare [med] [period]` | Jämför två personer sida vid sida |
| `/topplista [period] [mått] [ordning]` | Vinster, matcher, K/D eller winrate, högst eller lägst |
| `/winrate [period]`, `/kd [period]` | Högst och lägst i samma svar |
| `/feeder [period]` | Flest deaths per match under perioden (minst 5 matcher) |
| `/blame [medlem]` | Vems fel förlusten var, med en medskyldig lagkamrat och en slumpad ursäkt |
| `/lagkamrater [medlem] [period]` | Bästa och sämsta duo-partner på servern, och vanligaste lagkamrater utanför |
| `/duos [period] [storlek]` | Serverns duos och trios rangordnade, plus pågående streaks |
| `/hero [hero] [medlem] [period]` | Vem på servern som är bäst på en hero, en person på en hero, eller någons alla heroes. Med en hero: vilka heroes den är bäst och sämst mot |
| `/utmärkelser [period]` | Awards: mest hero damage, mest damage taken, mest souls, last hits, assists, bosskada, rekordmatcher |
| `/spelare konto` | Slå upp vem som helst (konto-ID, profil-länk eller Steam-namn): rank, mains och hur det gått mot och med oss |
| `/nemesis [medlem] [period]` | Heroes och spelare som äger oss, och våra favoritoffer |
| `/match [match_id] [medlem]` | En hel match med alla tolv spelare och våra builds (standard: senaste matchen) |
| `/veckorapport` | Senaste 7 dagarna: MVP, flest matcher, feeder, rankändringar, loss streak, tragiskaste match, bästa duo |
| `/wrapped [medlem] [år]` | Deadlock Wrapped: någons år i siffror (årets resumé släpps i december), med länk till hemsidan |
| `/skam [period]` | Skamväggen: längsta loss streaks, pågående streaks, och motvilligt den längsta win streaken |
| `/patchpåverkan [patch]` | Winrate 14 dagar före och efter en patch, per person och per hero |
| `/satsa medlem utfall belopp` | Betta kronor på någons nästa match: vinst, förlust eller över/under på deaths, kills och matchlängd |
| `/odds [medlem]` | Linjer och odds för någons nästa match |
| `/plånbok [medlem]` | Saldo, öppna bets och vem som är rikast |
| `/bets` | Alla öppna bets |
| `/utmaningar` | Veckans tre utmaningar och hur det går |
| `/spelar-nu` | Medlemmar i pågående match (om matchen syns i spelets Watch-flik) och när resten spelade senast |
| `/patchnotes [patch] [hela]` | Valves patchnoter, senaste eller valfri äldre (autocomplete) |
| `/build-spara länk [namn]` | Sparar ett build från byggaren på hemsidan (Builds → Gör ett eget) |
| `/builds [hero] [medlem]` | Sparade builds, med länkar till hemsidan om `SITE_URL` är satt |
| `/build-ta-bort nummer` | Tar bort ett build du själv sparat |
| `/counters hero fiende [rank]` | Upp till fem items som går bättre än vanligt mot fienden, ur samma statistik som Matchhjälpen |
| `/bevaka lägg-till kategori [ort]` | Ny prisbevakning på gaming-prylar (Blocket, Tradera, Prisjakt och butiker). Resten fylls i i en ruta |
| `/bevaka redigera id [kategori] [ort]`, `lista`, `ta-bort id`, `pausa id`, `återuppta id` | Dina bevakningar. Fynd kommer som DM |

Data kommer från [Deadlock API](https://api.deadlock-api.com/docs) och lagras i SQLite.
K/D och winrate kräver minst 5 matcher för att en medlem ska synas i rankingar.

## 1. Skapa Discord-applikationen

1. https://discord.com/developers/applications → **New Application**.
2. **Bot** → **Reset Token**, kopiera till `DISCORD_TOKEN` i `.env`. Inga privilegierade intents behövs.
3. **OAuth2 → URL Generator**: scopes `bot` och `applications.commands`.
   Bot-rättigheter: *Send Messages*, *Embed Links*, **Manage Roles** (rank-badges),
   *Create Public Threads*, *Send Messages in Threads* (profilposter).
4. Öppna länken och bjud in boten.
5. Slå på **Developer Mode** (Inställningar → Avancerat), högerklicka på servern → **Kopiera server-ID** till `GUILD_ID`.

## 1b. Kommandokanal (valfritt)

Sätt `COMMAND_CHANNEL_ID` till en kanal (t.ex. `#bot`) för att samla alla slash-kommandon där. Körs ett kommando i
en annan kanal svarar boten bara den som skrev det, med en länk till kommandokanalen. Trådar i kommandokanalen och
direktmeddelanden fungerar som vanligt, och moderatorer (*Hantera meddelanden*) får köra kommandon överallt, till
exempel `/matchdata publicera:True` i en infokanal. Utan inställningen fungerar kommandon i alla kanaler.

## 2. Rank-badges (roller)

Boten skapar en roll per rank (Initiate ... Eternus) och ger medlemmen exakt en av dem.
Två saker måste stämma:

- **Botens egen roll måste ligga högre i rollistan** (Serverinställningar → Roller) än rank-rollerna,
  annars får den inte dela ut dem.
- Rollikoner (`display_icon`) kräver serverboost nivå 2. Utan det blir badgen en färgad roll.

## 3. Profilposter med mains (valfritt)

1. Skapa en **forumkanal** (t.ex. `#spelarprofiler`).
2. Högerklicka på kanalen → Kopiera kanal-ID → `PROFILE_FORUM_ID` i `.env`.
3. Ge boten rättigheter i just den kanalen: skicka inlägg, skapa trådar, och **Manage Channel**
   (behövs för att skapa taggar automatiskt). Utan Manage Channel får du skapa taggarna
   (hjältens namn, exakt stavning) själv.

Boten gör ett inlägg per medlem med rank och statistik. De tre mest spelade heroes står i titeln, till exempel
`Delta · Bebop, Seven, Venator`, så forumets sökfält hittar alla som spelar en viss hero. Första main blir också
tagg, så att forumet går att filtrera med ett klick. **Discord tillåter max 20 taggar per forum**, därför bara en per
medlem. Taggar för heroes som ingen längre har som första main tas bort automatiskt. Andra taggar rörs inte.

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

Postas i `REPORT_CHANNEL_ID`, eller i `MATCH_CHANNEL_ID` om den inte är satt (se [3f](#3f-infokanaler)). Utan någon
av dem postas inget automatiskt, men `/veckorapport` och `/patchpåverkan` fungerar ändå.

- **Veckorapporten** går måndagar från 09:00 svensk tid och täcker de senaste 7 dagarna.
- **Patchpåverkan** postas en gång per patch, när patchen är en vecka gammal.

## 3e. Kronor, bets, utmaningar och prestationsroller

- **Bets:** alla börjar med 1 000 kr och får 100 kr i veckobidrag på måndagar. Ett vad avgörs av medlemmens
  *nästa* match, alltså den första som startar efter att vadet lades. Oddsen bygger på medlemmens vinstprocent
  senaste 30 dagarna (minus 5 % förvaltningsavgift). Över/under på deaths, kills och matchlängd har en linje vid
  medlemmens median senaste 30 dagarna (avrundad till x.5), och oddsen bygger på hur ofta medlemmen hamnat över den.
  Linjen låses när vadet läggs; `/odds` visar dem. Ett öppet vad per marknad och person. Ingen match inom ett dygn ger
  återbetalning. På sig själv får man inte betta på förlust, över deaths eller under kills.
- **Utmaningar:** tre per vecka (måndag–söndag), dragna ur en pool. Klarade utmaningar belönas automatiskt.
- **Prestationsroller:** *Veckans MVP*, *Feeder* (flest deaths per match), *Unstoppable* (5 vinster i rad) och *Tiltad*
  (3 förluster i rad) roteras varje måndag 09:00. Finns rollerna kvar under sina gamla namn (*Gravgrävare*,
  *Obesegrad*, *Förlustombud*) byter boten namn på dem vid nästa rotation.
  Kräver *Manage Roles* och att botens roll ligger ovanför dem, precis som rank-rollerna.

## 3f. Infokanaler

Varje sorts automatiskt inlägg kan få en egen kanal. Boten behöver *Send Messages* och *Embed Links* i dem.

| Inställning | Vad som postas |
|---|---|
| `REPORT_CHANNEL_ID` | Veckorapporten (måndagar 09:00) och patchpåverkan |
| `AWARDS_CHANNEL_ID` | Veckans awards (måndagar 09:00, de senaste 7 dagarna, samma som `/utmärkelser period:vecka`) |
| `BETS_CHANNEL_ID` | Avgjorda bets, veckopengen, veckans utmaningar och klarade utmaningar |
| `ACHIEVEMENTS_CHANNEL_ID` | Veckans prestationsroller |
| `CHANGELOG_CHANNEL_ID` | Patch notes för boten och hemsidan, ur `CHANGELOG.md` (ingen reservkanal: tom = postas inte) |
| `SITE_URL` | Hemsidans adress som medlemmarna når den på (t.ex. `http://192.168.1.20:8000`). Ger länkar till sparade builds i `/builds` och `/build-spara` och till Matchhjälpen i `/counters` |

En kanal som inte är inställd faller tillbaka på `REPORT_CHANNEL_ID`, och sedan på `MATCH_CHANNEL_ID`. Utan någon
av dem postas inget automatiskt, men kommandona fungerar ändå.

**`/förhandsvisa`** (bara för den som har *Hantera server*) visar vad måndagens inlägg skulle säga och i vilken kanal,
och kontrollerar att kanalerna finns, att boten får posta där och att den kan dela ut prestationsrollerna. Svaret syns
bara för dig och ändrar ingenting. Kommandot står inte i `/hjälp`.

### Patch notes för boten och hemsidan

Nya rubriker i `CHANGELOG.md` postas i `CHANGELOG_CHANNEL_ID` när en ny version startar, äldst först. Första gången
postas bara den senaste posten. En rubrik är `## ÅÅÅÅ-MM-DD: Titel` och punkterna under den blir inlägget. Ändra inte
en rubrik som redan är postad, då postas den igen.

## 3g. Prisbevakning (/bevaka)

Medlemmarna bevakar gaming-prylar och får ett DM när ett fynd dyker upp: begagnat på Blocket och Tradera, nytt på
Prisjakt och butikers produktsidor. Vem som helst på servern kan använda det (inget `/länka` krävs), högst
`PRICEWATCH_MAX_WATCHES` bevakningar per person. Allt om ens egna bevakningar svarar boten bara den som frågar.

**Kategorier.** Bevakningar är låsta till fem kategorier i `pricewatch/categories.json`: Datordelar, Datorer &
laptops, Kringutrustning, Konsoler & spel och Gamingmöbler. Kategorin avgör vilka underkategorier på Blocket som
söks (en sökning per underkategori, dubbletter slås ihop), vilken kategori på Tradera som söks och vilka ord som
utesluts (Datordelar hoppar till exempel över hela datorer, Gamingmöbler över matstolar). Ändra filen, inte koden.

**Modalen** har fem fält: namn, sökord (kommaseparerade), måste finnas / uteslut (`4070, super, -ti, -dator`,
`32gb|2x16` = något av dem), målpris (`begagnat 4500, nytt 5990` eller bara `4500`) och produktsidor (en per rad).
Utan "måste finnas" måste alla ord i en sökning finnas i annonsens titel.

**När kommer ett DM?**

| Läge | Regel |
|---|---|
| Begagnat, fast pris | vid eller under målpriset för begagnat |
| Begagnat, fast pris, utan begagnat-mål | minst 20 % under medianen av bevakningens senaste annonser (kräver 5 annonser; bud räknas inte) |
| Sänkt pris | igen, om det nya priset fortfarande är ett fynd |
| Tradera-auktion | nästa bud under målpriset och auktionen slutar inom `PRICEWATCH_AUCTION_HOURS` (en gång per auktion) |
| Nytt | vid eller under målpriset för nytt, i lager; utan nypris-mål lägsta priset på `PRICEWATCH_NEW_LOW_DAYS` dagar |

Ett målpris är ett tak: inget över det skickas, hur billigt det än är mot medianen. Blocket och Tradera räknas
alltid som begagnat, butikerna och Prisjakt som nytt.

Samma annons skickas aldrig två gånger till samma person om inte priset sjunker. Matchar två av ens bevakningar
samma annons blir det ett DM. Knapparna i DM:et: **Dela i #fynd**, **Inte intresserad** (tystar annonsen),
**Redigera** (samma ruta som `/bevaka redigera`, ifylld) och **Pausa bevakning**. Har någon stängda DM postar boten en påminnelse en gång i reservkanalen.

**Produktsidor.** Bara https på Prisjakt, Inet, Komplett, Proshop, NetOnNet, Elgiganten och Webhallen godtas
(listan står i `categories.json`), och omdirigeringar till andra adresser följs inte, eftersom boten kör i
hemnätverket. Boten hämtar sidan en gång när länken läggs till och visar titel och pris. Prisjakt, Komplett, Proshop,
NetOnNet och Elgiganten fungerade mot riktiga sidor 2026-12-20. Inet och Webhallen visar priset med JavaScript, så
boten ber om produktens Prisjakt-sida i stället.

**Prisjakts kategorisidor.** En filtrerad lista på Prisjakt (en adress som börjar med `prisjakt.nu/c/`, till exempel
DDR5 med 32 GB och CL30) går också att klistra in. Boten läser listans 44 billigaste produkter med dina filter
(`sort=price`, första sidan) och bedömer varje produkt som ett nypris. "Måste finnas / uteslut" gäller produktnamnen,
men sökorden behöver inte stå i namnet. Högst tre DM per lista och omgång, de billigaste; resten räknas som sedda
och kommer tillbaka om priset sjunker.

**Delad pollning.** Marknadsplatserna söks var `PRICEWATCH_MARKET_MINUTES` och produktsidorna var
`PRICEWATCH_PRODUCT_MINUTES`, med 2–5 sekunder mellan anropen. Varje unik sökning (sökord, källa, underkategori, län)
hämtas en gång per omgång oavsett hur många som bevakar den, så belastningen växer inte med antalet användare.

**Tradera** kräver ett gratis utvecklarkonto:

1. Registrera dig på https://api.tradera.com/register och skapa en applikation.
2. Sätt `TRADERA_APP_ID` och `TRADERA_APP_KEY` i `.env`. Utan dem hoppar boten över Tradera.
3. Gränsen är 10 000 anrop per dygn och metod. En sökning var 15:e minut är 96 anrop per dygn, så det räcker till
   ungefär hundra olika sökningar. Traderas villkor förbjuder automatiska bud och sniping: boten läser bara.

**Blocket** har inget officiellt API. Boten använder paketet `blocket-api`, som kan sluta fungera när Blocket ändrar
sig. Bygg då om avbilden (eller `pip install -U blocket-api`).

| Inställning | Vad |
|---|---|
| `TRADERA_APP_ID`, `TRADERA_APP_KEY` | Traderas app-nycklar (valfritt) |
| `DEALS_CHANNEL_ID` | #fynd, där "Dela i #fynd" postar. Tom = knappen visas inte |
| `PRICEWATCH_FALLBACK_CHANNEL_ID` | Påminnelsen till den som har stängda DM. Tom = `COMMAND_CHANNEL_ID` |
| `PRICEWATCH_LOG_CHANNEL_ID` | Varning när en källa misslyckats fem omgångar i rad. Tom = bara i loggen |
| `PRICEWATCH_MARKET_MINUTES` | Blocket och Tradera, standard 15 |
| `PRICEWATCH_PRODUCT_MINUTES` | Produktsidor, standard 120 |
| `PRICEWATCH_MAX_WATCHES` | Bevakningar per person, standard 10 |
| `PRICEWATCH_AUCTION_HOURS`, `PRICEWATCH_NEW_LOW_DAYS` | Auktioner som slutar inom (6 h), fönstret för lägsta nypris (30 dagar) |

Boten behöver *Send Messages* och *Embed Links* i #fynd, reservkanalen och loggkanalen. För DM behövs inget extra,
men medlemmen måste tillåta DM från servermedlemmar.

**Moderatorer** (*Hantera server*): `/bevaka-admin ta-bort användare id [anledning]` tar bort någons bevakning och
skickar anledningen till ägaren, och `/bevaka-admin status` visar per källa senaste lyckade hämtning, antal fel,
antal unika sökningar och antal bevakningar. Kommandona står inte i `/hjälp`.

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

**Steam Web API-nyckel (`STEAM_API_KEY`):** behövs för att `/spelare` och `/länka` ska klara anpassade Steam-länkar
(`steamcommunity.com/id/...`). Den är gratis: logga in på https://steamcommunity.com/dev/apikey, ange valfritt
domännamn (t.ex. ert eget eller `localhost`) och lägg nyckeln i `.env`. Utan nyckel svarar Steam oftast att det är
för många förfrågningar.

## 6. Drift

Lokalt med Docker: `docker compose up -d --build` (bygger från källkoden).

I förbundets drift (Proxmox-LXC) hämtas färdiga avbilder som GitHub Actions bygger efter varje merge till `main`,
med automatisk uppdatering och säkerhetskopiering. Se `deploy/README.md`. Vill du bidra: se `CONTRIBUTING.md`.

## 7. Hemsidan

`docker compose up -d --build` startar även hemsidan (tjänsten `web`) på http://127.0.0.1:8000. Den läser samma
databas som boten. Alla länkade medlemmar syns som standard, eftersom statistiken redan är publik i Deadlock API.
Den som inte vill synas kör `/synlighet läge:privat` och försvinner då helt från sidan, även som lagkamrat.

- Topplistor per period och en sida per medlem (heroes, senaste matcher, vem man spelar ofta med).
- **Nemesis** på medlemssidan: vilka heroes (och spelare, om ni mötts flera gånger) som vinner oftast mot
  medlemmen, och vilka som förlorar. Hero-sidan visar hur det gått för heroen mot er.
- **Heroes** (`/heroes`): alla heroes ni spelat med winrate, och en sida per hero (`/hero/haze`) med vem som spelar
  den, senaste matcherna och vilka motståndarheroes den är bäst och sämst mot (minst tre möten). Hero-ikonerna på
  hela sidan länkar dit.
- **Senaste matcher** (guldknappen i sidhuvudet, `/matcher`): alla matcher nyast först, 25 per sida. Medlemmar som
  spelade ihop står i samma ruta med K/D/A, souls, souls per minut och vem som bar. Klicka på en match för alla detaljer.
- Klicka på en match för alla detaljer: souls-skillnad över tid, lagjämförelse, scoreboard
  (Overview, Combat, Accuracy, Economy, Build), vem dödade vem, objectives, soulskällor och köphistorik. Matchen
  hämtas från Deadlock API första gången någon öppnar den och sparas sedan, så hemsidan behöver nå internet.
- Alla spelare i en match har namn. Klicka på en motståndare för dennes sida: rank, heroes, senaste matcher och
  hur det gått mot och med oss. Sidan finns bara för spelare ur matcher som visats på hemsidan, och historiken hämtas
  från Deadlock API högst en gång i timmen. Medlemmar som valt privat visas bara som sin hero.
- Mörkt läge är standard. Ett eget val sparas i webbläsaren.
- Namnen är medlemmarnas visningsnamn på servern. De sparas vid profilsynken, så en ny medlem får sitt namn
  inom en timme. Hjältenamn och porträtt hämtas av boten en gång per dygn.
- Porten är bara öppen mot värddatorn. Ändra `ports` i `docker-compose.yml` eller lägg en omvänd proxy
  (till exempel Caddy eller nginx med HTTPS) framför för att publicera sidan.

Lokalt utan Docker: `flask --app web.app run --debug` från projektroten.
