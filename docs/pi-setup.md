# Setting up FlightBox on a Raspberry Pi 5 or 3B+

Step-by-step install on a **Raspberry Pi 5** or **Raspberry Pi 3 Model B+** with a
**Waveshare 3.5inch RPi LCD (B) Rev2.0** (480×320 IPS, XPT2046 resistive touch, sits on
the GPIO header). The app is the same on both; only the display setup differs, in steps
5 and 6 (marked **Pi 3B+**). A Pi 3B+ can instead use a **7" 800×480 DSI touchscreen**:
see [7" DSI screen](#7-dsi-screen-pi-3b) after step 6. Notes for other screens are at
the end.

| | Pi 5 | Pi 3B+ |
|---|---|---|
| Power | official 27 W USB-C | 5 V 2.5 A micro-USB |
| SPI screen framebuffer | `fb0` | `fb1` (the firmware's HDMI framebuffer is `fb0`) |
| HDMI KMS driver (`vc4-kms-v3d`) | leave on | **turn off**, or X draws to HDMI |
| FlightBox CPU use | low | about half of one core, ~45 °C, fine 24/7 |

The Pi runs **Raspberry Pi OS Lite** with no desktop. At boot it logs in
automatically, starts a minimal X11 display on the SPI screen, and runs FlightBox
as the only app (kiosk mode).

## What you need

- Raspberry Pi 5 and the official 27W USB-C power supply (Active Cooler recommended for 24/7),
  **or** a Raspberry Pi 3B+ and a 5 V 2.5 A micro-USB supply
- Waveshare 3.5inch RPi LCD (B), Rev2.0 printed on the back, **or** (Pi 3B+) a 7" 800×480
  DSI touchscreen that works like the official Raspberry Pi display (e.g. Hosyond 7")
- microSD card, 16 GB or larger
- A PC on the same network, for SSH (no monitor or keyboard needed)
- Internet: flight data comes from the free adsb.fi feed, no antenna needed

---

## 1. Flash the SD card (on your PC)

1. Open **Raspberry Pi Imager**.
2. **Device:** Raspberry Pi 5 or Raspberry Pi 3. **OS:** Raspberry Pi OS (other) →
   **Raspberry Pi OS Lite (64-bit)**. Don't use Legacy or Bullseye. The desktop image
   also works, but its boot splash and extra services aren't needed: if you use it,
   remove `quiet splash plymouth.ignore-serial-consoles` from `/boot/firmware/cmdline.txt`.
3. **Edit settings:** username **`pi`** (the steps assume it) and a long, unique password
   (keep it in a password manager), your Wi-Fi network and country, time zone, and on
   the **Services** tab enable SSH. Best: pick **Allow public-key authentication only**
   and paste your SSH public key (`cat ~/.ssh/id_ed25519.pub`; no key yet? run
   `ssh-keygen -t ed25519` first, or make one in your password manager). Then the Pi
   never accepts passwords over the network at all.
4. Write the card, put it in the Pi (screen **not** attached yet) and power on.
   The first boot takes a few minutes and reboots once.

## 2. Connect over SSH

```bash
ssh pi@<hostname>.local
```

If the `.local` name doesn't resolve, find the Pi's IP in your router's device list,
or scan for Raspberry Pi hardware addresses (they start with `d8:3a:dd`, `2c:cf:67` or
`88:a2:9e`):

```bash
for i in $(seq 1 254); do ping -c1 -W1 192.168.0.$i >/dev/null & done; wait
ip neigh | grep -iE 'd8:3a:dd|2c:cf:67|88:a2:9e'
```

If you didn't add a key in the Imager, copy it over now (it asks for the password once):

```bash
ssh-copy-id pi@<pi-ip>
```

Optional, but makes remote work (and AI agents) much easier: let `pi` use sudo without a
password, as older Raspberry Pi OS images did by default. Only do this once password
logins are off (see [Lock it down](#lock-it-down-recommended)): with both, anyone who
guesses the password owns the box.

```bash
ssh -t pi@<pi-ip> 'echo "pi ALL=(ALL) NOPASSWD: ALL" | sudo tee /etc/sudoers.d/010_pi-nopasswd && sudo chmod 440 /etc/sudoers.d/010_pi-nopasswd'
```

## 3. Update and install packages (on the Pi)

```bash
O="-o Acquire::Retries=5 -o Acquire::http::Timeout=30"   # the mirror sometimes stalls
sudo apt-get $O update && sudo apt-get $O -y full-upgrade
sudo apt-get $O install -y git python3-pygame python3-requests \
  xserver-xorg xinit x11-xserver-utils xserver-xorg-video-fbdev \
  xserver-xorg-input-evdev xinput-calibrator
```

## 4. Get FlightBox and set your location

```bash
git clone <this repo's URL> ~/flightbox
cp ~/flightbox/flightbox.local.example.json ~/flightbox/flightbox.local.json
# optional: airline logos (third-party, not in the repo)
git clone --depth 1 https://github.com/sexym0nk3y/airline-logos /tmp/airline-logos
mkdir -p ~/flightbox/logos && cp /tmp/airline-logos/logos/*.png ~/flightbox/logos/
nano ~/flightbox/flightbox.local.json
```

Set `HOME_LAT` / `HOME_LON` to your location. Any setting at the top of
`flightbox.py` can be overridden in this file. It's ignored by git, so private values
never end up in the repo.

| Setting | What it does |
|---|---|
| `HOME_LAT`, `HOME_LON` | Your location (the code's default is London Heathrow) |
| `RADIUS_NM` | Search radius in nautical miles (default 10) |
| `MIN_ALT_FT`, `MAX_ALT_FT` | Ignore planes below / above these altitudes |
| `USE_METRIC`, `CLOCK_24H` | Units and clock format |
| `ROTATE_SECONDS`, `IDLE_PAGE_SECONDS` | Time per flight card / idle page in the rotation |
| `IDLE_IN_ROTATION`, `MAP_PAGE` | Include the idle screen / the radar map in the rotation |
| `IDLE_SCENE_SECONDS` | With no planes, how long each idle scene plays (if there are several) |

## 5. Install the screen driver

```bash
mkdir -p ~/waveshare35b && cd ~/waveshare35b
wget https://files.waveshare.com/wiki/common/Waveshare35b-v2.zip
unzip Waveshare35b-v2.zip
sudo cp waveshare35b-v2.dtbo /boot/firmware/overlays/
sudo cp /boot/firmware/config.txt /boot/firmware/config.txt.bak
printf '\n# Waveshare 3.5inch RPi LCD (B) Rev2.0 - FlightBox\ndtparam=spi=on\ndtoverlay=waveshare35b-v2\n' | sudo tee -a /boot/firmware/config.txt
```

Note: the overlays folder is `/boot/firmware/overlays/`. Vendor guides that say
`/boot/overlays/` are for older OS versions. Skip the `hdmi_*` / `display_rotate` lines
from Waveshare's guide, because current OS versions ignore them.

**Pi 3B+ only:** turn off the HDMI KMS driver. With it on, X picks the HDMI output as its
main screen (FlightBox runs but you only see the login text on the SPI screen), and no
X config can make the `fbdev` screen win while it's loaded:

```bash
sudo sed -i 's/^dtoverlay=vc4-kms-v3d$/#dtoverlay=vc4-kms-v3d   # off: SPI screen only/' /boot/firmware/config.txt
```

Shut down (`sudo poweroff`), **unplug the power**, and fit the screen on the **26 pins at
the end of the header away from the USB ports**, fully seated and not shifted by a row.
Power on, then check which framebuffer the screen got:

```bash
for f in /sys/class/graphics/fb*; do echo "$f: $(cat $f/name 2>/dev/null)"; done
```

Look for the `fb_ili9486` entry. On a Pi 5 with no HDMI monitor it's `fb0`; on a
Pi 3B+ with the KMS driver off it's `fb1` (`fb0` is `BCM2708 FB`, the HDMI one).

## 6. Display, touch and kiosk start

```bash
# a stable name for the SPI screen, whichever /dev/fbN it gets
sudo tee /etc/udev/rules.d/99-fb-spi.rules >/dev/null <<'EOF'
SUBSYSTEM=="graphics", KERNEL=="fb[0-9]*", ATTR{name}=="fb_ili9486", SYMLINK+="fb_spi"
EOF

# X draws on the SPI screen with the fbdev driver. The path must be a real /dev/fbN
# (fbdev rejects the fb_spi symlink); ~/.bash_profile below keeps it up to date.
sudo mkdir -p /etc/X11/xorg.conf.d
sudo tee /etc/X11/xorg.conf.d/99-spi-screen.conf >/dev/null <<'EOF'
Section "Device"
    Identifier "SPI LCD"
    Driver     "fbdev"
    Option     "fbdev" "/dev/fb0"
EndSection
EOF
# Pi 3B+ only: also bind the screen explicitly. Otherwise X picks the "kms" device
# from /usr/share/X11/xorg.conf.d/20-noglamor.conf and fails with "no screens found".
sudo tee -a /etc/X11/xorg.conf.d/99-spi-screen.conf >/dev/null <<'EOF'

Section "Screen"
    Identifier "SPI Screen"
    Device     "SPI LCD"
EndSection
EOF
# touch: X uses libinput, which ignores evdev's "Calibration"/"SwapAxes" options.
# On the Waveshare (B) the touch axes are turned 90 degrees from the image; this
# matrix swaps them and mirrors left-right (tested: right = next page, left = previous)
sudo tee /etc/X11/xorg.conf.d/99-calibration.conf >/dev/null <<'EOF'
Section "InputClass"
    Identifier   "calibration"
    MatchProduct "ADS7846 Touchscreen"
    Option "CalibrationMatrix" "0 -1 1 1 0 0 0 0 1"
EndSection
EOF

# X runs FlightBox as its only program, with screen blanking off
cat > ~/.xinitrc <<'EOF'
xset s off -dpms s noblank 2>/dev/null
exec python3 /home/pi/flightbox/flightbox.py
EOF

# start X on the console login (SSH logins are left alone), first pointing the X
# config at whichever /dev/fbN the SPI screen got this boot (needs passwordless sudo,
# step 2; without it, set the right fbN in 99-spi-screen.conf by hand)
cat >> ~/.bash_profile <<'EOF'
if [ -z "$DISPLAY" ] && [ "$(tty)" = "/dev/tty1" ]; then
  FB=$(readlink -f /dev/fb_spi 2>/dev/null)
  [ -n "$FB" ] && sudo -n sed -i "s#\"/dev/fb[0-9]*\"#\"$FB\"#" /etc/X11/xorg.conf.d/99-spi-screen.conf
  startx 2> /tmp/xorg_errors
fi
EOF

sudo raspi-config nonint do_boot_behaviour B2   # console auto-login
sudo reboot
```

FlightBox now starts by itself about 30 seconds after power-on (about a minute on a
Pi 3B+).

## 7" DSI screen (Pi 3B+)

Tested on a Pi 3B+ with a Hosyond 7" 800×480 touchscreen on the DSI ribbon connector
(the kind that works like the official Raspberry Pi display). Not tested on a Pi 5.

The firmware drives it by itself: with `vc4-kms-v3d` **off** (as in step 5) it shows up
as `/dev/fb0` at 800×480, and its touch panel as the `raspberrypi-ts` input (same ribbon,
no extra wires, no calibration file). So instead of the SPI parts of steps 5 and 6:

```bash
# no SPI screen driver: comment out its overlay if you added it (keep vc4-kms-v3d off)
sudo sed -i 's/^dtoverlay=waveshare35b-v2/#dtoverlay=waveshare35b-v2/' /boot/firmware/config.txt

# X draws on the firmware framebuffer
sudo tee /etc/X11/xorg.conf.d/99-spi-screen.conf >/dev/null <<'EOF'
Section "Device"
    Identifier "LCD"
    Driver     "fbdev"
    Option     "fbdev" "/dev/fb0"
EndSection

Section "Screen"
    Identifier "LCD Screen"
    Device     "LCD"
EndSection
EOF
```

Use step 6's `~/.xinitrc` and auto-login as they are, but in `~/.bash_profile` leave out
the two lines that rewrite the fbN from `/dev/fb_spi` (just `startx`). The 3.5" touch
calibration file (`99-calibration.conf`) only matches the ADS7846, so it can stay.

Then tell FlightBox the screen size in `~/flightbox/flightbox.local.json`:

```json
"SCREEN_W": 800, "SCREEN_H": 480, "LED_PITCH": 4, "PIXEL_ASPECT": 1.076
```

`LED_PITCH` 4 gives a 200×120 LED grid; every page lays itself out from the grid size.
`PIXEL_ASPECT` is there because these panels' pixels aren't square: 800×480 pixels on a
154×86 mm glass makes each pixel ~7.6 % wider than tall, so without it everything looks
a little fat. With it, pictures are drawn that much narrower across the full 200 columns
while text keeps its normal font (how it works: README, "Screen sizes"). Leave it out on
square-pixel screens.

Reboot (`sudo reboot`). To go back to the 3.5" screen, undo the `config.txt` line, put
back step 6's `99-spi-screen.conf` and `.bash_profile` lines, and remove the four settings.

## Lock it down (recommended)

A Pi left with its default setup accepts password logins on SSH from anywhere it can be
reached. Your router usually blocks the internet on IPv4, but with IPv6 every device
gets its own public address, and then only the router's IPv6 firewall stands between
the Pi and the internet. These steps make the Pi safe on its own. Do them after
the key login works.

**1. Keys only, no root login.** Keep this SSH session open, and test from a *second*
terminal before closing it, so a mistake can't lock you out:

```bash
printf '%s\n' 'PasswordAuthentication no' 'KbdInteractiveAuthentication no' \
  'PermitRootLogin no' 'AuthenticationMethods publickey' \
  | sudo tee /etc/ssh/sshd_config.d/00-lockdown.conf
sudo sshd -t && sudo systemctl reload ssh
```

From another terminal: `ssh pi@<pi-ip> true` should work, and
`ssh -o PubkeyAuthentication=no pi@<pi-ip>` should say `Permission denied (publickey)`.
(The `00-` file wins over Raspberry Pi OS's own `50-cloud-init.conf`, which turns
passwords on.)

**2. A firewall: SSH only from your home network.** Change `192.168.0.0/24` to your
network (the first three numbers of the Pi's IP, then `.0/24`). FlightBox only makes
outgoing connections, so it needs nothing else open:

```bash
sudo apt-get install -y nftables
sudo tee /etc/nftables.conf >/dev/null <<'EOF'
#!/usr/sbin/nft -f
flush ruleset
table inet filter {
  chain input {
    type filter hook input priority 0; policy drop;
    iif lo accept
    ct state established,related accept
    ct state invalid drop
    ip protocol icmp accept
    ip6 nexthdr icmpv6 accept
    udp dport 546 ip6 saddr fe80::/10 accept                       # DHCPv6
    udp dport 5353 accept                                          # mDNS (<hostname>.local)
    tcp dport 22 ip saddr 192.168.0.0/24 accept                    # SSH from home (IPv4)
    tcp dport 22 ip6 saddr { fe80::/10, fc00::/7 } accept          # SSH from home (IPv6)
    tcp dport 22 reject with tcp reset
  }
  chain forward { type filter hook forward priority 0; policy drop; }
  chain output  { type filter hook output priority 0; policy accept; }
}
EOF
sudo nft -c -f /etc/nftables.conf && sudo systemctl enable --now nftables
```

To try it with a safety net first, run `sudo systemd-run --on-active=120 nft flush
ruleset` just before the last line: the rules are wiped after 2 minutes unless you stop
that timer (`sudo systemctl stop 'run-*.timer'`) once SSH still works. On Tailscale, also
add `iifname "tailscale0" accept` to reach it from your tailnet.

**3. Switch off what FlightBox doesn't use.** `rpcbind` (for network file shares) listens
on every address by default:

```bash
sudo systemctl disable --now rpcbind.socket rpcbind.service
```

Check with `sudo ss -tulnp`: only `sshd` on port 22 and `avahi-daemon` (mDNS) should be
listening.

## Turning it off

Pulling the plug while the Pi is **starting up or saving settings** can corrupt files.
It once left a Pi 3B+ with empty Wi-Fi config files, so it booted with no network. Shut
it down first (`ssh pi@<pi-ip> sudo poweroff`, or an add-on's shutdown, see the README),
wait ~30 s, then unplug. The Pi 3B+ has no power button.

## Updating

```bash
ssh pi@<pi-ip> 'cd ~/flightbox && git pull && pkill -f flightbox.py; sudo systemctl restart getty@tty1'
```

## Adding another Wi-Fi network

Over SSH:

```bash
sudo nmcli connection add type wifi con-name "<SSID>" ssid "<SSID>" \
  wifi-sec.key-mgmt wpa-psk wifi-sec.psk "<password>"
```

Existing networks stay saved, and the Pi joins whichever one is in range.
Without SSH access, with the SD card in a PC: a one-time script on the boot partition,
hooked in via `systemd.run=` in `cmdline.txt` (the same method Raspberry Pi Imager uses),
can write a NetworkManager keyfile to `/etc/NetworkManager/system-connections/`.

## Troubleshooting

| Problem | Fix |
|---|---|
| **SPI screen shows login / boot text, FlightBox is running** | X is drawing to HDMI. Pi 3B+: turn off `vc4-kms-v3d` (step 5) and add the `Screen` section (step 6). Check `grep -E "FBDEV|modeset" ~/.local/share/xorg/Xorg.0.log`: you want `FBDEV(0): using /dev/fbN`, not `modeset(0)`. |
| **`no screens found` in the X log** | `fbdev` path is wrong (check step 5's list; it must be a real `/dev/fbN`, not `/dev/fb_spi`), or the Pi 3B+ `Screen` section is missing. |
| **Boots but never joins Wi-Fi** | Probably unplugged mid-boot: look for empty files with `sudo ls -la /etc/netplan/`. Re-add the networks (below), as plain NetworkManager keyfiles. |
| **Pure white screen** | The driver loaded but the panel isn't getting data. Check `cat /tmp/xorg_errors`, then the `fb0`/`fb1` setting in step 6. If X is fine, test touch (below). If touch never fires either, the screen is mis-seated or faulty, not a driver problem. |
| **Does touch reach the Pi at all?** | `grep ads7846 /proc/interrupts` and tap firmly. The count must go up. If it stays 0, the board isn't talking to the Pi. |
| **Taps in the wrong place** | Try the matrix live: `DISPLAY=:0 xinput set-prop "ADS7846 Touchscreen" "libinput Calibration Matrix" 0 -1 1 1 0 0 0 0 1`. Swap only: `0 1 0 1 0 0 0 0 1`; mirrored the other way: `0 1 0 -1 0 1 0 0 1`. Put the one that works into `99-calibration.conf`. |
| **Image upside down / sideways** | Add `,rotate=270` (or `90`) to the `dtoverlay=` line, then recalibrate touch. |
| **7" screen: everything looks a bit wide** | Set `"PIXEL_ASPECT": 1.076` in `flightbox.local.json` (see [7" DSI screen](#7-dsi-screen-pi-3b)). |
| **7" screen stays black, FlightBox is running** | Check `cat /sys/class/graphics/fb0/name` (`BCM2708 FB`) and `cat /sys/class/graphics/fb0/virtual_size` (`800,480`), and that `99-spi-screen.conf` points at `/dev/fb0` with `vc4-kms-v3d` off. |
| **No flights shown** | Check `HOME_LAT`/`HOME_LON`, raise `RADIUS_NM`, and test `curl -sI https://opendata.adsb.fi`. At night there may simply be nothing flying. |
| **App crashes** | Run it by hand to see the error: `DISPLAY=:0 python3 ~/flightbox/flightbox.py` |
| **Stop the kiosk** | `pkill -f flightbox.py`. It starts again at the next boot (or `sudo systemctl restart getty@tty1`). |

**Don't run goodtft `LCD-show` / `LCD35-show` scripts on a Pi 5 with a current OS.** They
replace `config.txt` with an old template, copy overlays to the wrong folder, and overwrite
`~/.bash_profile`, `/etc/rc.local` and `/etc/inittab`. If you need one of their overlays,
copy only the `.dtb` file into `/boot/firmware/overlays/` as `<name>.dtbo`.

### Other 3.5" SPI screens

All of these are ILI9486 + XPT2046 on the same pins (DC = GPIO24, RESET = GPIO25,
touch IRQ = GPIO17). Only the panel's start-up sequence and SPI speed differ.

| Screen | Overlay |
|---|---|
| Waveshare (A) | `waveshare35a` from `Waveshare35a.zip` |
| Waveshare (B) Rev2.0 | `waveshare35b-v2` from `Waveshare35b-v2.zip` |
| Generic "3.5inch RPi Display" / MPI3501 | `tft35a` (goodtft LCD-show `usr/tft35a-overlay.dtb`) |
| MHS-3.5 | `mhs35` (goodtft LCD-show `usr/mhs35-overlay.dtb`) |
