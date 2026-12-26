# Nytt i boten och på hemsidan

Boten postar varje ny rubrik nedan i `CHANGELOG_CHANNEL_ID` när den startar. Nyast överst. En rubrik är
`## ÅÅÅÅ-MM-DD: Titel`, och punkterna under den blir inlägget. Ändra inte en rubrik som redan är postad:
en ändrad rubrik räknas som ny och postas igen.

## 2026-12-26: Noll deaths betyder noll deaths

- Matchsidan på hemsidan kunde lägga till en death eller kill som aldrig hände när någon hade noll av något. 16/0/22 blev 16/1/22, och det enda felfria matchen du spelat i år såg ut som vilken match som helst. Nu står samma siffror på matchsidan som i hero-listan och i Wrapped.

## 2026-12-26: Matchhjälpen tål ett trött API

- Matchhjälpen på hemsidan frågar nu om en fiende i taget i stället för alla på en gång, precis som `/counters`. Svarar inte Deadlock API om någon av dem får du ett build mot resten, och sidan säger vem som saknas. Förut dog hela sidan, ungefär samtidigt som du.
- Sidan ger upp efter högst 20 sekunder och tar äldre siffror om de finns. Det du slår upp i Matchhjälpen går sedan direkt i `/counters`, och tvärtom.

## 2026-12-26: Deadlock Wrapped

- Deadlock Wrapped är här: ditt år i siffror på hemsidan. Timmarna du aldrig får tillbaka, din mest spelade hero, årets nemesis, längsta loss streaken, värsta matchen och en titel du inte bett om. Länken ligger överst på startsidan i december och januari.
- **/wrapped** visar samma sak i Discord. Välj en medlem för att se någon annans elände, eller ett tidigare år om du tror att det var bättre förr.
- 2026 räknas om efter varje match fram till nyår. Det finns alltså fortfarande tid att göra det värre.

## 2026-12-26: Optimala builds med lite mindre självbedrägeri

- Optimala builds jämför nu items med andra items i samma tier som köps ungefär lika sent. Förut såg billiga items som köps efter 25 minuter ut som mirakelkurer, men det enda de bevisade var att matchen inte redan var förlorad. Bullet Lifesteal på Infernus gick till exempel från +3,2 till +1,5.

## 2026-12-20: /counters, nu utan kafferast

- `/counters` kunde stå och tänka i fyra minuter när Deadlock API var segt och sedan ge upp ändå. Nu frågar boten bara om fienden du valt, vilket är mycket lättare, och ger upp efter några sekunder. Har den räknat på samma matchup förut får du de siffrorna i stället för ett felmeddelande.

## 2026-12-20: /counters

- Nytt kommando: `/counters hero fiende`. Välj heroen du spelar och heroen som förstör din match, så får du upp till fem items som går bättre än vanligt mot just den. Välj rankspann om du vill. Samma siffror som counters i Matchhjälpen på hemsidan, nu utan att du behöver alt-tabba mitt i en death.
- Counters räknar nu bort hur matchupen går i stort. Förut blev listan tom mot alla heroes du redan har svårt mot, för då går ju allt sämre, och full av skräp mot dem du ändå vinner mot. Lite pinsamt för en ruta vars enda jobb är svåra matchups.

## 2026-12-13: Counters

- Matchhjälpen har fått en ruta med counters: för varje fiende visas upp till tre items som vinner mer mot just den heroen än de brukar göra, till exempel "+6 pp". Statistik, inte facit, men bättre än att köpa samma build som du tappade med förra matchen.
- Startsidan visar nu all time från början, samma siffror som på medlemssidan. 7 och 30 dagar finns kvar i flikarna. Det var aldrig siffrorna som var fel, bara perioden, men det tröstar inte den som trodde sig ha fler vinster.

## 2026-12-13: Snabbare Matchhjälpen

- I Matchhjälpen trycker du nu på hero-ikoner i stället för att leta i listor. Först din hero, sedan fienderna, sist ditt lag. Tryck på en vald hero för att ta bort den. Går fortare än du hinner respawna, och det säger en del.

## 2026-12-13: Flikar som får plats

- Flikarna för period på startsidan och hero-sidorna heter "7 dagar", "30 dagar" och "All time" på telefonen, så att de får plats på en rad. Rankflikarna för optimal build blir "Alla", "Låg", "Mellan" och "Hög", med ikonen för spannets lägsta rank, så att du ser att "Mellan" betyder Emissary och uppåt. På datorn står rank-namnen som förut, nu också med ikon.

## 2026-12-13: Smalare meny på telefonen

- Menyn på hemsidan tar nu två rader på telefonen i stället för tre. Ljust och mörkt läge är en liten ikon bredvid loggan, och Matcher är en vanlig länk där. Mer plats för statistiken, som du ändå inte ville se.

## 2026-12-13: Builds

- Ny sida **Builds** på hemsidan. Gör ett eget build i byggaren, tryck på **Kopiera build** och klistra in det i spelet. Nu finns det ingen ursäkt för att köpa samma tre items varje match.
- **Optimal build** för varje hero: de items som vinner mest jämfört med andra items i samma tier, ur alla matcher i Deadlock API, med val av rankspann. Statistiken kan tyvärr inte spela åt dig.
- **/build-spara** sparar ett build från byggaren med ditt namn på. **/builds** visar vad folk har sparat, och **/build-ta-bort** tar bort dina egna när du inser vad du gjort.
- Sidan **Items** visar allt i shoppen, per slot och tier.
- **Matchhjälpen** för telefonen mitt i matchen: fyll i din hero och fienderna, så får du ett build som vinner mot just dem, plus vad fienderna och ditt lag brukar köpa. Funkar bäst medan du väntar på respawn, vilket du gör ofta.

## 2026-12-13: Mot oss, en match i taget

- På en motståndares sida på hemsidan står varje match nu en gång, med alla ni som var med, i stället för en rad per person. Fyra av er som förlorade mot samma Haze blir en förlust, inte fyra.
- Överst syns vem av er som mött spelaren och hur det gick, så det är tydligt vem som ska skämmas.
- **/spelare** i Discord visar samma sak.

## 2026-12-11: Fler sätt att bli pank

- **/satsa** tar nu över/under på deaths, kills och matchlängd, inte bara vinst eller förlust. Linjen sätts efter personens egna matcher, så du bettar mot formen, inte mot en gissning.
- **/odds** visar linjerna och oddsen för någons nästa match innan du slänger pengarna.
- Du får inte betta på att du själv dör mycket eller får få kills. Feeda gratis som alla andra.

## 2026-12-05: Bäst mot och sämst mot

- Varje hero-sida på hemsidan visar vilka heroes den är bäst och sämst mot, när någon här spelar den. Nu finns det siffror på varför din Haze aldrig vinner mot Seven.
- **/hero** visar samma sak i Discord. Lägg till en medlem för att se bara deras matcher.

## 2026-12-05: Nemesis

- **/nemesis** visar vilka heroes som äger er, och vilka ni äger. Rat King har vunnit 27 av 38 mot er. Ni vet vem ni är.
- Möter ni samma spelare flera gånger syns de också, som nemesis eller favoritoffer. Det händer mer sällan än man tror.
- Medlemssidan på hemsidan visar din personliga nemesis, och varje hero-sida visar hur det har gått mot den heroen.

## 2026-12-05: Varför fick jag den här rollen?

- Veckans roller säger nu varför du fick dem, till exempel "Feeder: flest deaths per match, 8.2 i snitt på 16 matcher". Ingen kan längre skylla på en bugg.

## 2026-12-05: Heroes på hemsidan

- Ny sida **Heroes** på hemsidan: alla heroes ni har spelat, med winrate och hur många som spelar dem. Längst ner de ingen har rört, av goda skäl.
- Varje hero har en egen sida med vem som spelar den, hur det går och de senaste matcherna.
- Klicka på en hero-ikon var som helst på hemsidan för att komma dit.

## 2026-12-05: Mains i forumtitlarna

- Profilforumet fick slut på taggar vid tio medlemmar. Nu står alla tre mains i titeln, till exempel "Delta · Bebop, Seven, Venator". Sök på en hero i forumet för att hitta alla som spelar den.
- Bara första main är tagg, så filtret i forumet fungerar igen.

## 2026-12-05: Fiender med namn, ny matchsida och mindre byråkrati

- Boten har slutat låta som Skatteverket. Samma statistik, mer galghumor.
- **Feeder** räknas nu på deaths per match, inte totalt. Att spela mest är inte längre samma sak som att dö mest.
- **Kopiera build** på hemsidans matchsida: klistra in i spelets Build Editor och spela som någon som vet vad de gör.
- Motståndare har namn på hemsidan. Klicka på en för att se rank, heroes och hur det har gått mot er.
- **/spelare** slår upp vem som helst, med konto-ID, Steam-namn eller Steam-länk (även /id/-länkar).
- Kommandon körs i kommandokanalen. Försöker du någon annanstans får du en länk dit.
- Veckorapport, awards, bets och veckans roller har fått egna kanaler. Veckans awards postas varje måndag, med en kort förklaring per award.
- Profilforumet rensar gamla hero-taggar, så alla får sina tre mains.
- Ny sida på hemsidan: **Senaste matcher**, guldknappen uppe till höger. Klicka på en match för allt.
- "Stack" är borttaget. **/stacks** heter nu **/duos**, och fyra till sex personer är Kvartetten, Kvintetten och Sextetten.
- "Spelar ofta med" syns direkt på medlemssidan i stället för längst ner.
