# Running Deadwax on an old laptop

This guide covers running Deadwax at home: on an old laptop running Linux, reached from your
phone through Tailscale, with a nightly backup. It suits you and a few people you invite.
It isn't a setup for selling the app (see ROADMAP.md).

What runs where:

- the laptop: the app (`make serve`: Next.js on :8000, the API behind it on
  127.0.0.1:8001), Postgres in Docker, the Discogs serving database, the photos;
- your main PC: building the Discogs database each month (it needs ~50 GB and an hour or
  more). Only the ~13 GB serving copy goes to the laptop;
- somewhere else: the backups (an external drive or another machine).

## 1. The laptop

- **Disk:** 40 GB free or more: ~13 GB for the serving database, plus photos (a few MB
  per record), plus room for the next month's database while you swap it in. An SSD
  makes matching much faster (lots of small random reads).
- **RAM:** 4 GB works, 8 GB is comfortable.
- **CPU:** 64-bit (anything from about 2008 on). Docker, Node 26 and uv don't run on
  32-bit machines.
- **OS:** Ubuntu Server 26.04 LTS (Debian 13 works too). It's headless: no desktop, which
  leaves the RAM for Postgres and SQLite's page cache. LTS gets security updates for 5
  years.

### Installing headless

The laptop's own screen and keyboard are needed only for the install; after that you
work on it from your PC over ssh.

1. Write the Ubuntu Server ISO to a USB stick (balenaEtcher or Rufus) and boot from it.
2. In the installer, tick **Install OpenSSH server**, and set up the network. Use
   Ethernet if you can, since it's more reliable than Wi-Fi for a server. Wi-Fi works
   too: the installer asks for the network and password.
3. After the first boot, note its address (`ip a`), then from your PC: `ssh you@<ip>`.
4. Once Tailscale is up (step 2 below, with `sudo tailscale up --ssh`), use
   `ssh you@<laptop>` from anywhere on your tailnet instead of the home IP.
5. Turn the screen off when idle: add `consoleblank=60` to `GRUB_CMDLINE_LINUX_DEFAULT`
   in `/etc/default/grub`, then `sudo update-grub`. With the lid setting in step 8, the
   laptop can sit closed on a shelf.
6. Security updates without remembering: `sudo apt install unattended-upgrades`.

## 2. Install the tools

```bash
sudo apt update && sudo apt install -y git make rsync curl ca-certificates
# Docker (for Postgres): follow https://docs.docker.com/engine/install/ubuntu/, then
sudo usermod -aG docker $USER          # log out and back in afterwards
# uv (Python)
curl -LsSf https://astral.sh/uv/install.sh | sh
# Node 26 via nvm
curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/master/install.sh | bash
nvm install 26
# Tailscale
curl -fsSL https://tailscale.com/install.sh | sh && sudo tailscale up --ssh
```

## 3. The app and its data

```bash
git clone <your repo> ~/deadwax && cd ~/deadwax
make install
```

Then, from your PC (in its repo), copy the Discogs serving database and your collection:

```bash
make push-to-server HOST=you@laptop     # REMOTE_DIR=deadwax (in the home dir) by default
```

This runs `deploy/push-to-server.sh`, which copies:

- **The Discogs serving database:** the file `data/db/serving.sqlite` points to, with
  the symlink. About 13 GB; if the copy is interrupted, run it again and it carries on.
- **The collection:** the database (a Postgres dump restored into the laptop's
  Postgres, or the SQLite file, whichever the PC uses), `data/photos/` and
  `data/secret.key` (it decrypts the stored Discogs tokens). It refuses if the laptop
  already has records; `FORCE=1` replaces them.
- **`.env`:** copied with `DEADWAX_DISCOGS` pointed at the laptop's path, if the laptop
  has no `.env` yet. If it has one, the script only says what doesn't match.

The app must be stopped on the laptop while it runs (`sudo systemctl stop deadwax`). For
a new Discogs month later, `SKIP_COLLECTION=1` copies only the database (step 8).

Try it once in the foreground: `make serve`, then open `http://<laptop>:8000`. The
first start builds the web UI, so it takes a minute or two. Stop it with Ctrl-C.

## 4. Start on boot

```bash
make install-service
```

This installs the systemd units (templates in `deploy/systemd/`) and starts two of them:
`deadwax.service` (the app, restarted if it crashes, started after Docker on boot) and
`deadwax-backup.timer` / `.service` (a backup every night at 03:30, or at the next start
if the laptop was off). `deadwax-share.timer` / `.service` (the share page, step 6) is
installed but stays off until you turn sharing on. Postgres comes back on its own (`restart: unless-stopped`).
Identify jobs that were queued or running when the laptop went down resume on start.

```bash
systemctl status deadwax           # running?
journalctl -u deadwax -f           # the app's log
journalctl -u deadwax-backup       # last backups
journalctl -u deadwax-share        # share page rebuilds (step 6)
make uninstall-service             # remove the units (data is kept)
```

Run `make install-service` again if you move the folder or upgrade Node: the units hold
the PATH from install time, because systemd doesn't read your shell profile.

## 5. Reach it from your phone

```bash
sudo tailscale serve --bg 8000
```

The app is then at `https://<laptop>.<tailnet>.ts.net`: HTTPS, visible only to devices
signed in to your tailnet (install Tailscale on the iPhone), and no router ports opened.
The setting survives reboots. Add it to the home screen from Safari.

The app also listens on port 8000 on your home network. To allow only Tailscale (and ssh):

```bash
sudo ufw allow OpenSSH
sudo ufw allow in on tailscale0
sudo ufw enable
```

## 6. Sharing your collection (read-only)

To show your collection to people who aren't on your tailnet, `make share` builds a
read-only web page of it, and Tailscale Funnel puts that one folder on the internet. No
app code runs for visitors: they get plain files, with nothing to sign in to or change.
The app itself stays tailnet-only.

The page shows artist, title, year, label, catalogue number, country, the level (album
/ edition / pressing), a Discogs link and one cover thumbnail per record, with a search
box. It never shows your prices, value, grades, rating, notes, runouts, other photos,
group photos or full-size originals.

```bash
make share                                   # builds data/share/, prints the link
sudo systemctl enable --now deadwax-share.timer   # rebuild it every day
sudo tailscale funnel --bg --https=8443 "$PWD/data/share"
tailscale funnel status
```

The first `tailscale funnel` prints a link to allow Funnel for this machine in the
Tailscale admin console; open it, then run the command again. The page is then at the
link `make share` printed: `https://<laptop>.<tailnet>.ts.net:8443/<token>/`. A new
Funnel address can take a few minutes to resolve the first time.

The token in the link is the only protection: anyone who has the link can see the page,
and nobody can guess it. Search engines are asked not to index it.

- **Refresh now** (instead of waiting for the nightly rebuild): `make share`.
- **A new link** (the old one stops working): `make share SHARE_ARGS=--new-link`.
- **A different heading:** `make share SHARE_ARGS='--title "My records"'`.
- **Take it down:** `make share-off` (stops the funnel and the daily rebuild, deletes the
  page and its link).

**How often it's rebuilt:** `OnCalendar=daily` (midnight) in
`deploy/systemd/deadwax-share.timer`, plus once 5 minutes after boot. For every hour use
`hourly`; for every 15 minutes, `*:0/15`; for a set time, `*-*-* 04:00`. Edits take
effect after `make install-service`; `systemctl list-timers deadwax-share` shows the
next run, `journalctl -u deadwax-share` the last ones.

If you ran `make install-service` before sharing existed, run it again to install
`deadwax-share.timer`.

## 7. Backups

The collection database, the photos and the keys exist only on the laptop, so back them
up somewhere else. Set the destination in `.env`:

```bash
BACKUP_DEST=/media/backup/deadwax        # an external drive, mounted
# or another machine over ssh (set up a key first: ssh-copy-id user@host)
BACKUP_DEST=user@host:/backups/deadwax
BACKUP_KEEP_DAYS=14                       # database dumps kept (default 14)
```

Run it once by hand (`make backup`) to check it works. After that the timer runs it every
night. What it writes (`deploy/backup.sh`):

- `db/collection-YYYYMMDD-HHMM.sql.gz`: a Postgres dump (`.sqlite.gz` with SQLite),
  one per run, deleted after `BACKUP_KEEP_DAYS` days;
- `photos/`: a mirror of `data/photos`. A photo removed on the laptop (account deletion)
  is removed from the backup too, as the privacy page promises;
- `keys/secret.key` and `keys/env`: the Discogs token key and the settings (API keys).
  Keep the backup somewhere only you can read.

The Discogs database isn't backed up: rebuild it from the dump (`make update`,
`make thin`).

If the timer fails (destination unplugged, ssh key gone), `journalctl -u deadwax-backup`
says why; `systemctl list-timers deadwax-backup` shows the last and next run.

### Restoring

```bash
sudo systemctl stop deadwax
rsync -a "$BACKUP_DEST/photos/" data/photos/
cp "$BACKUP_DEST/keys/secret.key" data/          # and .env from keys/env if lost
# Postgres: an empty database, then the dump
docker compose up -d postgres
docker compose exec -T postgres dropdb -U deadwax deadwax
docker compose exec -T postgres createdb -U deadwax deadwax
zcat "$BACKUP_DEST"/db/collection-<latest>.sql.gz | docker compose exec -T postgres psql -U deadwax deadwax
# SQLite instead: zcat .../collection-<latest>.sqlite.gz > data/collection.sqlite
sudo systemctl start deadwax
```

(With an ssh destination, first copy the files from there with `rsync`.)

## 8. Keeping it running

- **Lid closed:** stop the laptop from sleeping. In `/etc/systemd/logind.conf`, set
  `HandleLidSwitch=ignore` and `HandleLidSwitchExternalPower=ignore`, then
  `sudo systemctl restart systemd-logind`.
- **Power cuts:** if the BIOS has "restore on AC power loss" or "power on with AC", turn it on.
- **Battery:** an old battery that's always charging can swell. Remove it if you can;
  otherwise set a charge limit if the BIOS offers one, and check it now and then.
- **Updates:** `git pull && sudo systemctl restart deadwax` (the web UI is rebuilt on
  start). Run `make install` first if dependencies changed. For the OS,
  `unattended-upgrades` (step 1) installs security fixes; run `sudo apt upgrade` now and
  then for the rest.
- **A new Discogs month:** build and thin on the PC, stop the app on the laptop, run
  `make push-to-server HOST=you@laptop SKIP_COLLECTION=1` (it moves the
  `serving.sqlite` link to the new file), start the app, and delete the old file there.
