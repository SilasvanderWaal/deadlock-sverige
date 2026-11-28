## Vad och varför

<!-- Vad ändras, och vilket problem löser det? Länka en issue om det finns en. -->

## Så har det testats

- [ ] `python tests/test_all.py` går igenom
- [ ] Nytt eller ändrat beteende har ett test
- [ ] Provat mot en testbot på en testserver (om det rör Discord)

## Att granska särskilt

- [ ] Databasändring: bara nya tabeller/kolumner, med migrering i `db.init()`
- [ ] Nya anrop mot Deadlock API (vilka, hur ofta)
- [ ] Ny text för användare följer tonen i `CLAUDE.md`
