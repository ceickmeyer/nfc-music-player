# NFC Music Player for Raspberry Pi

An NFC-controlled music player that plays albums from a USB drive when you place NFC stickers on an RC522 reader. Perfect for creating a physical music collection that anyone can use!

## ✨ Features

- **Physical Music Control**: Place NFC stickers to instantly play albums
- **Shuffle Support**: Configure albums to play in shuffled order
- **Internet Radio**: Live DC-area stations (WAMU, WPFW, WTMD, WTOP, …) from the web page or a sticker
- **Plug & Play**: Just connect your USB drive with MP3 albums
- **Activity Logging**: Track what's been played and when
- **Auto-start**: Runs automatically on boot
- **Simple Setup**: Interactive configuration tool included

## 🛠 Hardware Requirements

- Raspberry Pi 3 or newer
- RC522 RFID/NFC Reader module
- NFC stickers/tags (NTAG213 recommended)
- USB drive with MP3 albums
- 3.5mm speakers or headphones
- Jumper wires for connections

## 🔌 Wiring Diagram

Connect the RC522 to your Raspberry Pi:

| RC522 Pin | Raspberry Pi Pin | GPIO |
|-----------|------------------|------|
| SDA/SS    | Pin 24          | GPIO 8 |
| SCK       | Pin 23          | GPIO 11 |
| MOSI      | Pin 19          | GPIO 10 |
| MISO      | Pin 21          | GPIO 9 |
| IRQ       | Not connected   | - |
| GND       | Pin 6           | Ground |
| RST       | Pin 22          | GPIO 25 |
| 3.3V      | Pin 1           | 3.3V |

## 📁 USB Drive Setup

Organize your music like this:

```
USB_Drive/
├── Album 1/
│   ├── 01-song1.mp3
│   ├── 02-song2.mp3
│   └── 03-song3.mp3
├── Album 2/
│   ├── track01.mp3
│   └── track02.mp3
└── Greatest Hits/
    ├── hit1.mp3
    └── hit2.mp3
```

- Each folder = one album
- Only MP3 files supported
- Files play in alphabetical order (unless shuffled)

## 🚀 Installation

### 0. Flash the OS

Use **Raspberry Pi OS Lite (64-bit)** — no desktop environment. It boots straight to a console/SSH, which avoids any dependency on a graphical login session (some auto-mount tooling only triggers from a logged-in desktop session, which you don't want on a headless jukebox).

Flash with **Raspberry Pi Imager**, and use the advanced options (gear icon / Ctrl+Shift+X) to pre-configure, before first boot:
- Hostname
- Enable SSH (key or password)
- WiFi SSID + password
- Username/password

This gets you a Pi that's SSH-reachable on first boot with no monitor/keyboard needed.

### 1. Enable SPI
```bash
sudo raspi-config
# Navigate to: Interface Options > SPI > Enable
sudo reboot
```

### 2. Install Dependencies

Current Raspberry Pi OS (Bookworm/Debian 13) blocks plain `pip3 install` system-wide (PEP 668, "externally-managed-environment"). Use apt for what's packaged, and `--break-system-packages` for what isn't:
```bash
sudo apt update
sudo apt install -y python3-pip git python3-pygame python3-mutagen samba samba-common-bin exfatprogs
sudo apt install -y --no-install-recommends mpv   # plays the internet radio streams
sudo pip3 install --break-system-packages mfrc522
```

### 3. Clone Repository

This repo's actual app files live one level down, at `nfc-music-player/`. The systemd service expects `main.py` directly at `/home/<user>/nfc-music-player/main.py`, so pull the inner folder up to avoid a double-nested path:
```bash
cd ~
git clone https://github.com/yourusername/nfc-music-player.git nfc-music-player-src
cp -r nfc-music-player-src/nfc-music-player ~/nfc-music-player
cd ~/nfc-music-player
mkdir -p logs
```

### 4. Mount the USB Music Drive

Don't rely on desktop auto-mount (udisks2/gvfs) — it's typically tied to a logged-in graphical session, which a headless box doesn't have, and it names the mountpoint after the drive's volume label, which can drift. Instead, mount it explicitly by UUID in `/etc/fstab` so it's there on every boot regardless of login state:
```bash
lsblk -f   # find the drive's UUID (the FAT32 partition holding your music)
sudo mkdir -p /media/$USER/MUSIC
echo 'UUID=YOUR-DRIVE-UUID /media/YOUR_USER/MUSIC vfat defaults,uid=1000,gid=1000,umask=022,nofail 0 2' | sudo tee -a /etc/fstab
sudo mount -a
ls /media/$USER/MUSIC   # should show your album folders
```
`nofail` is important — it means the Pi still boots fine even if the drive isn't plugged in.

### 5. Test Hardware
```bash
# Test NFC reader
python3 test_rfid.py

# Test USB drive detection
python3 test_usb.py
```

### 6. Configure Albums & NFC Tags
```bash
python3 generate_config.py
```

This interactive tool will:
- Find your USB drive and scan for albums
- Let you map NFC stickers to specific albums
- Ask if you want each album to play shuffled
- Create the configuration file

Confirm the `usb_mount_path` it picks matches the fstab mountpoint from step 4.

### 7. Test the System
```bash
python3 main.py
```

Place your configured NFC stickers on the reader to test!

### 8. Set Up Auto-Start
```bash
sudo cp nfc-music.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now nfc-music.service
sudo systemctl status nfc-music.service --no-pager
```

### 9. Set Up the Samba Share

So you can manage music from another computer:
```bash
sudo tee -a /etc/samba/smb.conf > /dev/null <<'EOF'

[MUSIC]
   path = /media/YOUR_USER/MUSIC
   browseable = yes
   read only = no
   guest ok = no
   valid users = YOUR_USER
EOF
sudo smbpasswd -a $USER
sudo systemctl enable --now smbd nmbd
```
Browse to it from another Linux machine via `smb://<pi-ip>/` (e.g. in Dolphin's address bar), or sanity-check without a GUI: `smbclient -L <pi-ip> -U $USER`.

### 10. Confirm WiFi Auto-Connects

```bash
nmcli connection show                 # find your WiFi connection name
nmcli connection show "<name>" | grep autoconnect
sudo nmcli connection modify "<name>" connection.autoconnect yes
sudo systemctl enable NetworkManager
```

### 11. Prove It Survives a Reboot

The real test — reboot and verify everything comes up with zero manual intervention:
```bash
sudo reboot
```
Then from another machine (don't touch the Pi's keyboard/monitor):
```bash
ping <pi-ip>
ssh <user>@<pi-ip>
```
Once back in: `systemctl status NetworkManager nfc-music smbd nmbd --no-pager` should show all four active, and `ls /media/$USER/MUSIC` should show your albums.

## 🎵 Usage

1. **Play Music**: Place any configured NFC sticker on the reader
2. **Stop Music**: Remove the sticker from the reader
3. **Switch Albums**: Remove current sticker and place a different one
4. **Check Logs**: View `logs/activity.log` for play history

## ⚙️ Configuration

The `config.json` file stores your settings:

```json
{
  "usb_mount_path": "/media/cody/MUSIC",
  "nfc_mappings": {
    "123456789": {
      "album": "Greatest Hits",
      "shuffle": false
    },
    "987654321": {
      "album": "Dance Party",
      "shuffle": true
    }
  },
  "audio_settings": {
    "volume": 0.7
  }
}
```

### Adding New NFC Tags

1. Run the system and place a new NFC sticker on the reader
2. Check console output or `logs/activity.log` for the NFC ID
3. Either:
   - Re-run `python3 generate_config.py` to add it interactively
   - Or manually edit `config.json` and restart the service

### Internet Radio

Stations live in `stations.json` (name, dial position, tagline, stream URL) and show up as a
"Radio · DC" strip above the albums on the web page. They play through `mpv`, since pygame can't
play streams; the player hands the sound card over the same way it does for AirPlay.

To put a station on a sticker, map the tag to it in `config.json`:
```json
"584185431776": {"station": "WAMU"}
```
Taking the sticker off stops the radio. AirPlay pauses the radio and tunes back in when it ends.
Stream URLs can be found on [Radio Browser](https://www.radio-browser.info/).

## 🔧 Troubleshooting

### No Audio Output
```bash
# Check audio devices
aplay -l

# Set to 3.5mm jack
sudo amixer cset numid=3 1

# Set to HDMI
sudo amixer cset numid=3 2

# Adjust volume
alsamixer
```

### NFC Not Reading
- Verify all wiring connections
- Ensure SPI is enabled: `sudo raspi-config`
- Try different NFC stickers
- Check with: `python3 test_rfid.py`

### USB Drive Not Found
- Check mount point: `lsblk`
- Update `usb_mount_path` in config.json
- Ensure drive is FAT32 formatted
- Test with: `python3 test_usb.py`

### Service Not Starting
```bash
# Check service status
sudo systemctl status nfc-music.service

# View logs
sudo journalctl -u nfc-music.service -f

# Restart service
sudo systemctl restart nfc-music.service
```
If it says `Unit nfc-music.service could not be found`, it was never installed — see step 8 of Installation.

### `pip3 install` Fails with "externally-managed-environment"
Current Raspberry Pi OS blocks system-wide pip installs (PEP 668). Use `sudo pip3 install --break-system-packages <package>`, or prefer the apt-packaged version where one exists (`python3-pygame`, `python3-mutagen`).

### USB Drive Not Auto-Mounting After Reboot
Desktop auto-mount (udisks2/gvfs) generally requires a logged-in graphical session, which a headless Lite install doesn't have — so the drive can show up fine when you manually `mount` it over SSH but never auto-mount on boot. Fix: mount it explicitly by UUID via `/etc/fstab` (see Installation step 4) rather than relying on auto-mount. Also note: unplugging/replugging a USB drive without a stable fstab entry will often change its device name (`/dev/sda1` → `/dev/sdb1` → ...) — this is normal and harmless once you're mounting by UUID, since the UUID doesn't change.

### WiFi Doesn't Reconnect After Reboot
Check that both the connection profile and the NetworkManager service are set to start automatically:
```bash
nmcli connection show
sudo nmcli connection modify "<connection-name>" connection.autoconnect yes
sudo systemctl enable NetworkManager
```
If the Pi hangs at boot around `Reached target Bluetooth` or similar for more than ~2-3 minutes, `NetworkManager-wait-online.target` may be stuck waiting on a connection. It normally times out after ~90s and continues; if it's truly hung, `sudo systemctl disable NetworkManager-wait-online.target` removes that boot-time dependency (not required for this project — Samba and the music service don't need network to be up before they start).

### Backspace/Terminal Rendering Issues Over SSH
If backspace acts like forward-delete, or you see `WARNING: terminal is not fully functional`, it's a `$TERM`/terminfo mismatch between your local terminal and the Pi. Fix for the session:
```bash
export TERM=xterm-256color
```
Also avoid pasting multiple `sudo` commands as one block — if the first one is waiting on a password prompt, the following lines can get consumed as input and produce confusing errors.

### SSH Says "REMOTE HOST IDENTIFICATION HAS CHANGED"
Expected after reflashing the SD card — the Pi has a new host key. If you know that's why (not an actual MITM), clear the stale entry:
```bash
ssh-keygen -R <pi-ip-or-hostname>
```

## 📊 Activity Logging

All activity is logged to `logs/activity.log`:

```
2024-01-15 14:30:25 | NFC: 123456789 | Album: Greatest Hits | Action: started
2024-01-15 14:35:12 | NFC: 123456789 | Album: Greatest Hits | Action: stopped
2024-01-15 14:36:45 | NFC: 987654321 | Album: Dance Party | Action: started_shuffled
```

## 🎯 Project Structure

Repo layout (as cloned):
```
nfc-music-player/            # git repo root
├── README.md
├── setup.sh
└── nfc-music-player/        # the actual app — copy this up a level on the Pi (see Installation step 3)
    ├── main.py                 # Main application
    ├── generate_config.py      # Interactive setup tool
    ├── config.json            # NFC mappings and settings (created by generate_config.py, gitignored)
    ├── music_player.py        # Audio playback handler
    ├── nfc_reader.py          # NFC reading functionality
    ├── logger.py              # Activity logging
    ├── test_rfid.py           # Hardware test utility
    ├── test_usb.py            # USB detection test
    ├── nfc-music.service      # Systemd service file
    └── logs/
        └── activity.log       # Play history
```

On the Pi, the service expects the app files directly at `~/nfc-music-player/main.py` — not nested.

## 🤝 Contributing

1. Fork the repository
2. Create a feature branch (`git checkout -b feature/amazing-feature`)
3. Commit changes (`git commit -m 'Add amazing feature'`)
4. Push to branch (`git push origin feature/amazing-feature`)
5. Open a Pull Request

## 📝 License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

## 🙏 Acknowledgments

- Uses the [mfrc522 library](https://github.com/pimylifeup/MFRC522-python) for NFC reading
- Built with [pygame](https://pygame.org) for audio playback
- Inspired by vinyl record players and physical music collections

---

**Enjoy your physical digital music collection! 🎶**
## 🌐 Web UI, Shuffle & AirPlay

- **Web page** on port 80 (`http://jukebox.local`): a tile per album with cover art, tap to play, plus skip / stop / volume. The volume slider sets the ALSA hardware master, so it covers AirPlay too. API: `GET /api/state`, `GET /api/albums`, `POST /api/play {"album": …}`, `/api/skip`, `/api/stop`, `/api/volume {"volume": 0–1}`, `/api/airplay/disconnect`.
- **Shuffle**: the first tile plays every MP3 on the drive in random order. Its cover is a mosaic of the album covers (rebuilt when the albums change). Map a sticker to the album name `"Shuffle"` in `config.json` to start it with a tag.
- **AirPlay** ("Stereo"): `shairport-sync` from apt, config in [`deploy/shairport-sync.conf`](deploy/shairport-sync.conf). Its session hooks tell the player to hand over the sound card (ALSA dmix hangs on the Pi's headphone jack), and the player resumes where it stopped when AirPlay ends. A sticker or web click cuts AirPlay off, which needs the sudoers rule in [`deploy/sudoers-jukebox`](deploy/sudoers-jukebox).
- The service unit needs `AmbientCapabilities=CAP_NET_BIND_SERVICE` for port 80 (see `nfc-music-player/nfc-music.service`).
