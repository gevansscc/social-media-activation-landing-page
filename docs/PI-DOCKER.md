# Thin server Pi with Docker

This guide sets up the **server Pi** with the smallest possible Linux and runs all of GradWall in **one Docker container**. It replaces `install.sh` (README section 3, step A); everything else in the README stays the same.

**Is the server also used for other things** (Jellyfin, WordPress, other containers)? Use [SHARED-SERVER.md](SHARED-SERVER.md) instead: this guide's setup changes Docker's network settings for the whole machine.

The screen Pis don't change. They still use Raspberry Pi OS with Desktop and `deploy/setup-display.sh`, because they need a browser.

## What runs where

| On the Pi itself (the "host") | Inside the `gradwall` container |
|---|---|
| Raspberry Pi OS Lite (64-bit): no desktop, nothing extra | The Python backend (runs as a non-root user), and ffmpeg for converting videos and voice messages |
| NetworkManager: the Wi-Fi, the VLANs, handing out addresses, `gradshow.internal` | nginx: the main site (port 80) and the upload-only site (port 8080) |
| The upload network's firewall and DHCP/DNS (two small services) | |
| SSH, so you can log in | |
| Docker | |

| Kept on the Pi, outside the container | Where |
|---|---|
| Database and approved photos | `/opt/gradwall/data` |
| Moderator password (and the friendly name) | `/etc/gradwall.env` |

**Why the network stays on the Pi:** the Wi-Fi and Ethernet hardware belong to the Pi, and the upload network's firewall has to be up *before* the network comes up, even if the container is stopped or rebuilding. A guest's phone is never let through just because the container is restarting.

You can rebuild, update or delete the container at any time without losing posts, photos or settings.

## What you need

- Raspberry Pi 5 or 4 (4 GB or more) with its official power supply. A Pi 3B/3B+ also works with 1 GB.
  **Raspberry Pi 2 or older: use the README's `install.sh` instead.** Those are 32-bit, and Docker no longer supports 32-bit Raspberry Pi OS (Docker Engine 28 was the last version).
- A 32 GB or larger microSD card (A2 rated), or better, a USB SSD. SSDs survive long events and power cuts much better
- A computer with **Raspberry Pi Imager** (raspberrypi.com/software)
- For setup: an Ethernet cable into a network with internet (home or school), or a USB keyboard and HDMI screen

---

## Step 1. Flash Raspberry Pi OS Lite (64-bit)

1. Open Raspberry Pi Imager.
2. **Device:** your Pi model.
3. **Operating system:** *Raspberry Pi OS (other)* → **Raspberry Pi OS Lite (64-bit)**. It must be the 64-bit one: Docker doesn't support the 32-bit OS.
4. **Storage:** your SD card or SSD.
5. In the **customisation** steps, set:
   - **Hostname:** `gradwall-server`
   - **Username and password:** your own username (not `pi`) and a strong password
   - **Wi-Fi:** leave it blank. (Only fill it in if you'll set up over Wi-Fi at home. It's harmless at the venue.)
   - **Locale:** your time zone, and the **Wi-Fi country**. The country matters: Wi-Fi stays off without it.
   - **Remote access / SSH:** on. Best is "public-key only" with your laptop's key. A password is fine to start with.
6. Write the card, put it in the Pi, plug in Ethernet, then power.

## Step 2. Log in and update

Wait about two minutes, then from your laptop on the same network:

```bash
ssh yourname@gradwall-server.local
```

(If `.local` names don't work on your network, find the Pi's address in your router's list of devices and use `ssh yourname@<address>`.)

Bring everything up to date and reboot:

```bash
sudo apt update && sudo apt full-upgrade -y && sudo reboot
```

## Step 3. Copy GradWall onto the Pi

From your laptop, in the folder that contains `gradwall`:

```bash
scp -r gradwall yourname@gradwall-server.local:~
```

Or with a USB stick (the Lite OS doesn't open sticks by itself): plug it in, run `lsblk` to see its name (usually `sda1`), then:

```bash
sudo mount /dev/sda1 /mnt && cp -r /mnt/gradwall ~ && sudo umount /mnt
```

## Step 4. Install Docker and start GradWall

Log in again (`ssh yourname@gradwall-server.local`), then:

```bash
cd ~/gradwall && sudo ./docker/setup-pi.sh
```

It asks for the **moderator password**, then:

1. Installs Docker from Docker's official packages, plus `nftables` for the upload-network firewall.
2. Sets Docker up for this job (`/etc/docker/daemon.json`, explained below).
3. Copies GradWall to `/opt/gradwall`.
4. Builds the image and starts the `gradwall` container. The first build downloads a few hundred MB (most of it is ffmpeg, which converts videos and voice messages) and takes 5–15 minutes on a Pi 4. After that it starts in seconds, and it starts by itself at every boot.

Check it from your laptop: open `http://gradwall-server.local/display/` and `http://gradwall-server.local/admin/`.

## Step 5. Make the show network

This is the same as README section 3, steps A2 (access point) or A3 (the Pi's own Wi-Fi). The network scripts notice the Docker setup and configure the container for you.

**The access point script takes over the Pi's Ethernet port.** If you're logged in over that cable, the connection drops partway. Do this step with a keyboard and screen plugged into the Pi, or keep the script running if you get cut off:

```bash
sudo apt install -y tmux && tmux
```

```bash
sudo /opt/gradwall/deploy/setup-ap-network.sh --staff-ssid GradShow-Wall --guest-ssid GradShow-Share --guest-password 'share2026'
```

If the connection drops: set up the access point from the printed sheet, join your laptop to **GradShow-Wall**, then `ssh yourname@10.42.0.1` and `tmux attach` to see the rest of the output, including the access point setup sheet.

Then turn on HTTPS for the moderation page (README section 3, A4; the same command as without Docker):

```bash
sudo /opt/gradwall/deploy/setup-https.sh
```

Then set up the screen Pis (README section 3, B) and do the walk test (C).

---

## How it's locked down

**The host** runs as little as possible: no desktop, no extra services. Leave it that way. Use SSH keys if you can, and don't install other software on the server Pi.

**The container** (`compose.yaml`):

- Its files are **read-only**. Only `/opt/gradwall/data` can be written, plus temporary space that is wiped on restart.
- The backend runs as an unprivileged user. nginx's workers run as `www-data`.
- It drops every Linux privilege except the few nginx needs to start, and it can't gain new ones.
- It doesn't open its own ports. It uses the Pi's network directly, so the Pi's upload-network firewall protects it exactly as before.
- With HTTPS on, it sees only `/etc/gradwall/tls` (the server certificate and its key, read-only). The show CA's own key stays on the host in `/etc/gradwall/ca`.

**Docker's own settings** (`docker/daemon.json`, installed to `/etc/docker/daemon.json`):

| Setting | Why |
|---|---|
| `"iptables": false` | Normally Docker adds firewall rules that block forwarded traffic. That would cut the screens and admin laptop off from the internet the Pi shares. GradWall doesn't need Docker's networking, so it's off. |
| `"bridge": "none"` | No Docker network at all, so nothing else is listening or routing. |
| `"log-driver": "local"` | Logs are compressed and capped (15 MB), to save the SD card. |
| `"live-restore": true` | If Docker itself restarts (for example during an update), the wall keeps running. |

**One thing to know:** the Pi also answers on its *internet* connection, as it does without Docker. On a venue network jack, other people on that network could reach the password prompt of the admin page, and SSH. If you don't trust the venue network, use a phone on USB tethering for the Pi's internet instead.

## Everyday commands

Run these on the server Pi.

| To | Run |
|---|---|
| See if it's running and healthy | `sudo docker ps` |
| Watch the live log | `sudo docker logs -f gradwall` |
| Restart it | `sudo docker restart gradwall` |
| Stop / start it | `cd /opt/gradwall && sudo docker compose stop` / `... start` |
| Change the moderator password | Edit `/etc/gradwall.env` (`sudo nano /etc/gradwall.env`), then `cd /opt/gradwall && sudo docker compose up -d` |
| Install a new version of GradWall | Copy the new `gradwall` folder over (step 3), then `cd ~/gradwall && sudo ./docker/setup-pi.sh` |
| Build the afterglow archive site without the admin page | `sudo docker exec -u gradwall gradwall python3 /opt/gradwall/server/afterglow.py` (writes to `/opt/gradwall/data/afterglow/`; README section 9) |
| Back up posts, photos and settings | Automatic: a USB stick in the Pi gets a copy every 10 minutes (README, section 3 E). By hand: `sudo tar czf ~/gradwall-backup-$(date +%F).tgz /opt/gradwall/data /etc/gradwall.env` |
| Is the host helper (clock, backups, shut down) running? | `systemctl status gradwall-host.path`; its last run: `sudo journalctl -u gradwall-host -n 20` |
| Start over with no posts | `cd /opt/gradwall && sudo docker compose down && sudo rm -rf data && sudo docker compose up -d` |

**Updates:** Raspberry Pi OS Lite doesn't install updates by itself. Keep it that way during show week, so nothing restarts mid-show. A few days before, update the Pi and refresh the container's base image, then test:

```bash
sudo apt update && sudo apt full-upgrade -y
```

```bash
cd /opt/gradwall && sudo docker compose build --pull && sudo docker compose up -d
```

**No internet at the venue?** It doesn't matter: the image is already built on the Pi. Only rebuilding needs internet.

**A spare Pi:** set up a second SD card the same way and keep it in the kit. To swap, move the backup across and unpack it with `sudo tar xzf gradwall-backup-<date>.tgz -C /`, then run `cd /opt/gradwall && sudo docker compose up -d`.

## Troubleshooting

| Problem | Fix |
|---|---|
| `docker ps` shows **Restarting** | `sudo docker logs --tail 30 gradwall`. "GRADWALL_ADMIN_PASSWORD is not set" means `/etc/gradwall.env` is missing or empty: rerun `setup-pi.sh`. |
| `docker ps` shows **unhealthy** | Port 80 is probably taken by something else: `sudo ss -ltnp \| grep ':80 '`. `setup-pi.sh` turns off the Pi's own nginx and the non-Docker GradWall service. |
| The first build fails with "Temporary failure resolving" | The Pi has no internet. Check the cable, then rerun `setup-pi.sh`. |
| Screens or the admin laptop have no internet after installing Docker | `/etc/docker/daemon.json` must contain `"iptables": false`. Fix it, then `sudo reboot`. |
| Guests' phones get the upload page but uploads fail | `sudo docker logs gradwall`, and check the upload network's services: `systemctl status gradwall-guest-dns gradwall-guest-firewall`. |
| Changed `--domain` and the upload page didn't follow | Run the network script again with the new `--domain`. It updates `/etc/gradwall.env` and restarts the container. |

## Files

```
Dockerfile           the image: Debian slim + nginx + python3 + ffmpeg + GradWall
compose.yaml         how the container runs: host network, data folder, lock-down settings
.dockerignore        keeps data, docs and tests out of the image
docker/entrypoint.sh starts the backend (as non-root) and nginx; stops the container if either dies
docker/nginx.conf    nginx's main settings inside the container
docker/daemon.json   Docker settings for the Pi (no Docker firewall rules or bridge, capped logs)
docker/setup-pi.sh   installs Docker on the Pi and starts GradWall
```
