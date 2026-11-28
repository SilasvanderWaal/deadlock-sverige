# Drift i Proxmox (LXC)

Flödet: PR → tester i GitHub Actions → merge till `main` → avbild publiceras på `ghcr.io` → LXC:n hämtar den
inom fem minuter, tar en säkerhetskopia och startar om. LXC:n gör bara utgående anrop; inget behöver öppnas in.

```
utvecklare ──PR──▶ GitHub ──CI (tester)──▶ merge ──▶ ghcr.io/…:latest ◀──hämtar var 5:e min── LXC (bot + hemsida)
```

## 1. Skapa LXC:n

I Proxmox: *Create CT* med Debian 12-mallen.

| Inställning | Värde |
|---|---|
| Unprivileged | Ja |
| Features | `nesting=1`, `keyctl=1` (krävs för Docker i LXC) |
| CPU / RAM / disk | 1 kärna, 1 GB, 8 GB räcker gott |
| Nätverk | Statisk IP eller DHCP-reservation, så att hemsidan har en fast adress |

Features kan också sättas från Proxmox-värden: `pct set <id> -features nesting=1,keyctl=1`.

Docker i en oprivilegierad LXC fungerar bra för det här, men Proxmox rekommenderar officiellt en VM för Docker.
Krånglar det efter en Proxmox-uppgradering är en liten Debian-VM med samma steg nedan alternativet.

## 2. Installera Docker och hämta koden

I LXC:n, som root:

```bash
apt update && apt install -y ca-certificates curl git
curl -fsSL https://get.docker.com | sh
git clone https://github.com/<konto>/deadlock-sverige.git /opt/deadlock-sverige
cd /opt/deadlock-sverige
cp .env.example .env && nano .env    # DISCORD_TOKEN, GUILD_ID, kanaler, FORBUND_IMAGE=ghcr.io/<konto>/deadlock-sverige
```

**Privat repo:** kloning kräver en *deploy key* (Settings → Deploy keys, bara läsrätt) och avbilden kräver
inloggning med en token som bara har `read:packages`:
`echo <token> | docker login ghcr.io -u <konto> --password-stdin`.
Publikt repo behöver ingetdera. Paketet på ghcr.io ärver inte alltid repots synlighet: kontrollera under
*Packages → Package settings* efter första bygget.

## 3. Flytta över databasen

Databasen innehåller medlemmar, plånböcker, vad och historik. Kopiera den från maskinen där boten körs idag,
**efter att boten där stoppats**, så att den inte skriver under kopieringen:

```bash
scp data/forbund.db root@<lxc-ip>:/opt/deadlock-sverige/data/forbund.db
```

Kör aldrig två botar med samma token samtidigt: Discord accepterar det, men båda svarar och båda postar.

## 4. Starta och aktivera automatiken

```bash
cd /opt/deadlock-sverige
deploy/update.sh                                     # första starten
cp deploy/systemd/deadlock-sverige-* /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now deadlock-sverige-update.timer deadlock-sverige-backup.timer
docker compose -f compose.prod.yml logs -f bot      # följ loggen
```

## Vardagen

| Vad | Hur |
|---|---|
| Se loggar | `docker compose -f compose.prod.yml logs -f bot` (eller `web`) |
| Uppdatera nu, utan att vänta | `systemctl start deadlock-sverige-update` |
| Senaste uppdateringarna | `journalctl -u deadlock-sverige-update -n 50` |
| Backa till en tidigare version | Sätt `FORBUND_TAG=<kort sha>` i `.env` och kör `deploy/update.sh`. Töm den för att följa `main` igen. |
| Återställa databasen | Stoppa (`docker compose -f compose.prod.yml stop`), kopiera en fil från `data/backups/` till `data/forbund.db`, starta. |
| Säkerhetskopia nu | `deploy/backup.sh manuell` |

Säkerhetskopiorna ligger i samma LXC. Kör även Proxmox egen backup (*Datacenter → Backup*) av containern till
en annan disk eller en Proxmox Backup Server, annars försvinner allt med disken.

En tillbakarullning av koden rullar inte tillbaka databasen. Migreringar i `db.init()` lägger bara till tabeller och
kolumner, så en äldre version kan oftast köra mot en nyare databas. Annars: återställ kopian märkt `pre-deploy`.

## Hemsidan utåt

`compose.prod.yml` publicerar hemsidan på port 8000 i hemnätverket. För att nå den utifrån, välj en:

- **Cloudflare Tunnel** (`cloudflared` i LXC:n eller i en egen): ingen port öppnas i routern, HTTPS ingår.
  Enklast om domänen redan ligger hos Cloudflare.
- **Omvänd proxy** som redan finns i homelabbet (Caddy, Nginx Proxy Manager, Traefik) med HTTPS, som pekar på
  `http://<lxc-ip>:8000`.

Exponera inte port 8000 direkt mot internet: gunicorn ska ha en proxy framför sig.

## Testmiljö (valfritt, senare)

För att prova en PR mot riktiga Discord före merge: en andra LXC (eller en andra compose-katalog) med en egen
testbot, egen testserver och `FORBUND_TAG` satt till PR:ens commit. Bygg avbilden lokalt där med
`docker compose build`, eftersom CI bara publicerar från `main`.
