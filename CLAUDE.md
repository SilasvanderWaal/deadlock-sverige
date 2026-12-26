# Deadlock Sverige: Discord-bot

Discord-bot för ett svenskt Deadlock-förbund (Valves MOBA). Vänserver, invite only. Boten kopplar medlemmar till
Deadlock-konton, hämtar statistik från Deadlock API, ger rank-roller och driver rankningar. En Flask-hemsida
för medlemsstatistik är planerad.

## Kommandon

```bash
pip install -r requirements.txt
cp .env.example .env                       # fyll i DISCORD_TOKEN (+ GUILD_ID för snabb kommandosynk)
python bot.py                              # kör boten
python tests/test_all.py [ord ...]         # tester (falsk API-klient, mockad Discord, tillfällig databas); ord filtrerar på testnamn
python scripts/probe.py <konto-id>         # skriver ut RÅA svar från Deadlock API: kör vid all API-osäkerhet
flask --app web.app run --debug             # hemsidan lokalt
docker compose up -d --build               # lokalt: bot + hemsida (127.0.0.1:8000); SQLite ligger i ./data (volym)
```

## Drift och bidrag

- Drift: Proxmox-LXC hämtar `ghcr.io`-avbilder (`compose.prod.yml`, `deploy/`). CI (`.github/workflows/ci.yml`)
  kör testerna på Python 3.12 för varje PR och publicerar efter merge till `main`, som alltså går i drift inom
  fem minuter. `deploy/update.sh` tar en säkerhetskopia före varje ny version.
- Andra skickar PR:er: följ `CONTRIBUTING.md`. Migreringar får bara lägga till (tillbakarullning ska fungera).

## Arkitektur

- `web/`: Flask-hemsidan (`web/app.py`, mallar, `static/style.css`). Läser **bara** `stats.site_*` och
  `stats.hero_catalog()`, som filtrerar på `members.public_stats = 1` i SQL. Använd aldrig `all_members()`, rankningar
  eller stackfunktioner där. Sekretessbelagd och obefintlig akt ger samma 404. Startsidan visar all time som standard (`DEFAULT_PERIOD`), samma som medlemssidans siffror. Tema: Deadlocks rökiga art déco i
  marinblått och guld, mörkt läge som standard. Namn kommer från `members.display_name` (sparas vid profilsynk),
  hjältar från tabellen `heroes` (`stats.refresh_heroes`, en gång per dygn). Hero-sidor: `/heroes` och `/hero/<slug>`
  (`app.hero_slug(namn)`, ID omdirigeras), ur `stats.site_heroes`/`site_hero`; makrot `hero_chip` länkar dit
  (`link=false` stänger av) och ligger ovanför radlänkar med `z-index`.
  Matchsidan `/match/<id>` (`web/match_view.py` gör om data till vy) finns bara för matcher där en samtyckt medlem
  spelade (`stats.site_match`), så den kan inte användas för godtyckliga uppslag. Första besöket hämtar
  `DeadlockAPI.match_inspect` (~0,6 MB kvot, ~45 kB sparat i `match_cache`); saknas matchen i API:et cachas inget.
  **Andra spelare (ägarens beslut 2026-12-05):** motståndare och lagkamrater utanför servern visas med Steam-namn och
  länk till spelarsidan `/spelare/<id>` (namn, rank, heroes, senaste matcher, "mot oss" och "med oss"). Spelarsidan
  finns bara för spelare i `match_players`, alltså ur matcher hemsidan visat, så den är ingen allmän uppslagstjänst.
  Historiken hämtas med `stats.fetch_player` och cachas en timme i `player_cache`. Medlemmar som valt privat visas
  fortfarande bara som hero, utan namn, länk eller konto-ID. Om förbundet invänder är planen att lägga hemsidan
  bakom inloggning med Discord i stället för att dölja namnen igen. Items: tabellen `items`.
- `stats.py` är statistiklagret: SQL, rankningar, hämtning, parsning av konto-ID. **Känner inte till Discord.**
  Flask-hemsidan ska importera `db.py` och `stats.py` direkt, så håll dem fria från discord-importer.
- `deadlock_api.py`: all kunskap om API:ets endpoints och fältnamn bor här och ingen annanstans.
- `db.py`: SQLite-schema. Tabeller: `members` (discord_id ↔ account_id), `matches`, `ranks`, `hero_totals`, `profiles`, `patches`,
  `mates` (lagkamrater per medlem, ≥ 3 matcher), `steam_names` (bara publikt visningsnamn), `heroes` och `items` (kataloger för hemsidan), `builds` (sparade builds), `item_stats_cache` (optimal build), `analytics_cache` (matchhjälpen), `match_cache` (matchsidans data), `match_players` (spelarna i `match_cache`), `player_cache` (spelaruppslag, en timme), `match_roster` och `roster_fetched` (alla tolv spelare i medlemmarnas matcher, för nemesis), och prisbevakningens `watches`, `listings`, `listing_prices`, `watch_listings`, `user_listing_alerts`, `pw_source_health`, `pw_dm_blocked`. Nya kolumner läggs till
  med en migrering i `db.init()`, eftersom `CREATE TABLE IF NOT EXISTS` inte ändrar befintliga tabeller.
- **Stackar och duos:** samma `match_id` räcker inte, medlemmar kan ha spelat mot varandra. Jämför alltid även
  `matches.team`. Duo- och stackstatistik räknas ur vår egen `matches` (komplett historik); `mate-stats` används bara
  för lagkamrater utanför förbundet.
- `profile_sync.py`: rank-roll (en per rank, skapas vid behov) och foruminlägg per medlem: alla tre mains i
  trådens titel (`post_title`, sökbart i forumet), bara första main som tagg (`TAGGED_MAINS`).
- `embeds.py`: delad presentation av en medlems akt. `cogs/`: slash-kommandon (members, leaderboard, compare, fun).
- Kommandon läser bara från databasen. Ett bakgrundsjobb (`cogs/members.py`, `REFRESH_MINUTES`, standard 60)
  hämtar data: rank + hjältestatistik i batch (två anrop för hela gruppen), matchhistorik per medlem.
  **Undantag:** `/spelar-nu` frågar `/v1/matches/active` direkt (pågående matcher finns inte i databasen), och
  `/match` hämtar en hel match via bulk-metadata (cachas i `DeadlockAPI._matches`, avslutade matcher ändras inte),
  och `/spelare` slår upp vem som helst via `stats.fetch_player` (samma cache som hemsidans spelarsida). I Discord
  räknas "mot oss" med alla medlemmar, på hemsidan bara offentliga (`stats.player_summary` får medlemmarna som argument).
- Infokanaler (`channels.py`): `REPORT_CHANNEL_ID` (veckorapport, patchpåverkan), `AWARDS_CHANNEL_ID` (veckans awards),
  `BETS_CHANNEL_ID` (bets, veckopeng, utmaningar), `ACHIEVEMENTS_CHANNEL_ID` (prestationsroller). Saknad kanal faller
  tillbaka på `REPORT_CHANNEL_ID` och sedan `MATCH_CHANNEL_ID`. Nya automatiska inlägg hämtar kanal med `channels.resolve`.
- Patch notes för boten och hemsidan: `CHANGELOG.md` (`changelog.py` läser, `cogs/changelog.py` postar nya rubriker i
  `CHANGELOG_CHANNEL_ID` efter start; postade rubriker i `meta.changelog_posted`). **Varje ändring som märks för
  medlemmarna får en punkt i en ny eller dagens oposterade post**, i botens vardagliga ton; interna ändringar gör det
  inte. Ändra aldrig en redan postad rubrik (den postas då igen); lägg en ny post överst.
- **Nemesis** (`stats.nemeses`, `stats.hero_nemeses`, gemensam regel i `stats._opponents`): ur `match_roster`, som
  `stats.refresh_rosters` fyller i det timvisa jobbet (bulk-metadata med bara spelarinfo, `DeadlockAPI.match_rosters`,
  ~1 MB kvot per match, 50 per anrop; backfill av 237 matcher tog 11 s 2026-12-05). Ett möte per (motståndare, match),
  internmatcher hoppas över, medlemmar är aldrig motståndare. Spelare möts sällan (4 av 1273 två gånger), heroes hela
  tiden, så heroes visas först. Hemsidan räknar bara offentliga medlemmar som "oss"; `site_player_allowed` godtar
  även spelare ur `match_roster`. `/nemesis` i Discord.
  **Matchups** (`stats.hero_matchups`, `our_hero` i `_opponents`): samma regler, men bara matcher där en av oss
  spelade heroen; bäst och sämst mot visas på hero-sidan och i `/hero` (`HERO_MATCHUP_MIN_GAMES` = 3 möten).
- `cogs/preview.py`: `/förhandsvisa` (moderatorer, `default_permissions(manage_guild)`, ephemeral) visar måndagens
  inlägg och kontrollerar kanaler och rollbehörighet. Får aldrig ändra något: anropa inte `rotate_roles`,
  `pay_allowance` eller `set_meta` därifrån. Kommandon med `default_permissions` visas inte i `/hjälp`, och
  moderatorkommandon får ingen punkt i `CHANGELOG.md` (ägarens beslut 2026-12-05).
- `cogs/reports.py`: jobb var 15:e minut. Veckans awards måndagar 09:00 (`meta.awards_week`, `deep.awards_embed`). Veckorapport måndagar 09:00 Europe/Stockholm (`meta.weekly_report` = ISO-vecka,
  så omstarter inte dubblerar), patchpåverkan när en patch är 7–10 dagar gammal (`patches.impact_posted`).
  `rank_history` får en rad per ny badge (baslinje från `ranks` vid `db.init()`) och driver "rankrörelser".
  Streaks räknas i `stats._runs`. Kräver `tzdata` (python:slim saknar tidszonsdata).
- `cogs/economy.py`: kronor (`wallets`), bets (`bets`), veckans utmaningar (`stats.CHALLENGES`,
  dras seedat på ISO-veckan; utbetalda i `challenge_done`) och prestationsroller som **roteras varje vecka**
  (ägarens beslut, inte månadsvis). Rollinnehavare sparas i `role_holders`, eftersom boten utan medlems-intent inte
  kan lista vem som har en roll. Rollerna heter Veckans MVP, Feeder, Unstoppable och Tiltad (`stats.ACHIEVEMENT_ROLES`);
  de tidigare namnen ligger i `stats.LEGACY_ROLE_NAMES`, så en gammal Discord-roll byter namn och gamla innehavare
  i `role_holders` hittas. Ett bet avgörs av första matchen med `start_time >= placed_at`, så en pågående match
  kan inte bettas på. Saldo debiteras villkorat (`balance >= stake`) och vad avgörs med `status = 'open'` i villkoret.
  Marknader (`bets.kind`): win och över/under på deaths, kills och length (`stats.BET_MARKETS`, ägarens val
  2026-12-11; inga parlays). Linjen (`bets.line`) är medianen senaste 30 dagarna avrundad till x.5 och låses vid
  vadet; `outcome` 1 = vinst/över. På sig själv nekas vad som belönar dåligt spel (`stats.SELF_BET_DENIED`).
- **Builds och items (2026-12-13):** hemsidan har `/items` (katalogen), `/builds` (sparade och val av optimal build),
  `/builds/ny` (byggaren, all logik i webbläsaren, buildet ligger i länken), `/build?hero=&e=&m=&l=&namn=` (granska
  en länk), `/build/<id>` (sparat) och `/builds/optimal/<hero>?rank=` (`web/build_view.py` gör vyn, koden till spelet
  med `web/build_code.py`). **Hemsidan sparar inget** (ägarens beslut: ingen inloggning); medlemmar sparar med
  `/build-spara länk` i Discord (`cogs/builds.py`, tabellen `builds`, max `MAX_BUILDS_PER_MEMBER`, bara ägaren tar
  bort). Hemsidan visar upphovspersonens namn bara för offentliga medlemmar (`stats.site_builds`). Optimal build
  (`stats.optimal_build`): global `/v1/analytics/item-stats` per hero och rankspann (`RANK_BRACKETS`), ett anrop per
  par och dygn (`item_stats_cache`, hämtas vid sidvisning). Winrate jämförs **inom samma tier och fas** (dyra items köps av
  lag som redan vinner, billiga items som köps sent köps i matcher som redan hållit länge), små urval dras mot snittet (`OPTIMAL_PRIOR`), nischköp räknas inte, fasen kommer från
  snittköptiden. Endpointens parametrar och fält är **provkörda mot riktiga API:et 2026-12-20** (svaret har även `players`, `sold`
  och säljtider). Ungefär 78 % av matcherna saknar snittrank, så "Alla ranker" är mer än de tre spannen tillsammans.
  `SITE_URL` (valfri) ger länkar i `/builds`.
  **Matchhjälpen** `/matchhjalp?du=&fiende=&lag=&rank=` (allt i länken): `stats.match_suggestion` kör samma
  `optimal_build` på raderna mot de valda fienderna (`item-stats` med `enemy_hero_ids`, en fiende per anrop, `stats.lineup_rows`) och
  markerar items som inte finns i det allmänna buildet. Lagkamrater ändrar inte förslaget (API:et saknar
  lagkamratsfilter); de och fienderna visas med vad de brukar köpa (`bucket=hero`, `stats.typical_items`). Cachas
  ett dygn i `analytics_cache`: ett anrop per ny kombination av hero, fiende och rankspann, plus det allmänna och det
  vanliga; inga för en tom sida. `stats.match_helper_rows` (2026-12-26) hämtar allt samtidigt med en gemensam gräns,
  `HELPER_TIMEOUT` = 20 s, för gunicorn dödar en sidvisning efter 30. Äldre cache används när API:et inte svarar, och
  en fiende helt utan svar räknas inte med men fäller inte sidan (`missing`, sidan säger vilka).
  **Counters** (`stats.counter_items`, samma rader, inga nya anrop): per fiende de items vars winrate mot heroen
  överstiger itemets egen allmänna winrate mest (itemet jämförs med sig självt, inte med sin tier), med matchupens
  egen förskjutning borträknad (snittet för alla köp mot fienden minus det allmänna; utan den blev svåra matchups tomma,
  provkört live 2026-12-20), krympt mot den förväntade winraten med `OPTIMAL_PRIOR`, lägre popularitetsspärr än buildet (`COUNTER_MIN_SHARE`), minst `COUNTER_MIN_MATCHES`.
  I Discord: `/counters hero fiende [rank]` (`cogs/builds.py`, `stats.counter_rows`), samma beräkning som Matchhjälpen,
  upp till `COUNTERS_LIMIT` = 5 items, länk till Matchhjälpen med `SITE_URL`. Hämtar **bara den valda fienden**, med samma cache som Matchhjälpen
  (`enemy_hero_ids`, cache `matchup:hero:fiende:rankspann`): `bucket=enemy_hero` för alla fiender (~1,7 MB) gav
  upprepade 504 i drift 2026-12-20 och kommandot hängde i fyra minuter. Kommandot försöker två gånger med kort väntan
  och faller sedan tillbaka på äldre cache, hur gammal som helst.
- **Prisbevakning (2026-12-20):** `/bevaka` (`cogs/pricewatch.py`) och paketet `pricewatch/` (ingen discord, som
  `stats.py`), byggt ur prototypen pricewatch.zip. Kategorier, Blocket-underkategorier, Tradera-ID, uteslutningsord,
  tillåtna butiker och län i `pricewatch/categories.json`. **Delad pollning:** `engine.plan_marketplaces` gör en
  sökning per unik (källa, normaliserad fråga, underkategori, län); resultaten bedöms mot varje bevakning. Förra
  priset läses för hela omgången **innan** något sparas (`store.snapshot`), annars missar bevakning två en sänkning.
  "Redan aviserad" är per användare (`user_listing_alerts`), ett DM per (användare, annons), medianen per bevakning
  ur `watch_listings`. **Ägarens beslut 2026-12-20:** produktsidor bara från butikerna i JSON-filen, https, inga
  omdirigeringar ut (`fetchers.fetch_page`, boten kör i hemnätverket). Produktsidorna hämtas med curl_cffi som Chrome (`fetchers.BrowserClient`): Prisjakt svarade 403 på httpx från botens nätverk, och ägaren valde 2026-12-20 att boten ska se ut som Chrome fullt ut; inga `re:`-termer från Discord; alla på
  servern får bevaka; 100 kr-golv. DM-knapparna är `DynamicItem` med id i custom_id (överlever omstarter).
  `/bevaka-admin` har `default_permissions(manage_guild)`. Produktsidorna är kontrollerade mot riktiga sidor
  2026-12-20 (fixturer i `tests/fixtures/pricewatch`): Inet och Webhallen saknar pris i HTML:en (JavaScript).
  Prisjakts kategorisidor (`/c/...` med filter, `product_page.parse_category_page`): korten finns i HTML:en
  (`li[data-test=ProductGridCard]`), boten hämtar första sidan med `sort=price` (44 billigaste). Produkterna får
  produktsidans nyckel, matchas bara på include/exclude, och högst `engine.LIST_MAX_ALERTS` = 3 DM per lista och
  omgång (resten markeras som aviserade).
  Blockets (`blocket-api`) och Traderas svar är **inte provkörda** (blockerade från utvecklingsmiljön): kolla
  `/bevaka-admin status` efter driftsättning. Hemsidan läser aldrig prisbevakningens tabeller. **Prisbevakningen får
  inga punkter i `CHANGELOG.md`** (ägarens beslut 2026-12-20), varken nya funktioner eller ändringar.
- `cogs/deep.py`: `/hero` (ur `matches`), `/utmärkelser` (ur tabellen `scoreboard`, som fylls av
  `stats.refresh_scoreboards` i det timvisa jobbet: `len(stats.AWARDS)` × 3 perioder anrop, ~2 MB analytics-kvot styck).
- **Deadlock Wrapped (2026-12-26):** `wrapped.py` (ingen discord, som `stats.py`) räknar en medlems kalenderår i svensk
  tid ur `matches`, `match_roster` och `rank_history`, utan API-anrop. `/wrapped/<år>` och `/wrapped/<år>/<konto-id>` på
  hemsidan läser bara `wrapped.site_*` (offentliga medlemmar), `/wrapped [medlem] [år]` i Discord (`cogs/wrapped.py`) alla.
  Ett år släpps i december (`latest_year`), tidigare år finns kvar. Startsidan länkar dit i december och januari
  (`in_season`). Årets titel (`wrapped.title`) är den egenskap som ligger längst över sin gräns.
- `cogs/help.py`: `/hjälp` och `/help` listar kommandoträdet grupperat per cog. En ny cog behöver en rubrik i
  `help.SECTIONS`, annars hamnar den under "Övrigt".
- `cogs/live.py`: matchflöde (eget jobb, `MATCH_FEED_MINUTES`, standard 10, bara om `MATCH_CHANNEL_ID` är satt).
  Ett inlägg per (match, lag) i tabellen `match_feed`; bara matcher yngre än `stats.FEED_MAX_AGE` (3 h) postas.
  Rankförändringar jämförs mot `ranks.announced_badge` (NULL = tyst baslinje), så de fångas oavsett vilken väg
  ranken uppdaterades.
  Matchflödet synkar också profilposten (och rank-rollen) för medlemmar med ny match eller ny rank, så forumet
  följer flödets takt. `profile_sync` jämför ett fingeravtryck av hela profilen: oförändrad profil ger ingen redigering.

## Deadlock API (https://api.deadlock-api.com/docs, spec: /openapi.json)

Används: `/v1/players/{id}/match-history`, `/v1/players/rank` (batch), `/v1/players/hero-stats` (batch),
`/v1/players/steam-search`, `/v1/players/{id}/mate-stats`, `/v1/players/steam` (batch, Steam-namn),
`/v1/assets/heroes`, `/v1/matches/active`, `/v1/matches/metadata` (bulk), `/v2/patches` (Steam-HTML, görs om till Discord-markdown
i `deadlock_api.html_to_markdown`; `cogs/patches.py` sparar i tabellen `patches` och publicerar i `PATCH_CHANNEL_ID`). Konto-ID är Steam32 (SteamID3). Auth är valfri: header `X-API-KEY`.
- Anpassade Steam-länkar (`steamcommunity.com/id/...`) löses upp av `DeadlockAPI.resolve_vanity`: Deadlock API kan bara
  söka på visningsnamn. Med `STEAM_API_KEY` används Steams `ResolveVanityURL`; utan nyckel profil-XML:en, som Steam
  svarar 429 på efter ett fåtal förfrågningar (även från servern, 2026-12-05). Steam-nyckeln ligger i URL:en, så
  httpx-loggern är satt till WARNING i `bot.py` och fel från uppslaget får aldrig innehålla URL:en.

- `badge` = tier·10 + division (1–6); 0 = orankad. Tier 1–11 = Initiate, Seeker, Acolyte, Sentinel, Mystic, Ritualist,
  Emissary, Oracle, Phantom, Ascendant, Eternus (`stats.RANK_NAMES`, **verifierat** mot `/v1/assets/ranks` 2026-11-27;
  den tidigare listan var fel för tier 3–7). Rankbild: `deadlock_api.rank_image_url(badge)`, publik URL.
- `player_match_outcome`: 1 vinst, 2 förlust, 3/4 bestraffad (räknas som förlust). 0 (matcher från innan fältet fanns)
  och 5 (ej poängsatt, t.ex. tidig avhoppare) räknas med resultat härlett ur `match_result == player_team`; regeln
  stämde i 277 av 277 poängsatta matcher 2026-11-27. Street Brawl (`game_mode` 4) räknas inte, och ska inte heller
  visas separat: **ägarens beslut 2026-11-28**, matcherna är inte av intresse. Föreslå inte att ta med dem.
- `stats.refresh_history` tar bort rader som filtret avvisar, så databasen speglar alltid det aktuella filtret.
- `game_mode`/`match_mode` är heltal i matchhistoriken. **Verifierat 2026-11-27** mot `/v1/matches/active` (som ger
  både heltal och namn): game_mode 1 = Normal, 4 = StreetBrawl; match_mode 1 = Unranked, 4 = Ranked.
- `/v1/matches/active` ser bara **topp 200 i spelets Watch-flik**. Tomt svar är normalt för vanliga spelare.
- Matchstatistik: `/v1/matches/metadata` (bulk) med `account_ids` + `only_filtered_players=true` +
  `include_player_final_stats=true` ger ~16 kB i stället för 1,5 MB per match från `/v1/matches/{id}/metadata`.
  Kvoten räknas i lästa MB (65 000 MB/h per IP, ~6,5 MB per anrop). Nyligen spelade matcher kan saknas en stund.
- Matchhistorik: 100 anrop/s per IP för sparade konton, men bara 10 anrop/h per IP för konton som är vänner med
  API:ets bottar. Håll batch-anrop och `REFRESH_MINUTES` konservativa. 429/503/504 hanteras med `Retry-After`.
- `/v1/analytics/scoreboards/players` (ett `sort_by`-mått per anrop, filtrerar på `account_ids`; standard är normal +
  ranked/unranked, alltså samma urval som botens egna filter).

## Konventioner

- Svenska i all användarvänd text, kommentarer och docstrings. Koden (identifierare) är engelska.
  **Engelska gamingord (ägarens beslut 2026-11-28, utvidgat 2026-12-05):** där den svenska översättningen låter
  konstig används det engelska ordet, även i löptext, i kommandonamn och i rollnamn: feeder, duo, trio, winrate, hero,
  build, deaths, bets, awards, placement, carry, tilt, counters (aldrig "kontringar", ägarens beslut 2026-12-13), plus spelets mått (Hero damage, Kill participation,
  Lane creeps ...). Vanliga svenska ord som fungerar (vinster, matcher, lagkamrater, topplista) står kvar. Det heter
  streak (win/loss streak), aldrig "svit". **"Stack" används inte i text (ägarens beslut 2026-12-05)**, det låter
  konstigt: skriv duo, trio, kvartetten/kvintetten, "spelar ofta med" eller "ni tillsammans". Kommandot heter `/duos`.
  I koden (identifierare, kommentarer) får stack stå kvar. Gäller både boten och hemsidan.
- **Tonen är vardaglig, med humor, gärna mörk (ägarens beslut 2026-12-05):** skriv som en kompis i Discord, inte som
  en myndighet. Den tidigare byråkratiska tonen ("styrelsen", "protokoll", "akt", "förbundet", paragrafer, förlust
  som juridiskt ärende) är avskaffad: använd den inte. Ölskämt och galghumor om förluster, deaths och ranktapp är
  välkomna. Skämten riktas mot spel, förluster och statistik, aldrig mot grupper av människor eller någons person.
  Inga utropstecken eller smileys i regel- och hjälptext. Ändra inte tonen utan att fråga.
- Bara slash-kommandon, inga privilegierade intents. Bara `discord.Intents.default()`.
- Kommandokanal: med `COMMAND_CHANNEL_ID` stoppar `ForbundTree.interaction_check` (`bot.py`) kommandon i andra kanaler
  och svarar ephemeral med en länk (`command_channel.redirect_text`). Undantag: trådar i kanalen, DM, autocomplete och
  moderatorer (Hantera meddelanden). Nya kommandon omfattas automatiskt.
- `members.public_stats`: offentligt är standard (**ägarens beslut 2026-11-28**: statistiken är redan publik i API:et).
  Den som valt privat med `/synlighet` (`visibility_set_at` satt) får aldrig synas på hemsidan, inte ens som lagkamrat
  eller motståndare (`stats.private_member_accounts`).
- K/D, winrate och feeder kräver minst 5 matcher i rankningar (`stats.MIN_GAMES_RATE`). Feeder (`stats.gravediggers`,
  hemsidans topplista, rollen) räknar deaths **per match**, aldrig totalt: totalen vinner alltid den som spelar mest.
- Rank-roller kräver *Manage Roles* och att botens roll ligger över dem. Forum-taggar max 20 per kanal (Discord-gräns),
  vilket är färre än antalet hjältar. Tre taggar per medlem tog slut redan vid tio medlemmar (2026-12-05), så bara
  första main taggas och alla mains står i titeln (**ägarens beslut 2026-12-05**). `profile_sync._prune_tags` tar vid
  varje synk bort hero-taggar som ingen har som första main (`stats.all_main_hero_ids(top=1)`); taggar som inte heter
  som en hero rörs aldrig. Saknas en
  tagg ändå sparas inget matchande fingeravtryck, så posten försöks igen vid nästa synk. Höj `"v"` i fingeravtrycket
  (`sync_member`) när alla poster ska synkas om.
- Lägg inte till hemligheter i git: `.env` och `data/` är gitignorerade.

## Kända luckor och nästa steg

1. Rank-roller har aldrig skapats på riktigt: alla sju medlemmar är fortfarande orankade 2026-11-28 (kontrollerat
   direkt mot `/v1/players/rank`; två är mitt i kalibreringen, fem har aldrig spelat ranked). Behörigheten är
   verifierad samma dag: botens roll har Manage Roles och är serverns enda roll, så nya roller hamnar under den.
   Kontrollera första rank-rollen och första veckorotationen av prestationsroller (måndag).
2. Boten har körts mot riktiga Discord. Verifierat i databasen 2026-11-28: matchflödet har postat, sex plånböcker
   och ett vad finns, scoreboarden är fylld. Övriga nyare kommandon är bara testade mot riktigt API med mockad Discord.
3. ~~`/synlighet`~~ klart 2026-11-28 (`cogs/members.py`). Hemsidan ska hämta medlemmar via `stats.public_members()`,
   aldrig `all_members()`.
4. Hemsidan finns (2026-11-28) men har bara körts mot en kopia av databasen, inte i Docker.
5. Godkända funktionsidéer med prioritet och insats finns i `ROADMAP.md` (ny 2026-12-05; den förra är helt klar).
   Läs den innan du föreslår nya funktioner.
6. "Matcher saknas": kör `scripts/probe.py <konto-id>`. API:et är fullständigt för medlemmarna (kontrollerat med
   `force_refetch`, max 1 anrop/h per IP); det som saknas är nästan alltid Street Brawl, som filtreras medvetet.
7. "Matcher dröjer": API:et får bara matcher som någon skickar in. Utan ingest-verktyget kan det ta timmar till dygn.
   `/matchdata` (`cogs/matchdata.py`) förklarar det för medlemmarna och visar `/v1/players/{id}/ingest-status` per
   medlem. Installationslänkarna i cirkuläret är hämtade från deadlock-api.com/ingest-cache 2026-11-28.

