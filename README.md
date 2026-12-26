# GradWall: hashtag wall for the Grad Show

A live, moderated "living billboard" for the graphic design grad show. It runs on a Raspberry Pi with nginx and has three pages:

| Page | Address | Who uses it |
|---|---|---|
| **The wall** | `http://<pi>/display/` | The projector (1920×1080) or the portrait slide screen (1080×1920) |
| **Moderation** | `http://<pi>/admin/` | Staff. Password protected. Approve, reject or pin posts, and change settings |
| **Phone upload** | `http://<pi>/submit/` | Guests who scan the QR code on the wall |
| **Listening station** | `http://<pi>/listen/` | A screen with headphones where guests hear the voice messages (optional) |
| **Afterglow** | built from the admin page after the show | A website of everything from the show, to put online or hand out (section 9) |

**Nothing appears on the wall until a person approves it.**

```
 Instagram ┐
 Bluesky   ├─► Python backend ──► Pending ──(moderator approves)──► Wall
 Mastodon  │   (polls the hashtag,    ▲
 QR upload ┘    saves photos, videos   admin page
                and voice messages)
```

- **No internet needed during the show** for the wall itself. Fonts, the QR library and every approved photo, video and voice message are stored on the Pi. If the venue internet drops, the wall keeps playing; only new social posts pause.
- **No extra software** beyond `nginx` and the `python3` that ships with Raspberry Pi OS. No pip, no Node, no database server (it uses SQLite).

---

## 1. Try it on a laptop first (2 minutes)

```bash
cd gradwall
```

```bash
python3 server/app.py --seed-demo
```

```bash
python3 server/app.py --static
```

Open <http://localhost:8787/display/> and <http://localhost:8787/admin/>.
`--seed-demo` adds 8 sample posts (6 approved, 2 pending). To start clean later, delete the `data/` folder.
Needs Python 3.8 or newer (`python3 --version`); nothing else to install.
The guest upload page is <http://localhost:8787/submit/>, and the listening station <http://localhost:8787/listen/>. If a page shows `{"error":"Not found"}`, the server was started without `--static`: stop it (`Ctrl+C`) and start it again with `--static`.

## 2. The show network

The screens sit 50–100 ft apart, on a private show network: **cabled to a switch** where a cable can reach (recommended), or over Wi-Fi. **A Wi-Fi access point on a stand** broadcasts the Wi-Fi for staff and guests, and the **server Pi** sits behind the access point as the router and gatekeeper: it hands out every address, answers `gradshow.internal`, shares the internet, and seals off the guest upload network. The access point only does the radio work, which is what it's good at.

```
                                   internet
                                      │  USB-Ethernet adapter into a venue jack · phone on USB tethering · or venue Wi-Fi
                              ┌───────┴────────┐
                              │   SERVER PI     │  nginx + GradWall, polls Instagram/Bluesky/Mastodon
                              │   10.42.0.1     │  router, DNS and firewall for both networks
                              └───────┬────────┘
                                      │  one Ethernet cable (built-in port), up to 300 ft
                              ┌───────┴────────┐
                              │  PoE injector   │  powers the access point over the same cable
                              └───────┬────────┘
                                 ┌────┴────┐
                                 │   AP    │  on a stand, 8–10 ft up, central
                                 └────┬────┘
            )))  Wi-Fi 1 "GradShow-Wall" (staff)          )))  Wi-Fi 2 "GradShow-Share" (upload)
   ┌──────────────┬──────────────┬──────────────┐        ┌────────────────────┐
   │ Projector Pi │ Vertical Pi 1│ Vertical Pi 2│ Admin  │ Guests' phones      │
   │ 1920×1080    │ 1080×1920    │ 1080×1920    │ laptop │ upload page only    │
   └──────────────┴──────────────┴──────────────┘        └────────────────────┘
```

**Network map** for this setup (Mac mini, wired screens, LAPN300): [docs/network-map.html](docs/network-map.html), with every device's address and the switch's port settings. Open it in a browser; it prints too.

- People use **`http://gradshow.internal`**: the wall at `/display/`, moderation at `/admin/`. The server Pi's own DNS answers that name for everything on the show network; nothing outside the network can look it up. `http://10.42.0.1` always works as a fallback.
- The screen Pis use the IP address (`10.42.0.1`) directly. Nobody reads their address bar, and skipping the name lookup removes one thing that could fail.
- The admin laptop joins the staff Wi-Fi. It also gets internet through the server Pi, so "original ↗" links open, though it doesn't need internet to moderate.
- **Wired screens** (recommended, and a must with a 2.4 GHz-only access point such as the Linksys LAPN300): put a switch between the server and the access point, and cable each screen into it. They're on the staff network, just like on GradShow-Wall. The diagram above shows the all-Wi-Fi version; [docs/NETWORK-TRAFFIC.md](docs/NETWORK-TRAFFIC.md#wiring-the-screens) has the wired one, which switch to buy and how to set it up.
- **The two Wi-Fi names travel down one cable** as two separate networks (the upload one is tagged *VLAN 20*). The Pi keeps them apart, so the access point never decides who can reach what. Section 6 has the details.
- **If the internet drops**, the wall keeps playing and moderation keeps working. Only new social posts wait, and they're picked up when the connection returns.

**Two ways to broadcast the Wi-Fi.** Both use the same screens, addresses and admin page, so you can switch on the day.

| | Access point (recommended) | The Pi's own Wi-Fi |
|---|---|---|
| Range | Covers a gallery from one stand, through a crowd | Fine at 50–100 ft in clear line of sight; crowds and partitions cut it down |
| Phones on the upload Wi-Fi | Dozens | A handful, and needs a USB Wi-Fi adapter |
| Extra gear | Access point, PoE injector, stand, cable (about $100–150) | Nothing, or a $25 USB adapter |
| Set up with | `deploy/setup-ap-network.sh` | `deploy/setup-hotspot.sh` |
| Good for | The show | Testing, small rooms, Plan B |

### Hardware

| Role | Recommended |
|---|---|
| Server Pi | Pi 5 or Pi 4 with 4 GB or more, official power supply. **A Pi 2B also works** with the access point setup and `install.sh` (not Docker): it has no built-in Wi-Fi, so it needs the access point, plus a USB-Ethernet adapter or a tethered phone for internet |
| Access point | A business-style PoE ceiling/wall access point that can run **without a cloud controller**, for example a TP-Link Omada EAP (standalone mode) or a Grandstream GWN. Wi-Fi 6, dual band. See the checklist below |
| PoE injector | Match the access point (802.3af or 802.3at). Many access points come with one. Not needed with a PoE switch |
| Switch (for wired screens) | An 8-port gigabit **PoE smart switch with 802.1Q VLANs** (it powers the access point too), or any gigabit switch plus the injector. See [Wiring the screens](docs/NETWORK-TRAFFIC.md#wiring-the-screens) |
| Stand | A lighting or speaker stand with the access point zip-tied or clamped at the top, 8–10 ft up |
| Cable | One Cat6 Ethernet cable from the Pi to the injector (and on to the stand), plus one per wired screen. Up to 300 ft each. Tape them down across walkways |
| Internet for the Pi | A USB-Ethernet adapter (about $15) if the venue has a network jack, a phone on USB tethering, or the venue Wi-Fi through the Pi's built-in Wi-Fi. The Pi's own Ethernet port goes to the access point |
| Screen Pis | Any Pi 4 or 5 per screen (a Pi 400 or a mini PC with Chromium also works) |

**The access point must have** (look for these words in its specs or settings):

- **Multiple SSIDs** (at least 2 Wi-Fi names)
- **VLAN per SSID** (also called "SSID VLAN" or "802.1Q tagging")
- **Client isolation** (also "guest network isolation" or "AP isolation")
- **Access point / bridge mode** with its own DHCP turned off

Home mesh kits and travel routers usually can't do VLANs per Wi-Fi name, so they can't carry the sealed upload network. They're fine if you only use the staff network.

**Linksys LAPN300:** it has everything above, but it's **2.4 GHz only** (802.11n). Wire the screens and keep its Wi-Fi for guests and staff laptops; set both Wi-Fi names on channel 1, 6 or 11 at 20 MHz. It's powered by 802.3af PoE. A factory-reset LAPN300 is usually at `192.168.1.252` (user and password `admin`) until it gets an address from the server; reset it with the pinhole button if not. Update its firmware from Linksys support and change the password before the show. **Printable setup sheet:** [docs/lapn300-setup-sheet.html](docs/lapn300-setup-sheet.html) (open it in a browser and print, 2 pages).

**Placement:** central to the floor (and to any screens on Wi-Fi), above head height so the crowd doesn't block it, and away from metal partitions and big LED walls. One access point in the middle puts every screen within about 50 ft.

## 3. Set up, step by step

You need Raspberry Pi OS Bookworm or newer on every Pi (Desktop edition on the screen Pis). Copy this `gradwall` folder onto each Pi (USB stick or `git clone`).

### A. Server Pi

Connect it to the internet, then in the `gradwall` folder:

```bash
sudo ./install.sh
```

This installs nginx, copies the app to `/opt/gradwall`, asks you for the **moderator password**, and starts the `gradwall` service.

**Prefer a thin install with Docker?** Flash *Raspberry Pi OS Lite (64-bit)* and follow **[docs/PI-DOCKER.md](docs/PI-DOCKER.md)** instead of `install.sh`. The whole app then runs in one locked-down container, and the rest of this guide stays the same.

**Using a machine that also runs other things** (a Mac mini or home server with Jellyfin, WordPress, other containers)? Follow **[docs/SHARED-SERVER.md](docs/SHARED-SERVER.md)**: GradWall runs in Docker beside them, on a USB Ethernet adapter of its own, and leaves your home network, Docker settings and other services alone.

### A2. The access point

1. Cable it up: the Pi's built-in Ethernet port → the injector's **Data / LAN** port; the injector's **PoE** port → the access point.
2. On the server Pi, choose the two Wi-Fi names and the upload password, and run:

   ```bash
   sudo /opt/gradwall/deploy/setup-ap-network.sh --staff-ssid GradShow-Wall --guest-ssid GradShow-Share --guest-password 'share2026'
   ```

   It sets up both networks on the Ethernet port, gives the upload Wi-Fi name and password to the wall's QR code, reports whether the Pi has internet, and prints a **setup sheet** for the access point.
3. Set up the access point in its own app or web page by following the sheet:
   - **Access point / bridge mode**, its own **DHCP off** (the Pi hands out every address)
   - Wi-Fi 1 **GradShow-Wall**: WPA2/WPA3, a long staff passphrase, no VLAN
   - Wi-Fi 2 **GradShow-Share**: the upload password, **VLAN 20**, **client isolation on**
   - Change its admin password, and turn off WPS and any cloud access you don't use
4. **Check the seal** with a phone on GradShow-Share (the sheet repeats this). Its Wi-Fi details should show an address starting `10.43.0.`, and `http://gradshow.internal/admin/` should show the upload page, not a password prompt. If the address starts `10.42.0.`, the access point isn't tagging Wi-Fi 2 with VLAN 20, and guests would be on the staff network. Fix that before doors open.

**Internet for the Pi**, since its Ethernet port now goes to the access point:

- A **USB-Ethernet adapter** in a venue network jack: plug it in and it's used automatically.
- A **phone on USB tethering**: also picked up automatically.
- The **venue Wi-Fi** through the Pi's built-in Wi-Fi: add `--uplink-ssid "Venue WiFi" --uplink-password '...'`. Venue networks with a login web page (captive portal) won't work this way.

Other options (`--help` lists them all): `--guest-open` for an upload Wi-Fi with no password, `--guest-vlan 30` if VLAN 20 is taken, `--guest-vlan 0` for no upload network, `--domain` for a different friendly name (see below), and `--remove` to undo it. Everything comes back by itself after a reboot.

### A3. Without an access point: the Pi's own Wi-Fi

For testing, small rooms, or as Plan B, the server Pi can broadcast the Wi-Fi itself (Ethernet then stays free for internet):

```bash
sudo /opt/gradwall/deploy/setup-hotspot.sh --ssid GradShow-Wall --password 'long-show-passphrase'
```

- `--guest-ssid GradShow-Share --guest-password 'share2026'`: add the sealed upload Wi-Fi. This needs a USB Wi-Fi adapter that supports access-point mode (MediaTek MT7612U or MT7610U chipsets work without extra drivers).
- `--band a`: use 5 GHz instead of 2.4 GHz. Faster, but shorter range; 2.4 GHz is the default for distance.
- `--channel 1|6|11`: run `nmcli dev wifi list` first and pick the channel with the fewest networks on it.
- `--uplink-ssid "Venue WiFi" --uplink-password '...'`: get internet from the venue's Wi-Fi through a **second** USB Wi-Fi adapter.
- `--ap-iface wlan1`: broadcast from a USB adapter with an antenna instead of the built-in Wi-Fi.
- `--remove`: take the hotspot down.

**Plan B on the day:** if the access point dies, power-cycle it first. **With wired screens, stop there**: they keep playing without it, and the commands below would cut them off (only Wi-Fi is lost: the admin laptop can plug into the switch). In an all-Wi-Fi setup, run `sudo /opt/gradwall/deploy/setup-ap-network.sh --remove`, then `setup-hotspot.sh` with **the same staff Wi-Fi name and passphrase**. The screens rejoin by themselves.

**The friendly name** (`--domain`, either script): keep the `.internal` ending. It's reserved for private networks (ICANN, 2024), so it can't clash with a real website. Avoid endings such as `.app` and `.dev`, which browsers only open over HTTPS (the scripts refuse them), and `.local`, which many Android phones ignore. A name under a domain the program already owns (e.g. `wall.yourschool.edu`) also works.

### A4. HTTPS for the moderation page (recommended)

On plain `http://`, the moderation password crosses the staff Wi-Fi unencrypted. The Wi-Fi passphrase protects it from outsiders, but anyone who knows that passphrase could read it. This step gives the moderation page `https://` with the show's **own certificate authority (CA)**, made on the Pi, so it works without internet and without buying anything:

```bash
sudo /opt/gradwall/deploy/setup-https.sh
```

(The same command for the Docker edition. Run it after the network script, so it knows the show's address.)

- **The moderation page** is then `https://gradshow.internal/admin/`; the `http://` address sends you there.
- **Nothing else changes.** The walls, BrightSign players, the Surface Hub's listening station and guests' phones carry on over `http://`. Guests' phones couldn't use it anyway (they'd need to install the CA, and the upload Wi-Fi's firewall refuses HTTPS). Don't install the CA on the screens, with one exception: the Surface Hub, if it's the voice booth (section 3, B2), because the microphone needs `https://`.
- **The CA can't be misused for other websites.** It's restricted to the show's address and the staff network (`10.42.0.x`), so even if someone copied its key, devices that trust it would still refuse it for any other site. The key stays in `/etc/gradwall/ca`, readable only by root, and never goes into the Docker container.

**Install the CA once on each device that opens the moderation page.** On the show Wi-Fi, open `http://gradshow.internal/gradshow-ca.crt` (or copy `/etc/gradwall/tls/gradwall-ca.crt` from the Pi on a USB stick). Before trusting it, check its fingerprint matches the one `setup-https.sh` printed (run it again to see it).

| Device | Steps |
|---|---|
| **Mac** | Double-click the file. Keychain Access adds it to the **System** keychain. Double-click **GradWall show CA…** there, open **Trust**, set **When using this certificate** to **Always Trust**, close the window and enter your Mac password. |
| **Windows** | Double-click the file, **Install Certificate…**, **Local Machine**, **Place all certificates in the following store**, **Browse…**, **Trusted Root Certification Authorities**, **Finish**. (The **Details** tab shows the SHA-1 "Thumbprint" to compare.) |
| **iPhone / iPad** | Open the address in **Safari** and allow the download. Then **Settings › General › VPN & Device Management**, tap **GradWall show CA…**, **Install**. Then **Settings › General › About › Certificate Trust Settings** and turn it on. |
| **Android** | Download the file. Then **Settings › Security & privacy › More security settings › Encryption & credentials › Install a certificate › CA certificate** (the names vary by phone maker: search Settings for "CA certificate") and pick the file. |
| **Chromebook** | **Settings › Privacy and security › Security › Manage certificates**, then **Authorities** (or **Custom**) **› Import**, pick the file, and tick **Trust this certificate for identifying websites**. |
| **Firefox** (any computer) | Usually trusts what the computer trusts. If it still warns: **Settings › Privacy & Security › Certificates › View Certificates › Authorities › Import**, tick **Trust this CA to identify websites**. |

Then open `https://gradshow.internal/admin/`: the browser shows its usual padlock and no warning. Without the CA a device can still click past the warning (**Advanced › Proceed**). The connection is still encrypted, but the device can't tell it's really talking to your Pi, so install the CA on anything used regularly.

- **Renewal:** the server certificate lasts 397 days (the longest Apple devices accept). Run `setup-https.sh` again before it ends, or before next year's show. It keeps the same CA, so nobody reinstalls anything. The CA itself lasts 3 years.
- **New address:** if you change `--domain`, run `setup-https.sh` again. It makes a new CA (the old one only covers the old name), and devices need the new one.
- **Turn it off:** `sudo /opt/gradwall/deploy/setup-https.sh --remove`. The moderation page goes back to `http://`. The CA is kept, so you can turn HTTPS on again without reinstalling.
- **Updating from an older GradWall:** run `install.sh` (or `docker/setup-pi.sh`) from the new copy first; the script tells you if you need to.

### B. Each screen Pi

In the `gradwall` folder on each screen Pi, run one of these with that screen's name.

**Wired** (cabled to the show's switch; recommended):

```bash
sudo ./deploy/setup-display.sh --wired --name "Projector"
```

Add `--ssid GradShow-Wall --password '...'` as well if you'd like Wi-Fi as a backup when the cable is pulled; the cable always wins while it's plugged in.

**Wi-Fi.** The password is the staff Wi-Fi passphrase (the one you set on the access point):

```bash
sudo ./deploy/setup-display.sh --ssid GradShow-Wall --password 'long-show-passphrase' --name "Projector"
```

```bash
sudo ./deploy/setup-display.sh --ssid GradShow-Wall --password 'long-show-passphrase' --name "Vertical 1" --layout portrait
```

Then reboot it with `sudo reboot`. The script:

- joins the show network (cable, Wi-Fi or both) and turns off Wi-Fi power saving, which causes dropouts
- logs in to the desktop automatically and turns off screen blanking
- opens the wall full screen at every boot, after waiting for the server
- restarts the browser if it ever closes

Each screen's settings are in `/etc/gradwall-display.env` if you need to change them later.

**Sound.** Screens play silently unless you add `--sound`. Give sound to **one screen per space** (usually the projector, with speakers plugged in), so two screens never talk over each other:

```bash
sudo ./deploy/setup-display.sh --ssid GradShow-Wall --password 'long-show-passphrase' --name "Projector" --sound
```

**Projector reel.** `--reel projector` makes the projector also play the images and videos you add under **Projector** in the admin page (section 5, **The projector reel**), between turns of the wall:

```bash
sudo ./deploy/setup-display.sh --wired --name "Projector" --sound --reel projector
```

Already set up? Add the line `REEL=projector` to `/etc/gradwall-display.env` on the projector Pi and reboot it, or run `setup-display.sh` again with `--reel projector`.

**Listening station.** `--page listen` makes a screen open the listening station instead of the wall: a touch screen (or a screen with a mouse) and headphones in a quiet corner, where guests tap a voice message to hear it.

```bash
sudo ./deploy/setup-display.sh --ssid GradShow-Wall --password 'long-show-passphrase' --name "Listening station" --page listen
```

**Rotate vertical screens in the OS first.** Mount the screen in portrait, then rotate the output (Screen Configuration › Orientation) so the desktop is 1080×1920. The wall then lays itself out for portrait. If a screen can't be rotated and you'll be rotating the picture another way, `--layout portrait` forces the portrait design.

**Smart TVs or signage players** can also show the wall: join them to the show Wi-Fi and open `http://gradshow.internal/display/?name=Lobby%20TV` (add `&layout=portrait` if needed, and `&sound=1` for sound). If one can't find that name (some TVs ignore the network's DNS), use `http://10.42.0.1/display/...` instead.

### B2. BrightSign players and the Surface Hub

The pages need nothing installed on a screen: any player with a modern web browser can show them. Every screen, whatever it is, is on the **staff** network: a cable to the show's switch (recommended) or the staff Wi-Fi (GradShow-Wall), never the upload Wi-Fi.

**A good split for four screens:** the projector shows the wall with sound (`&sound=1`); the two BrightSign screens show the wall silently, landscape or portrait; the Surface Hub, which is a touch screen with good speakers and a microphone, is the listening station and **voice booth** (`/listen/?booth=1`), where guests hear voice messages and record their own.

**BrightSign** (in BrightAuthor:connected):

1. **Network:** in the player's setup (Setup › Network, or when you make its setup files), choose **Ethernet** with addresses on DHCP, and cable it to the show's switch. (Or Wi-Fi, with the staff network name and passphrase.) Don't use the access point's own spare port, if it has one: it's often on the upload network or the VLAN trunk.
2. **Presentation:** make a presentation at the screen's resolution (1920×1080, or set **Display orientation: Portrait** for the vertical screens). Add an **HTML5** (web page) state with a **URL**:
   - landscape: `http://gradshow.internal/display/?name=BrightSign%201`
   - portrait: `http://gradshow.internal/display/?name=BrightSign%202&layout=portrait`
   - portrait, also playing the students' motion posters (section 5, **The poster reel**): `http://gradshow.internal/display/?name=BrightSign%202&layout=portrait&posters=1`
3. **In the HTML5 state's options:** turn on **local storage** (the wall keeps the latest posts, so it shows them straight after a reboot) and leave **mouse/touch** off. Leave the video options at their defaults (hardware video "HWZ" off), so the wall's captions and transitions draw over videos.
4. **Sound:** leave `&sound=1` off unless that BrightSign is the one screen with speakers in its space.
5. Publish it to the player, then check it appears under **Screens** in the admin page.

Tested in Chromium 87, the oldest browser engine BrightSign OS 9 uses (newer players and updates move to Chromium 110 or 120). Players on older BrightSign OS versions haven't been tested: update the player's OS first if you can. BrightSign players decode H.264 video and AAC sound in hardware, which is what the Pi converts everything to.

**Microsoft Surface Hub:**

- The browser is Microsoft Edge. On a Surface Hub running **Teams Rooms**, Edge is off until your IT team turns it on (it needs a Teams Rooms Pro licence), and it runs as a private session that clears itself when someone taps **End session**. A Surface Hub 2S still on **Windows 10 Team** has Edge too, but that system no longer gets updates.
- The Hub is usually managed by IT. Plug its Ethernet port into the show's switch (it uses the cable by itself), or ask IT to let it join the staff Wi-Fi (Settings › Network & Internet).
- Open Edge, type `http://gradshow.internal/listen/` (with the `http://`), and make it full screen. For the wall instead: `http://gradshow.internal/display/?name=Surface%20Hub`.
- **For the voice booth** (guests record a message on the Hub itself), open `https://gradshow.internal/listen/?booth=1` instead. Browsers only allow the microphone on an `https://` page, so this needs HTTPS (section 3, A4) and three things from IT:
  1. **Install the show's CA** on the Hub (`/gradshow-ca.crt`, from the admin laptop) as a trusted root, through Intune or a provisioning package. Check the fingerprint against the one `setup-https.sh` printed.
  2. **Allow the microphone for the booth** without a prompt: the Edge policy *AudioCaptureAllowedUrls* with `https://gradshow.internal`.
  3. **Confirm Edge can use the microphone** while Teams Rooms is running on the Hub. Test it before the show: if it can't, the listening station still works without the booth.
- The booth only works from the staff network, has its own allowance (30 messages per 10 minutes, separate from the guests' phones), and can be switched off with **Voice booth at the listening station** in Settings › Upload page. Booth messages go to Pending like any other, marked "Recorded at the booth".
- The Hub may close idle sessions or return to its home screen after a while. Ask IT for its session and sleep timeouts, and check on it during the show.

Moments and milestone celebrations (section 5) reach the BrightSign players like any other wall, together with the projector. They don't go to the listening station, so the Surface Hub carries on playing voice messages.

**Network traffic:** how much the screens, uploads and the booth send, where it can choke, and what to set on the access point: **[docs/NETWORK-TRAFFIC.md](docs/NETWORK-TRAFFIC.md)**.

**On the day:** print **[docs/show-day-checklist.html](docs/show-day-checklist.html)** (open it in a browser and print, 100%, with background graphics on). It's four pages: key details, the week before, packing, load-in, the screens, the final test, rounds and planned moments, quick fixes and close-down.

### C. Walk test (do this at the venue, with the crowd's path in mind)

1. On each screen Pi, check the signal where it will stand: `nmcli -f IN-USE,SSID,SIGNAL dev wifi`. 60 or more is solid. Below 40, raise the access point or move it closer to that screen (with the Pi's own Wi-Fi: move the server Pi or use an antenna adapter).
2. On the admin laptop, join the show Wi-Fi and open `http://gradshow.internal/admin/`. Type the `http://` the first time, or the browser may treat it as a search. With HTTPS on (A4), it moves to `https://` by itself; bookmark that. The **Screens** button at the top should say "3 screens live". Click it to see each screen, what it's showing right now, and its address.
3. Unplug one screen's power. Within 20 seconds the Screens button turns red and names it. Plug it back in: it rejoins and reappears by itself.
4. With a phone, join the upload Wi-Fi from the wall's QR code and send a photo, **a short video and a voice message** from the far corners of the room. All three should land in Pending (the video and voice message after a short "Getting … ready" note in the admin page). If you have a sound screen, approve the voice message and check it plays there at a sensible volume.

### D. Settings for the show

In the admin page, **Settings**: set the hashtag, title, tagline and accent colour, and turn on the social sources (section 6). For a busy show, set **Largest video upload** and the access point's per-guest limit as in [docs/NETWORK-TRAFFIC.md](docs/NETWORK-TRAFFIC.md).

**Print the upload signs:** Settings › Upload page › **Print an upload sign** (or open `/admin/sign/`). A poster, or a table tent that folds in half and reads from both sides, on US Letter or A4. Each has the QR code that joins the upload Wi-Fi, the Wi-Fi name and password, three steps, and the house rules: every post is checked by a person, ask before sharing a photo of someone else, and where to ask to have a post taken down (type the place, e.g. "the front desk"). Print at 100% and scan one before putting them out.

### E. The server Pi: clock, backups and shutting down

The **Server Pi** button at the top right of the admin page opens these. They work through a small helper that the installers set up on the Pi (`gradwall-host.path`), because the app itself is locked down and can't touch the clock, a USB stick or the power.

- **Clock.** The Pi has no battery clock (a Pi 5 can have one), so on a closed network it may start up believing it's still the last day it was switched off. The admin page compares the Pi's clock with the laptop's every 30 seconds. If they're more than a minute and a half apart, a red banner shows both times. If the laptop is right (check against a phone), click **Set the Pi's clock from this laptop**. The Pi leaves its clock alone if it's getting the time from the internet.
- **Backups.** Plug a USB stick into the server Pi: exFAT (any laptop can format one), 32 GB or more, labelled `GRADWALL` if there's more than one USB drive. Every 10 minutes the Pi copies the database and every photo, video and voice message onto it, into `GradWall-backup/`. Only new files are copied, and the stick is safe to pull out between backups. The button shows **Backed up 4 min ago** in green, or **No backup stick** in amber. **Back up now** runs one straight away. To restore onto another Pi, follow the `README.txt` on the stick.
- **Shut down.** At close-down: **Shut down the Pi…**, then confirm. It backs up one last time, then turns off. Unplug once its green light stops flashing. Pulling the plug on a running Pi can damage its SD card.

The stick holds every post, including ones guests asked not to keep in the afterglow and ones you rejected: keep it private, and wipe it when you no longer need it.

**Power:** a small UPS or a power bank with pass-through charging for the server Pi and the access point's injector rides out a kicked plug.

### Useful commands on the server Pi

```bash
sudo systemctl status gradwall
```

```bash
sudo journalctl -u gradwall -f
```

```bash
nmcli con show --active
```

To change the moderator password, edit `/etc/gradwall.env`, then run `sudo systemctl restart gradwall`.

## 4. The screens

The wall picks its layout from the screen shape. To force one, add `?layout=portrait` or `?layout=landscape` to the address; `?name=...` sets the name shown under Screens, `?sound=1` turns sound on (section 3, B), and `?cursor=1` keeps the mouse pointer visible for testing. Each wall keeps a copy of the latest posts, so it shows content immediately after a reboot. It uses the server's clock for "5 min ago", so screen Pis without internet still show the right times.

### What the wall does

- Shows one post large at a time (default 9 seconds; change "Seconds per post"), with an accent-colour wipe between posts.
- Photos and videos are never cropped: tall and wide artwork fits completely, on a blurred version of itself.
- Videos play for their full length (up to 30 seconds), then the wall moves on. On a sound screen they play with sound, once; on the others, muted.
- **Voice messages** appear as a slide with an animated waveform in the accent colour, the guest's words and name. On a sound screen the message plays, the waveform fills in time with it, and the wall moves on when it ends (up to 3 minutes). On silent screens the waveform plays for the normal slide time.
- Text-only posts become full-bleed typographic posters, sized to fit.
- **New approved posts jump the queue** and carry a "Just posted" badge.
- **Pinned** posts come round about every fourth slide.
- If you un-approve the post on screen, it comes down within about 5 seconds.
- **The show logo** at the top of the header, and on the paused screen, once you upload one (**Settings › Afterglow › Show logo**). Screens pick it up within a few seconds. On a landscape screen with the QR code, "Up next" then shows one row of four instead of two, to make room.
- "Up next" thumbnails, a ticker of recent captions along the bottom, and a **live count** ("128 posts shared") that ticks up in the accent colour as you approve posts.
- **Milestones:** when the count reaches 25, 50, 100 and so on, every screen celebrates together for 12 seconds (the number counting up and a burst of confetti), then goes back to the posts. Each milestone happens once. Choose the numbers, or turn it off, in **Settings › The wall**. If several are passed at once (a bulk approve), only the biggest is celebrated, and a celebration waits until any moment you've started (section 5) has ended.
- With no approved posts, the wall shows a "Your post could be here" invitation.

## 5. Moderating during the show

Open `http://<pi>/admin/` on a laptop or tablet. The browser asks for a password; any user name works.

- **Pending** is the queue, oldest first. It refreshes by itself, and the tab title shows the count, e.g. "(3) Moderation".
- **Flagged** holds pending posts that contain a flag word, were marked sensitive by the author, or carry a Bluesky content label.
- **Listen before approving.** Voice message cards show their waveform and a **● Voice** badge, and videos a **▶ Video** badge. Open the card (or press `Space`) to play it with sound. Use headphones on the admin laptop.
- **Keyboard**: `J`/`K` to move, `A` approve, `R` reject, `U` back to pending, `P` pin, `Space` view large, `X` select. Press `?` for the full list.
- Every action has an **Undo** in the pop-up at the bottom.
- **Select all** plus "Approve selected" or "Reject selected" for bulk actions.
- **Block this author** rejects everything they've posted and anything they post later.
- **Delete** removes a post for good: on its card, with the `Delete` key, or **Delete selected**. To clear out a whole tab, **Delete all** (top right of the list, in **Pending**, **Flagged** and **Rejected**) deletes every post in it; with a source or search chosen, only the posts shown. It asks first, and **Undo** works for a few seconds. After 20 seconds the post's text, names and its photo, video or voice files are wiped from the server. Deleted hashtag posts don't come back at the next check (the source's status line says "… of them you deleted, so they're kept out"). Deleted some by mistake? **Let them come back**, under that source in Settings, returns the ones still online to Pending at the next check. Guests' uploads can't come back. Copies already on a backup stick, or in an afterglow you've already built, stay there.
- **Screens**: the button that counts the live screens ("3 screens live", top right) turns red if a wall stops checking in. Click it for every screen: its name, what it shows right now, its layout and its address (IP).
- **Leave out of afterglow** (on cards under **On the wall**) keeps a post off the archive site without taking it off the wall (section 9). Cards say **✦ afterglow** if a post will go in, and **show only** if the guest asked for it not to be kept.
- **Wall is live** (top right) is the panic button. One click hides every post and the wall shows only the title card. Click again to resume.

### Moderating from anywhere: Tailscale

To moderate from a phone on mobile data, or load posters and projector slides from home before load-in, publish GradWall to your own devices with [Tailscale](https://tailscale.com) (free for personal use). The show itself stays local: screens and guests use the show network exactly as before, and keep working if the internet goes down. Only devices signed in to your Tailscale account can reach the server; nothing is opened on the internet, the venue's network or your router.

1. Make a Tailscale account (sign in with Google, Microsoft, GitHub or Apple). In its admin console, under **DNS**, turn on **MagicDNS** and **HTTPS Certificates**.
2. On the GradWall server (Mac mini or server Pi), from the gradwall folder:
   ```bash
   sudo ./deploy/setup-tailscale.sh
   ```
   It installs Tailscale, prints a link to sign this machine in (open it on your laptop), and publishes GradWall. At the end it prints the address, e.g. `https://mac-mini.tail1234.ts.net/admin/`.
3. Install Tailscale on your laptop and phone, and sign in with the same account. Open that address. The moderation password is still asked.

- It's real HTTPS, so no certificate to install. Uploading posters and projector slides works the same as on site, just at the speed of your connection.
- The server needs internet for this (it already does, for the hashtags). Tailscale makes its own way out, so no ports to open on the venue's network. Where the venue blocks it, Tailscale falls back to a slower relay: moderation is fine, big video uploads are better done on site.
- Remote devices are treated as visitors, not as show screens: the voice booth stays closed to them.
- `sudo ./deploy/setup-tailscale.sh --status` shows the address; `--remove` stops publishing GradWall (Tailscale stays installed; `sudo tailscale down` switches it off). After the show, remove the server from your Tailscale admin console if you won't use it again.
- Keep the moderation password long, and don't sign anyone else's devices into your Tailscale account; to give a colleague access, use Tailscale's **Share** for this one machine.

### Moments: one thing on every screen at once

**Moment** (top right) puts one thing on every wall screen together, for a set time or until you end it:

- **A message**: a headline and an optional line in your accent colour, full screen ("Speeches start now", "Last call: the show closes at 9").
- **A post**: on any card under **On the wall**, click **Show on all screens**. A video plays with sound once on a sound screen, then loops silently; a voice message plays on sound screens.
- **The afterglow QR code**: "Relive the show" with a big QR code people scan from across the room, so they can find the archive later (section 9). Needs the afterglow's web address in Settings.
- **A celebration** of the current count, the same as a milestone.

Choose how long (1, 5, 15 or 30 minutes, or until you end it) and click **Put it on every screen**. The screens all switch about **7 seconds later, together**: each screen sets its timing by the server's clock, so they change within a few milliseconds of each other however far apart they are. An orange bar across the admin page shows what's on; **End now** takes it down, again on every screen together, 7 seconds later.

- Moments go to the walls (`/display/`), not the listening station.
- If the wall is hidden (**Wall is hidden: resume**), bring it back before starting a moment.
- Un-approving the post that's on every screen ends its moment straight away.

### The poster reel: the students' motion posters

The BrightSign screens can play the students' motion posters (MP4, 1080 × 1920), with turns of the live wall in between: for example three posters, then 30 seconds of the wall, then the next three. Every poster screen shows the same poster at the same moment, and you control it from the admin page instead of rebuilding a BrightSign schedule.

**Set up the screens:** add `&posters=1` to the BrightSign's URL (section 3, B2). Only screens with it play posters; the projector and the Surface Hub carry on as before. Use it on the portrait screens: a portrait poster on a landscape screen is shown with black bars at the sides.

**Add the posters:** click **Posters** (top right), then **Add posters…** and choose the files (several at once is fine).

- **Best:** H.264 MP4, 1080 × 1920, 8–12 Mbps, AAC sound. Those play exactly as exported, in seconds.
- Anything else (H.265/HEVC, ProRes, 4K, very high bit rates, a different shape) is converted to that, which takes a minute or two each on a Mac mini (much longer on a Pi). The row says what was done. While it converts, the row shows how far along it is (**Converting for the screens: 42%**); posters waiting for their turn say so. Guests' videos show the same percentage in the line above Pending.
**The lower third**, on the projector and the poster screens alike: the name and title (left) and the portfolio QR code (right) sit on a 70% black bar across the bottom that blurs the slide behind it, and slides up for each slide or poster. If a Pi's video stutters while it's up, end its address in `&blur=0` for a plain dark bar.

**Two screens, each with its own posters, and tagged videos on both together.** In the Posters dialog, set **Deal the posters out to 2 screens**, and end the second BrightSign's address in `&posters=2` instead of `&posters=1`. The posters are dealt out in order: screen 1 shows the 1st while screen 2 shows the 2nd, then the 3rd and the 4th, and so on. Each pair stays up as long as the longer of the two (the shorter one loops). Set **then 1 tagged video** (up to 3) **of up to 120 seconds**: after each turn of posters, both screens play the same approved video from the wall (a hashtag post or a guest upload) at the same moment, credited with the poster's name and hashtag, with sound on screens set up with sound. Each video's turn lasts as long as that video (a 15-second one takes 15 seconds), up to the limit. While tagged videos are on, hashtag videos are saved up to that length instead of the wall's 20 seconds; the wall itself still plays at most 30 seconds of any video, and guest uploads keep their own limit. Then come the wall turns, which each screen plays on its own. The videos take turns, newest approved ones included; with none approved, their turn goes to the wall. For posters silent and the tagged videos with sound, switch **Play the posters' sound** off and end both addresses in `&sound=reel`: the two screens start the video together, so they play the same sound.

- **Sound:** posters keep their sound (evened out to one loudness when converted; the row shows **♪ sound**). It plays on poster screens whose address ends in `&sound=reel` (the posters' sound only) or `&sound=1` (the wall's guest videos and voice messages too); others play silently. Both BrightSigns show the same poster at the same moment, so give sound to **one** of them, or both if they're far apart. **Play sound** in the Posters dialog mutes every screen's posters at once. Posters uploaded before this have no sound: upload them again.
- Up to 500 MB and 2 minutes each. Each poster plays once through per turn (a 15–20 second loop plays once), and anything under 4 seconds is shown for 4.
- Type the **designer's name**, an optional **title** and an optional **portfolio link** on each row. They're saved as you leave each box.

**In the dialog:**

- **Play the poster reel** turns it on or off. **Posters per turn** and **the live wall for … seconds** set the mix (0 seconds: posters only).
- **Designer's name on the poster** shows a credit along the bottom of each poster; **Portfolio QR code** (on unless you untick it) puts a QR code in the bottom corner of every poster that has a portfolio link, with "Scan: portfolio" above it and the address below, so guests can open the designer's work on their phone. It shows even without the name credit. The link must work from a guest's phone on mobile data or their own Wi-Fi: the upload Wi-Fi has no internet.
- Drag rows by **⠿** to change the order. Untick **In the reel** to rest a poster without deleting it.
- **Show next** puts a poster on next; **Hold** keeps one on until you click **Let it go** (good for an award or a speech); **Skip** moves on.
- The box at the top says what's on the poster screens now and what's next.

Every change reaches the screens about **7 seconds later**, all together, and never cuts into the poster that's playing in less than a few seconds. Moments (above) still come first: the posters stop for a moment and carry on after it. **Wall is hidden** hides the posters too.

**Before the show, test one real poster on one player.** The files played on the BrightSigns before, but through the player's own video player; here the web page plays them (HWZ off, see section 3, B2), which uses the player's hardware differently. Watch a whole round on the screen: the poster should be smooth and the switch to the wall clean. If a poster stutters, re-export it at 8 Mbps (or let GradWall convert it: upload a ProRes or HEVC master).

The posters are also in the afterglow (section 9), each with its designer's name, title and link, unless you untick **Include the poster reel** in **Settings › Afterglow**.

### The projector reel: 1920 × 1080 images and videos

The projector has a reel of its own, managed the same way: click **Projector** (top right) instead of **Posters**. Use it for anything landscape: showreels, title cards, sponsor thanks, the run of show, student slides.

**Set up the projector:** its wall address needs `reel=projector` (`setup-display.sh --reel projector`, section 3, B; or add `&reel=projector` to the address of any screen that should play it). Screens without it carry on as before, and the poster screens keep the poster reel.

**Add images and videos:** **Add images or videos…**, several at once.

- **Images:** JPEG or PNG, 1920 × 1080 is best. Larger ones are made smaller, and hidden details (camera, location) are removed. A PNG keeps its see-through parts, which show black. Each image stays up **10 seconds**: change it in the **on screen for … s** box on its row (3 to 300).
- **Videos:** MP4, best as H.264, 1920 × 1080, up to 10 Mbps. Those play exactly as exported. Anything else (HEVC, ProRes, 4K, a higher bit rate, another shape) is converted, a minute or two each on a Mac mini. Each plays once through per turn, up to 2 minutes.
- **Sound:** videos keep their sound, evened out to the same loudness as the guests' videos when they're converted. It plays on the projector if it was set up with `--sound` (`&sound=1`), and the row shows **♪ sound**. A screen without sound plays them silently.
- **Name, title and portfolio link** on each row work as for the posters: **Name on the slide** and **Portfolio QR code** show them on screen.

Everything else is as for the posters: **Slides per turn** and **the live wall for … seconds** set the mix; drag to reorder; **Show next**, **Hold**, **Skip**; changes reach the projector about 7 seconds later; moments come first. The two reels are separate: switching one on, holding or reordering doesn't touch the other.

**Before the show,** play one of each kind (a video with sound, an image) on the real projector and its Pi. A Raspberry Pi 4 or 5 plays 1080p H.264 well; an older Pi may stutter, and then converting the video to a lower bit rate (export it at 6 Mbps) helps.

The projector reel's images and videos go into the afterglow as **On the big screen**, credited like the posters, unless you untick **Include the projector reel** in **Settings › Afterglow**.

## 6. Where posts come from

Turn sources on in **Settings › Where posts come from**. A short status line under each one shows whether its last check worked. A yellow banner appears in the admin page if a source is failing.

### Photo and video uploads on site: the sealed-off upload Wi-Fi

The show runs **two** Wi-Fi networks, both controlled by the server Pi:

| Network | Who | Can reach |
|---|---|---|
| **GradShow-Wall** (staff) | Screens, admin laptop | Everything, plus internet through the Pi |
| **GradShow-Share** (upload) | Guests' phones | **Only the upload page.** Not the screens, not the admin page, not the internet, not each other's phones |

Everyone else takes part from anywhere with the hashtag.

**How it works for a guest:** they scan the QR code on the wall, and their phone offers to join GradShow-Share. On joining, the phone sees there's no internet and pops up the upload page by itself (the same way hotel Wi-Fi shows a sign-in page). They add a photo or video and send it, and it waits in Pending for a moderator. They can also go to `http://gradshow.internal` while joined.

**Set it up:** with an access point, it's Wi-Fi 2 on the access point (section 3, A2). With the Pi's own Wi-Fi, add `--guest-ssid` and `--guest-password` to the hotspot script and plug in a USB Wi-Fi adapter (section 3, A3). Either way the script fills in the upload Wi-Fi name and password in Settings, so the wall's QR code joins it straight away. Use `--guest-open` instead of `--guest-password` for a network with no password.

**Internal uploads only** (for example, only students and staff can upload): keep the password private, and turn off **Show the QR code on the wall** in Settings. The wall then promotes only the hashtag.

**What seals it off**

1. **Firewall** (`/etc/gradwall/guest-firewall.nft`): guests can only get an address, look up names, and load the upload site. Nothing is forwarded to the staff network or the internet, and SSH and every other service on the Pi are blocked.
2. **Separate web site** (port 8080): guests are sent there automatically. It serves only the upload page and the upload API. `/admin`, `/display`, `/media` and the post feed don't exist on it.
3. **No internet DNS**: every name a guest looks up answers with the Pi, which is what makes the upload page pop up.
4. **Client isolation**: phones on the upload Wi-Fi can't see each other (a setting on the access point; the hotspot script turns it on for you).
5. **Separate network on the cable** (access point setup): the upload Wi-Fi reaches the Pi on its own VLAN, so a guest's phone never shares a network with the screens. Check this at the venue (section 3, A2, step 4).
6. **Rate limits**: each phone can send at most 6 uploads per 10 minutes, and nothing appears on the wall until a moderator approves it.

**Test with real phones before the show.** Try at least one recent iPhone and one Android. The pop-up sign-in window on some phones won't open the photo picker. If that happens, the page tells guests what to do: choose "Use without internet" (iPhone) or "Keep Wi-Fi connection" (Android), then open `gradshow.internal` in the browser.

**Radio tip:** an access point handles dozens of phones easily. The Pi's built-in Wi-Fi handles only a handful of devices in hotspot mode, so with the hotspot setup the upload Wi-Fi goes on the USB adapter (the default, `--guest-iface wlan1`).

### Videos

Guests can upload videos, and video posts from Bluesky, Mastodon and Instagram play on the wall too.

**How it works:** every video is converted on the server Pi (with `ffmpeg`, which the installers add) **before** it reaches Pending. That way:

- **It plays on every screen.** iPhones record HEVC (`.mov`) by default, which Chromium on the Pi can't play. Converted videos are always H.264 MP4.
- **No sound.** The wall is silent, and stripping audio means nobody's conversation ends up on a projector.
- **No location.** Phones save where a video was filmed inside the file. Conversion removes it.
- **Short.** Videos are trimmed to **Longest video on the wall** (default 20 seconds; Settings › Upload page). A video slide stays up for its whole length, up to 30 seconds.
- **Offline.** Videos are saved on the Pi like photos, so they keep playing if the internet drops. Bluesky video (normally streamed) is saved too.

For a guest: tap **Add a photo or video**, pick a clip, and send. A progress bar shows the upload (clips can be up to **Largest video upload**, 200 MB by default; the page turns away bigger files before sending them). The admin page shows "Getting a video ready" until it appears in Pending, with a **▶ Video** badge. Hover over the card to play it, or open it for full size.

**How long conversion takes:** videos already in H.264 up to 1080p and up to 6 Mbps (most social video, and lighter phone clips) are only trimmed, which takes about a second even on a Pi 2. Other videos, including ordinary phone clips at 10–17 Mbps, are converted to 720p at about 2–3 Mbps, one at a time, so they stay light on the Wi-Fi for every screen that plays them. On a Pi 4 or 5 that takes seconds. **On a Pi 2 it can take a few minutes per clip** (an estimate: time one from your own phone before the show). Setting **Longest video** to 10 seconds roughly halves it, or ask guests with iPhones to set *Settings › Camera › Formats* to *Most Compatible*.

**Sound:** videos keep their sound (levelled to an even volume), which plays on sound screens only. Untick **Keep the sound in videos** to remove it from new videos.

To turn videos off, untick **Allow videos** in Settings. The upload page then offers photos only. If `ffmpeg` is missing, videos switch off by themselves and Settings says so.

### Live reactions

Guests tap a reaction on the upload page (a heart, fire or thumbs up) and it floats up on the screens, in the show's accent colour and white. They're drawn by GradWall rather than emoji, so they look the same on every phone, the Pi and the BrightSigns.

- **Turn it on:** **Settings → Live reactions → Guests can send reactions**. It's off until you turn it on; the buttons appear at the top of the upload page within a few seconds, and vanish when you turn it off.
- **Where they show:** **the projector** (screens with `reel=projector`; the default, and the best place: everyone sees it together), **the poster screens** (`posters=1` or `2`), or **every wall screen**. The Surface Hub's listening station never shows them. They pause with the wall (**Wall is hidden**).
- **No moderation needed:** there's no text and nothing is kept, apart from a count in Settings. Each phone can send about one a second (40 a minute at most), and a flood is thinned out so the screen stays calm: never more than 45 on screen at once.
- **What got reactions:** each tap is noted with what the reaction screens were showing a second before it (people react a moment late): a poster or slide, a post, a tagged video or a Moment. **See what got reactions** lists the top 15 with a thumbnail and the count of each icon; **Download every tap (CSV)** gives every tap with its time, screen and what was on it, for a spreadsheet: for a poster or slide, which reel, its row number in the admin page and its original file name. Each row in **Posters** and **Projector** also shows its own count. With two reaction screens showing different things, a tap counts for both. A tap right as a slide changes can land on its neighbour. **Clear** empties it: do that after testing, before the show.
- **On the upload Wi-Fi** this is one more address on the sealed upload site (`/api/react`), rate limited by nginx too. Rerun `setup-shared.sh` (Mac mini) or `setup-hotspot.sh` (Pi) after updating, so the guest site gets it.

### Post-it wall: drawings captured into a digital twin of a real wall

Guests draw on a sticky note with a marker or pen. A student lays it in the **jig** under the overhead camera and captures it. GradWall squares the note up and gives it the next free **spot** on the wall's grid, like **C-14**. The student writes that on the back of the note and the guest sticks it in that spot, so the digital wall matches the real one, note for note. There's no queue to approve: students do the capturing. (The afterglow's 3D wall comes next.)

**The capture link.** Open **Post-it wall** at the top of the admin page and click **Show the link**: a QR code and the link (`…/capture/?k=…`). Anyone with it can capture, so it lives only in the admin page. Scan it with a student's phone, or open it on the station computer. If it gets out, **New link** stops every copy of the old one at once; open the new one on each device again. The capture page works only on the staff network: the upload Wi-Fi's sealed site doesn't have it.

**The grid.** In the same dialog: **Rows** (letters, top to bottom) and **Columns** (numbers, left to right), up to 60 × 60, and the **fill order**: **from the middle outward** (default: the wall looks composed at every stage of the night) or **row by row**. Mark the real wall with the same grid (painter's tape, or small labels down the side and along the top). Notes already up keep their spots when you change it, and the grid can't shrink smaller than they need. The map in the dialog shows the wall as it fills; click a note to see it large or **Take it off the wall** (its spot goes to the next capture, so take the paper note down too).

**Capturing on the station computer (the Q190 and the overhead camera).**

1. Open the link in Chrome, allow the camera, and pick it under **Camera** if there's more than one.
2. Lay a note in the jig and **drag the four dots onto the jig's corners**. The two filled dots are the top of the drawing. This is remembered on that computer: do it once.
3. **Space** captures; check the squared-up drawing, add the guest's name if they want one, tick **They'd like it kept in the online archive** only if they said yes, and press **Enter** to send. **Esc** retakes. **↻ Turn** rotates it if the jig's top is on another side (also remembered).
4. The spot appears large: **C-14**. **Space** for the next note. **Undo** takes back a mistake for 5 minutes.

**The live camera needs `https://`.** Browsers only allow cameras on secure pages. Either turn on HTTPS for the staff network (section 3, A4) and install the show's certificate on the station computer, or start Chrome on it with this one address treated as secure (Ubuntu; use your staff address):

```bash
google-chrome --unsafely-treat-insecure-origin-as-secure=http://gradshow.internal --user-data-dir="$HOME/.gradwall-capture"
```

Until then the station computer can use photos too.

**Capturing with a phone.** Open the link (scan the QR code). **Take a photo of the note** opens the phone's own camera, which works over plain `http://`. Drag the dots onto the note's corners (they start where they were last time), tap **Use this**, then send as above. A phone on a stand over the jig makes the dots stay put.

**For consistent pictures:**

- Put **Darken faint lines** on for ballpoint drawings; markers usually don't need it. It's remembered per device.
- Light the jig evenly from two sides (two small LED lights at 45°) so glossy marker ink doesn't glare.
- Tick **Lock the light and colour** once the picture looks right, if the camera allows it; otherwise set exposure and white balance in the camera's own settings, so colours don't drift between notes.
- Give out black fine-tip markers: they read best on screen.

Each drawing is stored as a 1200 × 1200 JPEG with a thumbnail, without any hidden details.

**On the screens.**

- **The projector** (`?reel=projector`) reveals each new drawing within about 5 seconds of its capture: it appears large and alone, with the guest's name and its spot, then flies into that spot on the whole digital wall. The wall stays up for **Then the whole wall for** seconds (8 by default), then the projector goes back to what it was showing. A reel's sound waits meanwhile, and a Moment always comes first. Several captures at once are shown together: the newest alone, the others appear on the wall with a ring. Set **New drawings** to **not on the projector** to stop the reveals.
- **Also show the wall every** N minutes brings the whole wall up on the projector now and then, even without a new drawing (0, the default: only with one).
- **A screen of its own:** `http://gradshow.internal/display/?notes=1` shows the wall all the time, with the same reveals. It mirrors the real wall, with its letters down the side and numbers along the top.
- **Live reactions** sent while a drawing is up are credited to that drawing: each one shows its count in the Post-it wall dialog and in the CSV ("Post-it wall", with its spot).
- **Wall is hidden** hides the post-it wall too.

### Voice messages

Guests can leave a voice message of up to a minute (**Longest voice message**, Settings › Upload page).

**Recording:** phones won't let a web page use the microphone over plain `http://`, so the upload page hands recording to the phone itself. The guest taps **Leave a voice message**:

- **Android** opens its sound recorder. The guest records, then taps done.
- **iPhone** has no recorder it can open this way, so it opens the front camera in video mode. The guest records a short clip; **only the sound is kept**, never the picture, and the page says so.
- **Or choose a recording you already have** accepts any sound file or video from their phone (for example from Voice Memos, after saving it to Files).

They can play it back before sending.

**What the Pi does:** like videos, each message is converted with `ffmpeg` before it reaches Pending: the picture and location are removed, it's trimmed to the longest length, the volume is levelled so quiet and loud messages sound alike, and it's saved as a small `.m4a` file. A recording with no sound in it is turned away.

**The waveform:** the Pi also draws each message's waveform as an animated GIF (960×320, about 20 KB) in the accent colour. Grey bars fill with colour from left to right in step with the sound, so even on silent screens you can see someone said something. The GIF is drawn once, when the message arrives, so **set the accent colour before the show**; changing it later only affects new messages. A Pi 2 takes a few seconds per message.

**The voice booth:** guests can also record a message on the Surface Hub itself: tap **Leave a message**, record after a 3-2-1 countdown, listen back, add a name, tick the consent box and send. It needs HTTPS and IT's help; see section 3, B2.

**Where they're heard:** on a sound screen (`--sound`, section 3, B) and at the listening station (`/listen/`). The listening station shows every approved voice message as a waveform card, newest first; tap one to play, tap again to stop. **Play the next one** plays them in a row. It updates by itself, and a message taken off the wall stops and disappears there too.

To turn voice messages off, untick **Allow voice messages** in Settings.

### Bluesky, Mastodon and Instagram

**GradWall is read-only.** It reads public posts with the hashtag through each app's official search, and never posts, likes, comments or follows anywhere.

**Step-by-step instructions for every app, including choosing the hashtag, are in [docs/SOCIAL-SETUP.md](docs/SOCIAL-SETUP.md).** Short versions also appear in Settings under each source ("How to set up …").

| App | Needs | Lead time |
|---|---|---|
| Bluesky | Nothing to start; optionally a separate reader account | 0–10 minutes |
| Mastodon | Nothing. List the servers to search | 5 minutes |
| Instagram | Business/Creator account + Facebook Page + a Meta app **approved by Meta** | **Start 4–6 weeks ahead** |

Instagram is the hard one. Meta must approve the app for *Instagram Public Content Access*. Search is limited to 30 different hashtags per week, and Instagram doesn't say who posted, so those posts show "On Instagram". If approval doesn't arrive in time, the upload Wi-Fi and the other apps still work.

## 7. Making it yours (design notes)

- **Accent colour**: set it in Settings. Text on the accent switches between black and white automatically for contrast.
- **Type**: Archivo (variable width + weight, used ultra-condensed for the hashtag) and IBM Plex Mono for metadata. Both are open-licence fonts bundled in `web/assets/fonts/`. To use the show's own typeface, drop `.woff2` files there and change the `@font-face` rules in `web/assets/base.css`.
- **Layout**: `web/display/display.css`. The wall is built on fixed 1920×1080 and 1080×1920 artboards (`.stage.landscape` and `.stage.portrait`) that scale to whatever screen they're on, so you can design in exact pixels.
- After editing files on the Pi, copy them to `/opt/gradwall/web/` (or re-run `sudo ./install.sh`) and reload the wall.

## 8. Safety and privacy

- The moderation page and every moderation API call require the password. The wall and upload page are public on the local network only.
- With HTTPS on (section 3, A4), the password and everything on the moderation page are encrypted over the Wi-Fi, using the show's own CA, which only works for the show's address.
- Uploaded and downloaded files are checked by their content, not their name. Only JPG, PNG, WebP, GIF, MP4, MOV and WebM pictures and videos, and common sound recordings (M4A, MP3, WAV, Ogg, FLAC, AMR) are accepted. Every video and voice message is re-saved by `ffmpeg` without location or other hidden details before anyone sees or hears it.
- Guests' photos lose their location too: the upload page redraws them before sending.
- Guest text is always shown as plain text, never as HTML, here and in the afterglow.
- **Nothing guests upload goes online unless they ask.** The upload page has a separate tick box, off unless they tick it, for keeping their post in the afterglow after the show (section 9).
- The Pi keeps only what guests type in, and the post text, name, photo or video from the social networks. Voice messages are recordings of people's voices: delete them after the show unless guests agreed to more.

**After the show**: build the afterglow first (section 9), then back up or delete `/opt/gradwall/data/`. It holds `gradwall.db` (all posts and settings) and `media/` (all photos, videos and voice messages). To wipe and start fresh:

```bash
sudo systemctl stop gradwall && sudo rm -rf /opt/gradwall/data && sudo mkdir -p /opt/gradwall/data/media && sudo chown -R gradwall:gradwall /opt/gradwall/data && sudo systemctl start gradwall
```

## 9. After the show: the afterglow

The afterglow is a website of the show: the hashtag huge in your accent colour, a thank-you message, the counts, and every photo, video, voice message and note in the order they arrived. It has filters (photos, videos, voice, words), plays voice messages with their waveforms, opens anything full screen, and has a **Slideshow** button that replays the whole show (voice messages and videos with sound). It works on phones.

It's a plain folder of files with no server code, so you can put it on any web host (a school web server, GitHub Pages, Netlify, Cloudflare Pages) or hand it out on a USB stick: opening `index.html` from the folder works too. It loads nothing from anywhere else: fonts, script and media are all inside it.

**Who goes in:**

- **Guests' uploads, only if they ticked** "Also keep it in the show's online archive after the event" on the upload page. That box is off unless they tick it. Their posts are shown at the show either way.
- **Hashtag posts from Instagram, Bluesky and Mastodon**, unless you untick that in Settings. They're credited and link to the original. They were posted publicly, but they belong to the people who made them, so consider leaving them out if the afterglow will be public.
- Only posts that were **on the wall** (approved), minus any you left out with **Leave out of afterglow**.

**Before the show:** in **Settings › Afterglow**, check **Ask guests on the upload page** is on (it is unless you turned it off). Without it, no guest uploads can go in.

**After the show:**

1. In **Settings › Afterglow**, write the message for the top of the page and choose whether search engines may list it (by default they're asked not to). Click **Save settings**.
   - **Show logo (optional):** click **Upload PNG…** in the same section. It goes at the top of the page, above the show's name, and on the wall screens (see section 4). Use a PNG with a see-through background in white or a light colour (the page is dark), ideally 400 pixels tall or more. Hidden details in the file (author, software, location) are removed when it's uploaded. It's saved right away and included in USB backups; **Remove** takes it off. Build the afterglow again after changing it.
2. Click **Build the afterglow**. It takes seconds on a Pi 4 or 5, and about a minute per 100 voice messages on a Pi 2 (an estimate). The status line says how many posts went in and the size.
3. Click **Preview ↗** to check it, then **Download .zip**.
4. Unzip it and upload the `afterglow` folder to your web host, with `index.html` at the top. For GitHub Pages, put the folder's contents in a repository and turn on Pages in its settings; for Netlify, drag the folder onto app.netlify.com/drop.

### Publishing it in a folder of your own site (SCCGRD.com/gradshow/2026)

The afterglow works in a folder of an existing site: every link inside it is relative, so it doesn't mind where it lives.

1. **Before the show,** type the address in **Settings › Afterglow › Afterglow web address**: `sccgrd.com/gradshow/2026` is enough. It's saved as `https://sccgrd.com/gradshow/2026/` (with `https://` and the closing slash). The QR cards, the afterglow moment and the page's own link details use it, so settle the address before you print the cards. It needn't be online yet.
2. **After the show,** build it and download the zip (above). Upload what's **inside** the `afterglow` folder into `gradshow/2026/` on the site, so the page is at `gradshow/2026/index.html` with `assets/`, `media/` and `posters/` beside it. Keep the folder names lower case: on most web hosts `GradShow` and `gradshow` are different folders.
3. **How you upload depends on what runs the site:**
   - **Ordinary web hosting** (cPanel, Plesk, a school web server; also a WordPress site on such hosting): the host's **File Manager**, or SFTP (FileZilla, Cyberduck), into the site's public folder (often `public_html`). Not through WordPress's Media Library: WordPress leaves real folders like this one alone.
   - **A site builder** (Squarespace, Wix, Webflow, Adobe Portfolio): these can't hold a folder of files. Put the afterglow on GitHub Pages or Netlify (step 4 above), then add a redirect in the builder's settings from `/gradshow/2026` to it. The printed QR codes keep working, because they point at sccgrd.com.
   - Check the host's upload size limit: the videos and posters make the zip large (the status line after building says how large).
4. **Check it on a phone,** over mobile data: `sccgrd.com/gradshow/2026` (without the slash, as people will type it) and a scan of a QR card. The page adds a missing slash itself, so it loads with its styles and media either way.
5. **Search engines:** the page asks not to be listed unless you untick **Ask search engines not to list it** before building.

Next year, build into `gradshow/2027/`: each year's page and QR codes stay where they are.

### Telling people about it: QR cards and the afterglow moment

Before the show, decide where the afterglow will live and put its address in **Settings › Afterglow › Afterglow web address** (for example `https://yourschool.edu/gradshow2026/`). It doesn't need to be online yet: the codes just need to point to the right place by the time people scan them.

- **Printable cards:** click **Print QR cards** under that setting (or open `/admin/cards/`). Choose business cards (3.5 × 2 in, 10 a page), postcards (6 × 4 in, 2 a page) or a poster, on US Letter or A4, light (better on office printers) or dark, with or without cut lines, and how many pages. Print at **100% / actual size**, not "fit to page". Scan one with a phone before printing the stack. Put them by the exit, on the plinths, in the goodie bags. The line under the hashtag is **Line on the QR cards** in the same settings.
- **On every screen:** **Moment › The afterglow QR code** (section 5) shows it big on the walls; a good moment for the last half hour.

Once the afterglow is online, scan a card again to be sure.

If someone asks for their post to come down later, use **Leave out of afterglow** and build again, or delete its `<article>` from `index.html` and its files from `media/` (the folder's `README.txt` explains).

**From the command line** (with the server running or stopped; it only reads the database):

```bash
sudo -u gradwall python3 /opt/gradwall/server/afterglow.py
```

Docker edition:

```bash
sudo docker exec -u gradwall gradwall python3 /opt/gradwall/server/afterglow.py
```

Either writes `afterglow/` and `afterglow-<hashtag>.zip` to `/opt/gradwall/data/afterglow/`. Add `--out <folder>` to write somewhere else (such as a USB stick) and `--no-zip` for just the folder.

**Space:** the build shares files with the Pi's own copies where it can, but the `.zip` is a full copy, about the size of all the media. If the SD card is nearly full, build onto a USB stick with `--out`.

## 10. Troubleshooting

| Problem | Fix |
|---|---|
| Guests' phones don't pop up the upload page | Make sure they joined the upload Wi-Fi, then have them open `http://gradshow.internal`. On the Pi: `systemctl status gradwall-guest-dns gradwall-guest-firewall`. |
| A wired screen gets no address (or one starting `169.254.`) | Check its cable and the switch port's light. On a smart switch, its port needs VLAN 1 untagged and PVID 1 ([Wiring the screens](docs/NETWORK-TRAFFIC.md#wiring-the-screens)). A screen Pi: was it set up with `--wired`? |
| After adding a switch, phones on the upload Wi-Fi get no address | On a smart switch, VLAN 20 must be **tagged** on both the server's port and the access point's port. Then do the "check the seal" test again. |
| Screens or laptop get no address from the access point's Wi-Fi | The access point is in router mode or its DHCP is on. Switch it to access point / bridge mode with DHCP off. Check the cable goes into the Pi's built-in port. |
| A phone on the upload Wi-Fi gets a `10.42.0.x` address, or can open `/admin/` | Wi-Fi 2 isn't tagged with VLAN 20 on the access point. Fix it before guests arrive. |
| Server Pi has no internet after switching to the access point | Its Ethernet port now goes to the access point. Use a USB-Ethernet adapter, USB tethering, or `--uplink-ssid` (section 3, A2). |
| Guests can't choose a video | Check **Allow videos** in Settings. If Settings says ffmpeg isn't installed: `sudo apt install ffmpeg`, then `sudo systemctl restart gradwall` (Docker: rebuild with `docker/setup-pi.sh`). |
| A video was uploaded but never reached Pending | It couldn't be converted (for example, the file was damaged). The reason is in `sudo journalctl -u gradwall -n 50` (Docker: `sudo docker logs gradwall`). |
| No sound from the wall | Only screens set up with `--sound` (or `?sound=1`) play sound. Check the Pi's sound output (right-click the speaker icon on its desktop; HDMI or the headphone jack) and the volume, then reload the wall. |
| A voice message shows the waveform but stays silent | It's on a silent screen, or the browser blocked autoplay. The kiosk allows it; a browser you opened yourself may not, so click once on the page. |
| An Instagram video shows only its caption, or doesn't play | Its card in the admin page says **▶ Video not saved:** and why; GradWall tries again at the next checks (3 times). Also look at the Instagram status line in Settings. "… without the video file" means Meta left the video out (often Reels with licensed music); students' posts then show a still frame, hashtag posts the caption only. Otherwise the download or conversion failed: `docker logs gradwall 2>&1 \| grep -i "video failed\|download failed" \| tail` (on a Pi: `journalctl -u gradwall`). To fetch a post again, delete it, then **Let them come back** under Instagram. |
| No sound from a wall opened in an ordinary browser (`?sound=1`) | Browsers don't play sound until someone clicks the page. The screen says **Click anywhere to turn the sound on**: click once and the sound comes on, for everything after it too. Screen Pis set up with `setup-display.sh` don't need the click: their kiosk browser is allowed to play sound by itself. A screen whose sound is blocked says **SOUND BLOCKED** under **Screens** in the admin page. For a screen nobody will touch, run it in the kiosk, or in Chrome or Edge started with `--autoplay-policy=no-user-gesture-required`. Also check the browser tab and the computer aren't muted. |
| Guests can't record a voice message | Check **Allow voice messages** in Settings. Some phones' browsers can't open the recorder: use **choose a recording you already have**. |
| The wall is blank or broken on a BrightSign | Update the player to the latest BrightSign OS 9. Open the URL on a laptop on the same Wi-Fi to rule out the network. Turn on local storage in the HTML5 state. |
| A BrightSign doesn't play the posters | Its URL needs `&posters=1`, and **Play the poster reel** must be on (**Posters**). A poster in red in the list couldn't be used: the row says why. Under **Screens** the player shows `poster:…` while one is on. |
| The projector doesn't play its reel, or plays it silently | Its address needs `reel=projector` (`REEL=projector` in `/etc/gradwall-display.env`), and **Play the projector reel** must be on (**Projector**). For sound, it also needs `--sound`, and the row needs **♪ sound** (the video had sound). Under **Screens** it shows `slide:…` while one is on. |
| A poster upload stops with "too big" or a 413 error | Each poster can be up to 500 MB. On a shared machine or an older install, get the latest GradWall and run its setup again (the web server's upload limit for posters came with the poster reel). |
| The Surface Hub has no **Leave a message** button | Open `https://gradshow.internal/listen/?booth=1` (with `https` and `?booth=1`). The yellow bar on the page says why: HTTPS missing, the booth or voice messages switched off in Settings, ffmpeg not installed, or the Hub isn't on the staff network. Testing on a laptop: open `http://localhost:8787/listen/?booth=1` (localhost, not the IP address). |
| The booth says it can't use the microphone | IT needs to allow it (Edge policy *AudioCaptureAllowedUrls*), and Teams may be holding the microphone. Test before the show; the listening station works without the booth. |
| Screens are slow to show new videos, or uploads crawl | See [docs/NETWORK-TRAFFIC.md](docs/NETWORK-TRAFFIC.md): wire the screens, cap each guest on the access point, lower **Largest video upload**. |
| The Surface Hub can't open `gradshow.internal` | It isn't on the staff Wi-Fi, or Edge treated the name as a search: type `http://` first. Fallback: `http://10.42.0.1/listen/`. |
| "Build the afterglow" fails | The message says why. "No space left" means the SD card is full: build onto a USB stick from the command line with `--out`. |
| No QR code on the wall | Set **QR / upload link** in Settings, and make sure **Show the QR code** and **Upload page** are on. |
| Phone can't open the upload page | The phone isn't on the show Wi-Fi (it may have fallen back to mobile data or the venue Wi-Fi). Have it join the upload Wi-Fi from the wall's QR code. |
| A source shows ✕ in Settings | Read the message. "HTTP 401" means a wrong password or token; "Host not found" means the Pi has no internet. |
| Wall stuck on an old version | Reload it (kiosk: `Ctrl`+`R`). It also reloads itself every 6 hours. |
| A screen shows offline under Screens | Check its power and signal (`nmcli -f IN-USE,SSID,SIGNAL dev wifi` on that Pi). It rejoins by itself once it's back in range. |
| Sources fail with "Host not found" | The server Pi has lost its internet uplink. Check the Ethernet or tethered phone. The wall keeps running meanwhile. |
| The moderation page says "Your connection is not private" | That device hasn't installed the show's CA (section 3, A4), or the server certificate ran out: run `sudo /opt/gradwall/deploy/setup-https.sh` again. If you changed the show's address, install the new CA. |
| Red **Pi clock is wrong** banner | The Pi started without internet time. If the laptop's time is right, click **Set the Pi's clock from this laptop**. If it says the Pi takes its time from the internet, check the laptop's clock instead. |
| **Server Pi** says "No backup stick" | Plug a USB stick into the server Pi (not a screen Pi). If it's in: it may be NTFS, which the Pi can't use; format it as exFAT. |
| The **Server Pi** buttons say the host helper isn't running | `sudo systemctl enable --now gradwall-host.path`, then check `sudo journalctl -u gradwall-host -n 20`. A backup from the terminal: `sudo python3 /opt/gradwall/deploy/host/gradwall-host.py backup`. |
| `502 Bad Gateway` | The backend stopped. Run `sudo journalctl -u gradwall -n 50` and `sudo systemctl restart gradwall`. |
| On a laptop: `AttributeError: 'str' object has no attribute 'removeprefix'` | That was a bug with Python 3.8; get the latest GradWall. Python 3.7 or older isn't supported (`python3 --version`). |
| Shared machine (Mac mini): the `gradwall` container keeps restarting | See [docs/SHARED-SERVER.md](docs/SHARED-SERVER.md), Troubleshooting: usually another service has port 80, 443 or 8080 (`setup-shared.sh --check`). |

## Files

```
server/app.py              backend: API, hashtag polling, SQLite, password check (standard library only)
server/reel.py             the poster reel's timeline (what plays when, on every poster screen)
server/afterglow.py        builds the afterglow archive site (also runs from the command line)
server/afterglow_site/     the afterglow page's CSS and script
web/display/               the wall (HTML/CSS/JS)
web/admin/                 moderation page
web/admin/cards/           printable afterglow QR cards
web/admin/sign/            printable upload sign (poster or table tent) with the QR code and house rules
web/submit/                phone upload page (photos, videos, voice messages)
web/listen/                listening station for voice messages, and the voice booth (?booth=1)
web/capture/               post-it wall capture station (opened from the private link in the admin page)
web/assets/                shared CSS, helpers, fonts, QR generator (qrcode-generator, MIT)
deploy/nginx-gradwall.conf nginx site
deploy/gradwall.service    systemd service
deploy/kiosk.sh            full-screen Chromium launcher (restarts the browser if it closes)
deploy/setup-ap-network.sh server Pi: both networks through a Wi-Fi access point (recommended)
deploy/setup-hotspot.sh    server Pi: show Wi-Fi from the Pi itself (small setups, Plan B)
deploy/setup-https.sh      server Pi: HTTPS for the moderation page, with the show's own CA
deploy/setup-tailscale.sh  server: moderate (and upload reels) from anywhere, privately, through Tailscale
deploy/setup-display.sh    screen Pi: join the show network, open the wall (or listening station) at boot
deploy/host/               runs as root on the server Pi: set the clock, USB backups, shut down (for the admin page)
deploy/guest/              upload Wi-Fi: firewall, DHCP/DNS, upload-only nginx site, services, enable-guest.sh
install.sh                 one-step Pi installer (no Docker)
Dockerfile, compose.yaml   the Docker edition (see docs/PI-DOCKER.md)
docker/                    container start-up, nginx settings, Docker settings, setup-pi.sh,
                           setup-shared.sh (a machine that runs other things too, see docs/SHARED-SERVER.md)
docs/show-day-checklist.html  printable show-day checklist (4 pages)
docs/lapn300-setup-sheet.html printable setup sheet for the Linksys LAPN300 access point (2 pages)
docs/NETWORK-TRAFFIC.md    how much traffic the show makes, and how to keep it flowing
docs/SHARED-SERVER.md      running the server on a shared Ubuntu machine (e.g. a Mac mini)
tests/test_sources.py      tests: parsers, media, afterglow, moments (python3 tests/test_sources.py)
tests/test_host.py         tests: clock, backups and shut down, without root (python3 tests/test_host.py)
tests/test_posters.py      tests: the poster reel's timeline, upload, conversion and controls (python3 tests/test_posters.py)
tests/test_reel_lanes.py   tests: each poster screen its own posters, tagged videos on all of them together
tests/test_reactions.py    tests: live reactions (limits, flood, settings)
tests/test_notes.py        tests: post-it wall (spots, the capture link, captures, undo, taking one off)
```
