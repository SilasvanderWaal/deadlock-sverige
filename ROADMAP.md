# Färdplan

Godkända idéer, i den ordning de byggs. Den förra färdplanen (socialt, live, djupare statistik, återkommande
innehåll, nöje och hemsidan) är helt klar; vad som finns står i README.md och CLAUDE.md.

Insats: **S** (en kväll), **M** (några kvällar), **L** (större arbete eller kräver något annat först).

## 1. Förhandsvisa måndagen (S) ✔ (`/förhandsvisa`)

Måndag 09:00 postas veckorapporten, veckans awards, prestationsrollerna och veckopengen med nya utmaningar, i var
sin kanal. Ett moderatorkommando visar exakt vad som skulle postas och var, bara för den som frågar, och kontrollerar
att kanalerna finns och att boten har behörighet. Ändrar ingenting. Hör inte hemma i patch notes (bara för admins).

## 2. En sida per hero på hemsidan (S) ✔ (`/heroes`, `/hero/<namn>`)

`/hero/<namn>`: vilka på servern som spelar heroen, deras winrate och K/D med den, och senaste matcherna. Länkas
från hero-ikonerna på resten av hemsidan. Webbversionen av forumtaggarna, utan Discords gräns på 20. All data finns
redan i `matches` och `heroes`. Bara offentliga medlemmar, som resten av hemsidan.

## 3. Nemesis och favoritoffer (M–L) ✔ (`/nemesis`, medlemssidan, hero-sidan)

Motståndare som slagit er flest gånger, och de ni oftast besegrar, på hemsidan och i Discord. Idag vet vi bara vilka
motståndarna var i matcher som någon öppnat på hemsidan (`match_players`). För en komplett lista behöver varje ny
match hämtas (~0,6 MB kvot per match med `match_inspect`, eller billigare om bulk-metadata räcker). Räkna igenom
kvoten och verifiera med `scripts/probe.py` innan något byggs.

## 4. Inloggning med Discord på hemsidan (M, bara vid behov)

Reservplanen från 2026-12-05: om förbundet invänder mot att motståndare visas med namn läggs hemsidan bakom
inloggning med Discord (bara servermedlemmar), i stället för att dölja namnen igen. Byggs inte förrän förbundet
har svarat.
