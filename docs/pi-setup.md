# Setting up FlightBox on a Raspberry Pi 5

Step-by-step install on a **Raspberry Pi 5** with a **Waveshare 3.5inch RPi LCD (B) Rev2.0**
(480×320 IPS, XPT2046 resistive touch, sits on the GPIO header). Notes for other
screens are at the end.

The Pi runs **Raspberry Pi OS Lite** with no desktop. At boot it logs in
automatically, starts a minimal X11 display on the SPI screen, and runs FlightBox
as the only app (kiosk mode).

## What you need

- Raspberry Pi 5 and the official 27W USB-C power supply (Active Cooler recommended for 24/7)
- Waveshare 3.5inch RPi LCD (B), Rev2.0 printed on the back
- microSD card, 16 GB or larger
- A PC on the same network, for SSH (no monitor or keyboard needed)
- Internet: flight data comes from the free adsb.fi feed, no antenna needed

---

## 1. Flash the SD card (on your PC)

1. Open **Raspberry Pi Imager**.
2. **Device:** Raspberry Pi 5. **OS:** Raspberry Pi OS (other) → **Raspberry Pi OS Lite (64-bit)**.
   Don't use the desktop image, Legacy or Bullseye.
3. **Edit settings:** username **`pi`** (the steps assume it) and a password, your Wi-Fi
   network and country, time zone, and on the **Services** tab enable SSH.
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

Optional, but makes remote work (and AI agents) much easier: copy your SSH key, and let
`pi` use sudo without a password, as older Raspberry Pi OS images did by default:

```bash
ssh-copy-id pi@<pi-ip>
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
from Waveshare's guide, because the Pi 5 ignores them.

Shut down (`sudo poweroff`), **unplug the power**, and fit the screen on the **26 pins at
the end of the header away from the USB ports**, fully seated and not shifted by a row.
Power on, then check which framebuffer the screen got:

```bash
for f in /sys/class/graphics/fb*; do echo "$f: $(cat $f/name 2>/dev/null)"; done
```

Look for the `fb_ili9486` entry. On a Pi 5 with no HDMI monitor it's `fb0`.

## 6. Display, touch and kiosk start

```bash
sudo mkdir -p /etc/X11/xorg.conf.d
sudo tee /etc/X11/xorg.conf.d/99-spi-screen.conf >/dev/null <<'EOF'
Section "Device"
    Identifier "SPI LCD"
    Driver     "fbdev"
    Option     "fbdev" "/dev/fb0"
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

# start X on the console login (SSH logins are left alone)
cat >> ~/.bash_profile <<'EOF'
if [ -z "$DISPLAY" ] && [ "$(tty)" = "/dev/tty1" ]; then
  startx 2> /tmp/xorg_errors
fi
EOF

sudo raspi-config nonint do_boot_behaviour B2   # console auto-login
sudo reboot
```

FlightBox now starts by itself about 30 seconds after power-on.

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
| **Pure white screen** | The driver loaded but the panel isn't getting data. Check `cat /tmp/xorg_errors`, then the `fb0`/`fb1` setting in step 6. If X is fine, test touch (below). If touch never fires either, the screen is mis-seated or faulty, not a driver problem. |
| **Does touch reach the Pi at all?** | `grep ads7846 /proc/interrupts` and tap firmly. The count must go up. If it stays 0, the board isn't talking to the Pi. |
| **Taps in the wrong place** | Try the matrix live: `DISPLAY=:0 xinput set-prop "ADS7846 Touchscreen" "libinput Calibration Matrix" 0 -1 1 1 0 0 0 0 1`. Swap only: `0 1 0 1 0 0 0 0 1`; mirrored the other way: `0 1 0 -1 0 1 0 0 1`. Put the one that works into `99-calibration.conf`. |
| **Image upside down / sideways** | Add `,rotate=270` (or `90`) to the `dtoverlay=` line, then recalibrate touch. |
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
