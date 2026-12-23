# GradWall on a machine that runs other things (Mac mini, home server)

This guide runs GradWall's Docker edition on an **Ubuntu machine you also use for other things**: a test bench with Jellyfin, a web-dev server, WordPress or Shopify containers, Python scripts. It was written for a 2018 Intel Mac mini running Ubuntu Server (no desktop), but any 64-bit Ubuntu or Debian machine works.

It replaces the server Pi (README section 3, step A). The access point, the screens, the admin page and the rest of the README stay the same.

If the machine does nothing but GradWall, use a Pi and [PI-DOCKER.md](PI-DOCKER.md) instead: that one is simpler.

## How it stays out of the way

| | On a dedicated server Pi | On this shared machine |
|---|---|---|
| The show network | the Pi's Ethernet port | **a port of its own: a USB or Thunderbolt Ethernet adapter** (the "show port") |
| Your home network and other services | (none) | untouched: same port, same addresses, same Docker settings |
| GradWall answers on | ports 80, 443, 8080 | only on the show's addresses (10.42.0.1 and 10.43.0.1), plus `http://<machine>:8090` for testing at home |
| NetworkManager | runs the whole Pi | runs the show port only, and ignores every other port |
| Docker's settings | changed for GradWall (no bridge) | left alone; two firewall rules let the show's screens reach the internet |
| Shut down button on the admin page | yes | no (it would stop your other services too) |
| USB backups | any USB stick | only a stick **named GRADWALL**, so it never writes to your other drives |

Ports 80, 443 and 8080 on your home address stay free, so WordPress, a dev server or anything else can keep using them at home. **During the show** nothing else may use those ports on every address. `--check` (below) tells you what to stop.

## What you need

- The machine, running **Ubuntu Server 22.04 or newer** (64-bit), with its built-in Ethernet on your home network.
- **A USB or Thunderbolt gigabit Ethernet adapter**, used only for the show. Any adapter with a Realtek RTL8153 or ASIX AX88179 chip works with Ubuntu as is (most $15–25 USB-C or USB-A gigabit adapters). This is the **show port**. It goes to the access point, and **never into your home network**: it hands out addresses.
- The access point and PoE injector from the README (section 2, Hardware).
- For backups: a USB stick **renamed GRADWALL** (on a Mac: Finder, click the name; on Windows: right-click, Rename).
- Another computer to log in from (SSH), since the machine has no desktop.

**Mac mini 2018 notes:** it has Apple's T2 chip. Ubuntu runs on it (you already have it running), but the built-in **Wi-Fi often doesn't work under Linux**, so GradWall here always gets its internet from a cable, never from Wi-Fi. The built-in Ethernet and USB-C/Thunderbolt adapters work fine.

---

## Step 1. Find the machine and log in

Without a screen attached, find its address one of these ways:

- **Your home router's app or web page**, under connected devices / clients / DHCP leases. Look for the machine's name (often `ubuntu` or what you named it).
- **From your laptop**, if the router lets devices find each other by name:

  ```bash
  ping -c 2 macmini.local
  ```

  (Replace `macmini` with the machine's name. If no reply, use the router's list.)
- **Plug in a screen and keyboard once**, log in, and run:

  ```bash
  hostname -I
  ```

  The first number (like `192.168.1.40`) is its address.

Then log in from your laptop (Mac Terminal, Windows PowerShell or Linux terminal):

```bash
ssh yourname@192.168.1.40
```

Use your own user name and the address you found. If SSH is refused, on the machine itself: `sudo apt install openssh-server`.

**Tip:** give it a fixed address in your router (often called "DHCP reservation"), so the address never changes.

## Step 2. Get GradWall onto it

The repository is private, so either:

- **Clone it** (GitHub asks for your user name and a personal access token, not your password):

  ```bash
  git clone https://github.com/gevansscc/social-media-activation-landing-page.git gradwall
  ```

- **Or copy it from your laptop** (run on the laptop, in the folder that holds `gradwall`):

  ```bash
  scp -r gradwall yourname@192.168.1.40:
  ```

Then, on the machine:

```bash
cd gradwall
```

## Step 3. Plug in the show adapter and find its name

Plug the USB/Thunderbolt Ethernet adapter in (no cable needed yet), then:

```bash
sudo ./docker/setup-shared.sh --list-ports
```

You get something like:

```
  PORT               MAC                 CABLE  ADDRESS                  NOTE
  enp4s0             a8:60:b6:xx:xx:xx   yes    192.168.1.40/24          your home network (internet): never the show port
  enx00e04c680001    00:e0:4c:68:00:01   no     -                        free: can be the show port
```

The adapter is the one marked **free**, usually `enx` followed by 12 letters and digits. Write its name down.

## No adapter yet? Try it at home first

You can test everything except the show network with just the machine's own port:

```bash
sudo ./docker/setup-shared.sh --home-only
```

It asks for the moderator password, installs Docker if missing, builds GradWall and prints the addresses (`http://<machine>:8090/admin/`, `/display/`, `/submit/`, `/listen/`). GradWall answers only on port 8090, so WordPress or anything else on ports 80 and 8080 keeps running. It doesn't touch your network settings, install NetworkManager or add firewall rules (except opening port 8090 if ufw is on). Then skip to step 5.

When the adapter arrives, plug it in and run step 3 and step 4 as written. Your posts, photos and settings stay. From then on GradWall also needs ports 80 and 8080 on the show's addresses, so step 4 lists anything that would be in the way (usually a container to stop during the show).

## Step 4. Set it up

```bash
sudo ./docker/setup-shared.sh --show-port enx00e04c680001 --staff-ssid GradShow-Wall --guest-ssid GradShow-Share --guest-password 'share2026'
```

Use your adapter's name and your own Wi-Fi names and upload password. It asks for the **moderator password**, then:

1. checks the show port is really free (it refuses your home port, or a port that already has an address);
2. installs NetworkManager (for the show port only), nftables and, if missing, Docker;
3. builds and starts the GradWall container (`/opt/gradwall`; posts and photos live in `/opt/gradwall/data`);
4. adds the two firewall rules that let the staff network through Docker's firewall (and, if you use ufw, opens the show network and the test port);
5. sets up the host helper (clock, USB backups to GRADWALL, no shut down);
6. makes the show's two networks on the show port, and prints the access point settings;
7. checks for anything that would get in the way, and prints the test address.

Building the container takes a few minutes the first time. GradWall then starts by itself at every boot, like your other containers.

Options:

| Option | What it does |
|---|---|
| `--home-port 8090` | test address on your home network (`0` turns it off) |
| `--domain gradshow.internal` | the show's friendly address |
| `--guest-vlan 20` | the upload Wi-Fi's VLAN (must match the access point) |
| `--guest-open` | upload Wi-Fi without a password (instead of `--guest-password`) |

## Step 5. Try it at home

On any device on your home network:

- `http://192.168.1.40:8090/admin/`: the moderation page
- `http://192.168.1.40:8090/display/`: the wall

(Use the machine's address.) This test address is plain http, even if you turn on HTTPS: it's only for trying things at home. At the show everyone uses `http://gradshow.internal/` on the staff Wi-Fi.

**The voice booth at home:** browsers only allow the microphone on https pages or on `localhost`, and GradWall only opens the booth to the staff network or to the machine itself. So reach it through an SSH tunnel from your laptop:

```bash
ssh -L 8787:127.0.0.1:8090 yourname@192.168.1.40
```

Leave that window open, and open `http://localhost:8787/listen/?booth=1` on the laptop. If the booth stays closed, the yellow bar at the top says why.

**HTTPS (optional):** `sudo /opt/gradwall/deploy/setup-https.sh`, as in README section 3, A4.

**From anywhere (optional):** `sudo /opt/gradwall/deploy/setup-tailscale.sh` publishes GradWall to your own Tailscale devices only, with real HTTPS: moderate from your phone, or load posters and projector slides from home. See README section 5, "Moderating from anywhere". It works the same in home-only mode and at the show.

---

## Before each show (and after you've used the machine for other things)

```bash
sudo /opt/gradwall/docker/setup-shared.sh --check
```

It lists anything that would clash with the show, for example:

```
  !! Container "wordpress" publishes port 80 on every address: GradWall can't start next to it (and it would take the show's traffic).
     Before the show:  sudo docker stop wordpress
```

Stop what it lists, then run `--check` again until it says **Nothing in the way**. Then restart GradWall so it picks the ports back up:

```bash
cd /opt/gradwall && sudo docker compose restart
```

Why: Linux doesn't let two programs share a port when one listens on every address, so whichever starts second fails. WordPress, Shopify dev or a web server on port 80, 443 or 8080 has to be stopped for the show. Jellyfin (port 8096) and dev servers on other ports (3000, 5173, 8000...) don't clash and can keep running, but stop what you don't need: the machine's power is better spent on the show.

**Containers with `restart: always`** come back every time Docker restarts (for example after a reboot). For the show weekend, switch them to come back only when you start them:

```bash
sudo docker update --restart unless-stopped wordpress
```

Then `sudo docker stop wordpress` keeps it stopped across reboots.

## At the show: cables

| Port on the machine | Goes to |
|---|---|
| **Show adapter** (USB/Thunderbolt) | the show's switch, which feeds the access point and the wired screens ([Wiring the screens](NETWORK-TRAFFIC.md#wiring-the-screens)); or, with every screen on Wi-Fi, straight to the PoE injector's data-in port |
| **Built-in Ethernet** | the venue's network jack, or a travel router / phone hotspot with Ethernet, for internet (Bluesky, Mastodon, Instagram) |

If there's no internet at the venue, uploads, moderation and the screens still work; only the hashtag sources stop.

Joining a venue Wi-Fi for internet (`--uplink-ssid` on the Pi) isn't offered here: on this machine it would change your home network settings, and the Mac mini's Wi-Fi rarely works under Linux anyway.

**Never plug the show adapter into your home network.** It hands out 10.42.0.x addresses, which would confuse your other devices. Unplug it (or just leave its cable out) when you're not at the show; nothing breaks while it's unplugged.

## What's different from the Pi

- **No shut down button.** The admin page shows how to stop GradWall instead. To stop it on the machine:

  ```bash
  cd /opt/gradwall && sudo docker compose stop
  ```

  `sudo docker compose start` starts it again. To power the machine off: `sudo poweroff`.
- **Backups only to a USB stick named GRADWALL.** Other drives plugged into the machine are never touched. The admin page says so if the stick isn't named right.
- **The clock:** the machine keeps time on its own battery, and sets it from the internet when it has internet. The admin page's clock fix only runs when the clock hasn't been set from the internet.
- **Updating GradWall:** get the new version (step 2) and run step 4's command again. Posts, photos and settings are kept.

## Everyday commands

| What | Command |
|---|---|
| Is it running? | `sudo docker ps` (look for `gradwall ... (healthy)`) |
| Live log | `sudo docker logs -f gradwall` |
| Restart | `cd /opt/gradwall && sudo docker compose restart` |
| Clashes | `sudo /opt/gradwall/docker/setup-shared.sh --check` |
| Who's on the staff network | `cat /var/lib/NetworkManager/dnsmasq-*.leases` |
| Undo the show setup | `sudo /opt/gradwall/docker/setup-shared.sh --remove` (keeps posts and photos in `/opt/gradwall/data`) |

## Troubleshooting

| Problem | Fix |
|---|---|
| `gradwall` keeps restarting; the log says **Address already in use** | Something else has port 80, 443 or 8080 (or 53) on every address. Run `--check` and stop what it lists, then `sudo docker compose restart` in `/opt/gradwall`. |
| `gradwall` keeps restarting; the log says **Cannot assign requested address** | The setting that lets GradWall listen on the show addresses while the adapter is unplugged is off. `sudo sysctl --system`, then check `sysctl net.ipv4.ip_nonlocal_bind` says `= 1`, then restart GradWall. |
| Screens and the admin laptop get an address but no internet | Is the built-in port cabled to the venue's internet? Then `sudo systemctl restart gradwall-forward` and check `sudo iptables -S DOCKER-USER` shows two lines with the show port's name. |
| Nothing gets an address on the show Wi-Fi | Is the adapter plugged in, and is it the same one? A different adapter has a different name: run step 3 and step 4 again with the new name. Also check the access point is in bridge mode with DHCP off (README, Troubleshooting). |
| Setup says the show port "is set up in netplan" | Ubuntu's network settings (`/etc/netplan/*.yaml`) grab every port named `en*`. Change that rule to your home port's name only, `sudo netplan apply`, then run step 4 again. |
| Setup stops with `mkdir /opt/gradwall: read-only file system` | Docker is the Snap version (Ubuntu Server's installer offers it), which can't see `/opt`. Update (`git pull`) and run the setup again: it now keeps GradWall's data in `/var/snap/docker/common/gradwall-data`, with `/opt/gradwall/data` pointing there. Don't `snap remove docker` without backing that folder up first. |
| Setup says `GradWall did not come up` with `exec /sbin/docker-init: operation not permitted` | Also Snap Docker: its sandbox won't start a container that has `no-new-privileges` set. Update (`git pull`) and run the setup again: it now leaves that one setting off on Snap Docker (the rest of the lock-down stays). |
| `http://<machine>:8090` doesn't open at home | Check `sudo docker ps` shows `gradwall` as healthy. A firewall other than ufw needs port 8090 opened. Or you set `--home-port 0`. |
| Admin page says the backup stick isn't named GRADWALL | Rename the stick to GRADWALL on any computer, and plug it back in. |

## Files

```
docker/setup-shared.sh        this setup: --list-ports, --show-port ..., --check, --remove
docker/nginx-sites.sh         writes the nginx sites at container start (which addresses and ports to answer on)
docker/shared-forward.sh      the two firewall rules for the staff network (add / del)
docker/gradwall-forward.service   puts those rules back whenever Docker starts
/etc/gradwall/shared.conf     the show port's name (written by setup-shared.sh)
/etc/gradwall.env             moderator password, and the show addresses for nginx
```
