# Handling the network traffic

How much traffic the show produces, where it goes, what can choke, and what to set so it doesn't. Written for the GradWall setup in the README: one server Pi, one access point broadcasting **GradShow-Wall** (staff) and **GradShow-Share** (guest uploads, VLAN 20), a projector Pi, two BrightSign players and a Surface Hub.

## The short version

1. **Wire what you can.** Every screen with an Ethernet port (the Pis, the BrightSign players, the Surface Hub) is steadier on a cable than on Wi-Fi, and it leaves the air to the guests' phones. See [Wiring the screens](#wiring-the-screens).
2. **Use a Pi 4 or Pi 5 as the server for a busy show.** A Pi 2B works, but its single 100 Mbit network port and slow video conversion are the first things to run out.
3. **Cap each guest on the access point** (about 20 Mbps per phone on GradShow-Share, 10 Mbps with a Pi 2B), so one big upload can't slow everyone else down.
4. **Set Largest video upload to 100 MB** (50 MB with a Pi 2B) in Settings › Upload page. Guests with a huge clip are told straight away, before they spend a minute uploading it.
5. **Keep the staff Wi-Fi for staff gear.** Only the screens and the admin laptop join it. Personal phones and laptops stay off, because everything on it shares the Pi's internet uplink.

The pages themselves are light: everything else in this document is about media, mostly video.

## What travels where

Measured on the GradWall code, with the default settings.

| Traffic | Size | How often | Network |
|---|---|---|---|
| Wall checking for changes | ~0.3 KB (a "304, nothing new" reply) | every 5 s per wall | staff |
| Wall list after a change | ~15 KB compressed for 200 posts (~63 KB raw) | only when something changed | staff |
| Listening station checking for messages | ~0.3 KB, or a few KB after a change | every 10 s | staff |
| Admin page | a few KB per refresh, plus thumbnails | every 5 s while open | staff |
| A photo on the wall | 0.3–0.8 MB (guest photos are resized to 2000 px on the phone before sending) | once per screen; screens keep media for 7 days | staff |
| A video on the wall | ~2–3 Mbps at 720p: a 20 s clip is about 5–8 MB | once per screen, usually; repeats come from the screen's cache | staff |
| A voice message | ~0.7 MB a minute, plus a ~20 KB waveform GIF | when played | staff |
| A guest photo upload | 0.5–2 MB | per guest | guest |
| A guest video upload | **10–60 MB** for a 20–30 s phone clip (the whole file is sent; the Pi trims it afterwards) | per guest | guest |
| A voice-booth message (Surface Hub) | under 1 MB a minute | per message | staff |
| Social sources (Bluesky, Mastodon, Instagram) | a few KB per check, plus each new image or video once | every 60 s per source | internet |

**What this adds up to.** Four screens idling cost well under 1 kbps. A new video reaching all four screens is roughly 30 MB spread over a few seconds. One guest uploading one video is a single burst of tens of MB. **Guest video uploads are by far the biggest traffic on the night**, followed by screens fetching new videos. Everything else is noise.

## Where it can choke

In the order they usually bite:

### 1. Wi-Fi airtime

Both Wi-Fi names come from the same radios, so a phone uploading on GradShow-Share and a BrightSign fetching a video on GradShow-Wall take turns on the same channel. A phone at the edge of the room with a weak signal uploads slowly *and* takes up more airtime for every megabyte. What helps:

- Wired screens (they no longer need airtime at all).
- The per-client limit on GradShow-Share (below).
- Taking slow, old Wi-Fi speeds off (below), so far-away phones don't drag the channel down.
- Putting the access point central and high, as the README says.

### 2. The cable from the Pi to the access point

Every byte between the two networks and the screens crosses the Pi's one Ethernet port.

- **Pi 4 or 5:** gigabit. It won't run out at a grad show.
- **Pi 2B:** 100 Mbit, on the same USB 2 bus as the USB-Ethernet adapter that carries the internet. Count on about 50–90 Mbps in practice for uploads, screens and the internet together. Fine for a calm show; at a rush of video uploads, screens can be slow to pick up new videos.

### 3. Video conversion on the Pi

This is a CPU limit rather than a network one, but it's where a busy show is felt first. Videos are converted one at a time:

- H.264 clips up to 1080p and **up to 6 Mbps** (Mastodon, most social video, lighter phone clips) are only trimmed: about a second.
- Everything else (iPhone HEVC, 4K, and ordinary phone clips at 10–17 Mbps) is converted to 720p at about 2–3 Mbps. This keeps each video light for every screen that plays it, at the cost of CPU: seconds on a Pi 4 or 5, **minutes per clip on a Pi 2B**.

If videos pile up in "Getting a video ready", lower **Longest video on the wall** to 10 seconds (roughly halves conversion time), or untick **Allow videos** for half an hour. Photos and voice messages keep flowing.

### 4. The internet uplink

Only the server Pi needs the internet, for the social sources, and they need very little. But the Pi also shares its connection with everything on the staff Wi-Fi, so:

- **Personal devices on GradShow-Wall** can eat a tethered phone's data allowance with cloud backups and updates. Keep the staff passphrase to the people running the show.
- **The Surface Hub** may download Windows and Teams updates. Ask IT to pause updates for the show day, or mark the GradShow-Wall connection as *metered* on the Hub (Settings › Network & Internet › the Wi-Fi network › Metered connection), which holds most updates back.
- **BrightSign players** may contact BSN.cloud if they're set up for it. That's small.

Guests' phones on GradShow-Share have **no internet** (the upload network is sealed), so their photo backups and app updates can't use your uplink at all. A side effect: some phones notice there's no internet and quietly switch to mobile data. The upload page still works through the Wi-Fi name, but if a guest says "the page won't load", have them turn off mobile data for a moment.

## Wiring the screens

Every screen in the plan has an Ethernet port: the screen Pis, the BrightSign players and the Surface Hub. If a cable can reach, use it. Wired screens take no Wi-Fi airtime at all, which leaves the whole radio to guests' uploads. **With a 2.4 GHz-only access point (such as the Linksys LAPN300), wire every screen**: one 2.4 GHz channel is a lot less room than a dual-band access point has.

```
Server (show port) ── switch ──┬── access point  (PoE switch port, or through a PoE injector)
                               ├── projector Pi
                               ├── BrightSign 1
                               ├── BrightSign 2
                               └── Surface Hub
```

- Anything plugged into the switch is on the **staff** network (it gets a `10.42.0.x` address). That's right for screens, and it's why **nothing a guest controls may be plugged in**: keep the switch and its spare ports out of reach.
- Ethernet is good to **300 ft (100 m) per cable**. Use Cat6, and tape cables down across walkways (or run them along walls).
- **Screen Pis:** `sudo ./deploy/setup-display.sh --wired --name "Projector"` (add `--ssid` and `--password` too for Wi-Fi as a backup if the cable is pulled). **BrightSign:** choose Ethernet in the player's network setup, addresses on DHCP. **Surface Hub:** plug it in; it uses the cable by itself.
- Check each wired screen appears under **Screens** in the admin page, and that its address starts `10.42.0.`.

**Which switch.**

| | What it does | Example |
|---|---|---|
| **PoE smart switch** (recommended) | Powers the access point itself (no injector), and keeps the upload network off the screen ports | an 8-port gigabit "Easy Smart" / "Smart Managed Plus" switch with PoE and **802.1Q VLANs**, such as TP-Link TL-SG108PE or Netgear GS308EP (about $60–90) |
| Unmanaged switch + the PoE injector | Simplest. The upload network's tagged traffic also reaches the screen ports, where the screens ignore it | any gigabit switch (about $20) |

Look for **802.3af** (or 802.3at, which also powers af devices) on the PoE ports if the switch powers the access point. The LAPN300 is an 802.3af device.

**Setting up a smart switch** (in its web page or app, under *VLAN › 802.1Q VLAN*; leave everything else at its defaults):

| Port | VLAN 1 (staff, default) | VLAN 20 (uploads) | PVID |
|---|---|---|---|
| Server's show port | untagged | **tagged** | 1 |
| Access point | untagged | **tagged** | 1 |
| Every screen port | untagged | not a member | 1 |
| Spare ports | untagged, or turn the port off | not a member | 1 |

Then even a screen cable in the wrong port can't reach the upload network, and a guest's phone on the upload Wi-Fi can't reach a screen. Change the switch's admin password, and do the **check the seal** test from the README (section 3, A2, step 4) after wiring.

## Settings on the access point

Names differ between brands; look for these in the access point's own app or web page.

| Setting | GradShow-Wall (staff) | GradShow-Share (guests) |
|---|---|---|
| Band | 5 GHz only, if every staff device supports it (Pi 3B+/4/5, BrightSign, Surface Hub, recent laptops all do). Otherwise both | Both bands, with **band steering** on, so phones that can use 5 GHz do |
| Band, on a 2.4 GHz-only access point (e.g. LAPN300) | 2.4 GHz: keep it for the admin laptop and staff, with the screens wired | 2.4 GHz. Pick channel 1, 6 or 11, whichever is quietest at the venue, at 20 MHz |
| Per-client rate limit | none | **20 Mbps** up and down (10 Mbps with a Pi 2B) |
| Max clients | none | about 60 (more phones than that and everyone gets slow) |
| Client isolation | off (the admin laptop doesn't need to reach screens, but nothing breaks) | **on** (as the README says) |

Radio-wide settings:

- **Airtime fairness: on.** A phone with a weak signal can't hog the channel.
- **Minimum data rate / legacy rates: 12 Mbps or higher**, if offered (turns off 802.11b). Far-away phones then join a better spot or another network instead of slowing everyone down.
- **WMM: on** (it's needed for fast Wi-Fi anyway).
- **Channel width:** 20 MHz on 2.4 GHz; 40 or 80 MHz on 5 GHz. In a venue with a lot of other Wi-Fi around, 40 MHz is the safer choice.
- **Channels:** pick a fixed channel rather than "auto" on show day, after looking at what the venue already uses (most access point apps show a channel scan), so the access point doesn't hop channels mid-show.

## Settings in GradWall

All in the admin page, Settings › Upload page:

| Setting | Default | For a busy show |
|---|---|---|
| Largest video upload | 200 MB | **100 MB** (Pi 4/5) or **50 MB** (Pi 2B). The upload page refuses bigger files before sending them, with a message saying so |
| Longest video on the wall | 20 s | 10–15 s: shorter videos convert faster and weigh less on every screen |
| Allow videos | on | Untick it for a while if conversion falls behind; photos and voice keep working |
| Voice booth at the listening station | on | Leave on: booth messages are small |

The Pi also limits how hard any one phone can push: nginx turns away more than about 10 upload attempts a minute from one address, and the app allows **6 uploads per phone per 10 minutes**. The voice booth on the Surface Hub has its own allowance (30 per 10 minutes) so a queue at the booth never uses up a guest's.

**A tip for iPhone users:** clips recorded with *Settings › Camera › Formats › Most Compatible* are H.264, which the Pi converts much faster than the default HEVC. It's worth a line on the sign next to the QR code if your server is a Pi 2B.

## What the code already does

So you know what you don't need to set:

- The wall, listening station and admin page **only download the post list when it changes**; the rest of the time the Pi answers "nothing new" in a few hundred bytes.
- The Pi **compresses** page code and post lists (gzip): the wall's list shrinks to about a quarter.
- Screens **keep photos and videos for 7 days**, so a video shown 40 times in the evening is usually downloaded once per screen.
- Guest **photos are resized on the phone** before they're sent.
- Videos are **converted to 720p at 2–3 Mbps** unless they're already light enough to play as they are.
- Social media is **downloaded to the Pi once**, never streamed from the internet by each screen, so the wall keeps playing if the internet drops.

## On the night: what to watch

- **Admin page, Pending:** many cards stuck on "Getting a video ready" means conversion is behind. Shorten videos or pause them.
- **Admin page, Screens:** a screen going "offline" now and then on Wi-Fi is a sign of weak signal or a busy channel. Wire it, or move the access point.
- **The access point's app:** most show the number of phones on each network and how busy the channel is. A channel above about 70% busy is full: wire screens and lower the per-client limit.
- **On the Pi**, `nload` or `iftop` (both `sudo apt install`) show live traffic per network port, if you want numbers.
