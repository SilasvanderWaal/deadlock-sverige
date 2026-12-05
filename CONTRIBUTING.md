# Bidra

Tack för att du vill hjälpa till. Pull requests tas emot med samma glädje som en win streak, alltså sällan men varmt.

## Kom igång

Du behöver Python 3.12 eller senare, en egen Discord-testbot och en egen testserver. Använd aldrig förbundets
riktiga bot-token för utveckling.

1. **Testbot:** skapa en egen Discord-applikation och bjud in den till din testserver enligt steg 1 i
   `README.md` (token, scopes och behörigheter).
2. **Koden:**
   ```bash
   git clone https://github.com/<konto>/deadlock-sverige.git && cd deadlock-sverige
   python -m venv .venv && source .venv/bin/activate      # fish: source .venv/bin/activate.fish
   pip install -r requirements.txt
   cp .env.example .env                                     # DISCORD_TOKEN och GUILD_ID för din testserver
   ```
   Med `GUILD_ID` satt dyker slash-kommandon upp direkt i stället för efter upp till en timme.
3. **Kör:**
   ```bash
   python bot.py                          # boten
   flask --app web.app run --debug        # hemsidan på http://127.0.0.1:5000
   python tests/test_all.py               # testerna (inget nätverk, ingen token)
   ```
   Din lokala databas börjar tom. Länka ditt eget Deadlock-konto med `/länka` på testservern.

`scripts/probe.py <konto-id>` skriver ut råa svar från Deadlock API. Kör den när något i API:et är oklart, i
stället för att gissa fältnamn.

## Innan du skickar en PR

- `python tests/test_all.py` går igenom. CI kör samma tester på Python 3.12.
- Ny funktion eller buggfix har ett test. Testerna använder en falsk API-klient (`FakeAPI` i testfilen), så
  inget går mot nätverket.
- Läs **`CLAUDE.md`**. Den beskriver arkitekturen och reglerna, bland annat:
  - Svenska i all text användare ser, i vardaglig ton med (gärna mörk) humor. Engelska gamingord används där
    den svenska översättningen låter konstig (feeder, stacks, winrate, hero, build, Hero damage, streak).
  - `stats.py` och `db.py` importerar aldrig `discord` (hemsidan delar dem).
  - Hemsidan läser bara `stats.site_*`, som döljer medlemmar som valt privat.
  - Kommandon läser från databasen; API-anrop görs av bakgrundsjobben.
- **Databasändringar:** lägg till nya tabeller i `SCHEMA` och nya kolumner som migrering i `db.init()`. Ta inte
  bort eller döp om kolumner: en äldre version ska kunna köra mot en nyare databas vid tillbakarullning.
- **Deadlock API:s kvot** delas av alla som kör från samma IP. Nya bakgrundsanrop ska batchas och motiveras i PR:en.
- Hemligheter (`.env`) och databaser (`data/`, `*.db`) checkas aldrig in.
- `ROADMAP.md` listar godkända idéer. Föreslå gärna nya i en issue innan du bygger något större.

## Vad som händer efter merge

Merge till `main` bygger en ny avbild som förbundets server hämtar inom några minuter. Det som slås ihop går
alltså i drift direkt, vilket är skälet till att `main` kräver gröna tester och en granskning.
