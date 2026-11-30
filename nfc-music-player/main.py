#!/usr/bin/env python3
import os
# SDL (pygame) otherwise swallows SIGTERM, so `systemctl stop` waited 90s for a SIGKILL
os.environ.setdefault('SDL_NO_SIGNAL_HANDLERS', '1')

import json
import re
import signal
import subprocess
import threading
import time

from nfc_reader import NFCReader
from music_player import MusicPlayer
from radio import RadioPlayer, load_stations
from logger import ActivityLogger


class NFCMusicController:
    """Three sources share one speaker:

    - sticker: always wins. A new sticker cuts off AirPlay and replaces web playback.
    - web: a click on the web page plays like a "virtual sticker" (also cuts off AirPlay).
    - AirPlay ("Stereo"): pauses whatever is playing; that resumes when AirPlay ends.
    - Radio: a station (web tile, or a sticker mapped to {"station": "WAMU"}) plays through
      mpv instead of pygame. It behaves like an album: it replaces whatever is playing.

    The Pi's headphone driver can't mix two programs (ALSA dmix hangs on bcm2835), so the
    sound card is handed over: pygame closes it while AirPlay or the radio plays and
    reopens it after.
    """

    REMOVE_AFTER_MISSES = 3  # x 0.5s polls = ~1.5s
    SHUFFLE = 'Shuffle'      # virtual album (web tile, or map a sticker to "Shuffle")

    def __init__(self):
        self.load_config()
        self.nfc_reader = NFCReader()
        self.music_player = MusicPlayer(self.config)
        self.stations = load_stations()
        self.radio = RadioPlayer(volume=self.config['audio_settings'].get('volume', 0.7))
        self.paused_station = None    # station cut off by AirPlay, restarted when it ends
        self.logger = ActivityLogger()
        self.lock = threading.RLock()

        self.present_tag = None       # tag currently sitting on the reader
        self.source = None            # 'tag' | 'web' | None: who started current music
        self.source_tag = None        # the tag id when source == 'tag'
        self.airplay_active = False
        self.paused_by_airplay = False

    def load_config(self):
        with open('config.json', 'r') as f:
            self.config = json.load(f)

    def get_album_info(self, nfc_id):
        mapping = self.config['nfc_mappings'].get(nfc_id)
        if not mapping:
            return None, False
        if isinstance(mapping, str):
            return mapping, False
        return mapping.get('album'), mapping.get('shuffle', False)

    def get_station(self, nfc_id=None, name=None):
        """The station a sticker is mapped to ({"station": "WAMU"}), or one by name."""
        if nfc_id is not None:
            mapping = self.config['nfc_mappings'].get(nfc_id)
            name = mapping.get('station') if isinstance(mapping, dict) else None
        if not name:
            return None
        return next((s for s in self.stations if s['name'].lower() == name.lower()), None)

    def station_list(self):
        return [{k: s.get(k, '') for k in ('name', 'freq', 'tagline')} for s in self.stations]

    def albums(self):
        """All album folders, with the shuffle setting from their sticker (default shuffle)."""
        shuffle_by_album = {}
        for mapping in self.config['nfc_mappings'].values():
            if isinstance(mapping, str):
                shuffle_by_album[mapping] = False
            else:
                shuffle_by_album[mapping.get('album')] = mapping.get('shuffle', False)
        root = self.config['usb_mount_path']
        try:
            names = sorted((n for n in os.listdir(root)
                            if os.path.isdir(os.path.join(root, n)) and not n.startswith('.')),
                           key=lambda n: n.lower().removeprefix('the '))
        except OSError:
            names = sorted(shuffle_by_album)
        albums = [{'name': n, 'shuffle': shuffle_by_album.get(n, True)}
                  for n in names if n != self.SHUFFLE]
        # Virtual first "album": every song on the drive, shuffled
        return [{'name': self.SHUFFLE, 'shuffle': True, 'all': True}] + albums

    # ---------- state changes (all under self.lock) ----------

    def _cut_airplay(self):
        if not self.airplay_active:
            return
        print("✂️  Cutting off AirPlay")
        self.airplay_active = False
        # Restarting the receiver drops the iPhone's session. Run detached so the
        # receiver's end-of-play hook (which calls back into us) can't deadlock.
        subprocess.Popen(['sudo', '-n', 'systemctl', 'restart', 'shairport-sync'],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _stop_radio(self):
        self.paused_station = None
        if self.radio.is_playing:
            self.radio.stop()  # waits for mpv to close the sound card

    def _start_radio(self, station, source, tag=None):
        self._stop_radio()
        self.music_player.stop()
        self.music_player.release_device()
        if not self.radio.play(station):
            self.music_player.reacquire_device()
            return False
        self.source = source
        self.source_tag = tag
        self.paused_by_airplay = False
        return True

    def _start(self, album, shuffle, source, tag=None):
        self._stop_radio()
        if album == self.SHUFFLE:
            ok = self.music_player.play_all(self.SHUFFLE)
        else:
            ok = self.music_player.play_album(album, shuffle=shuffle)
        if not ok:
            print(f"❌ Album '{album}' not found or no MP3 files")
            return False
        self.source = source
        self.source_tag = tag
        self.paused_by_airplay = False
        return True

    def _stop(self):
        self._stop_radio()
        self.music_player.stop()
        self.source = None
        self.source_tag = None
        self.paused_by_airplay = False

    def handle_new_tag(self, nfc_id):
        with self.lock:
            self.present_tag = nfc_id
            station = self.get_station(nfc_id)
            if station:
                print(f"📻 Tag detected! Tuning to {station['name']}")
                self._cut_airplay()
                if self._start_radio(station, 'tag', nfc_id):
                    self.logger.log_activity(nfc_id, station['name'], "started_radio")
                return
            album, shuffle = self.get_album_info(nfc_id)
            if not album:
                print(f"❓ Unknown NFC ID: {nfc_id}")
                print("Add this ID to config.json to map it to an album")
                self.logger.log_activity(nfc_id, "Unknown", "unknown_tag")
                return
            shuffle_text = " (shuffled)" if shuffle else ""
            print(f"🎵 Tag detected! Playing album: {album}{shuffle_text}")
            self._cut_airplay()
            if self._start(album, shuffle, 'tag', nfc_id):
                self.logger.log_activity(nfc_id, album, "started_shuffled" if shuffle else "started")

    def handle_tag_removed(self):
        with self.lock:
            nfc_id, self.present_tag = self.present_tag, None
            if self.source != 'tag' or self.source_tag != nfc_id:
                return  # music came from the web page (or nothing); leave it
            station = self.get_station(nfc_id)
            if station:
                print(f"🛑 Tag removed - stopping radio: {station['name']}")
                self._stop()
                self.logger.log_activity(nfc_id, station['name'], "stopped_radio")
                return
            album, shuffle = self.get_album_info(nfc_id)
            print(f"🛑 Tag removed - stopping playback of: {album or 'Unknown'}")
            self._stop()
            self.logger.log_activity(nfc_id, album or "Unknown",
                                     "stopped_shuffled" if shuffle else "stopped")

    def web_play(self, album):
        with self.lock:
            match = next((a for a in self.albums() if a['name'] == album), None)
            if not match:
                return False
            print(f"🌐 Web: playing {album}")
            self._cut_airplay()
            ok = self._start(album, match['shuffle'], 'web')
            if ok:
                self.logger.log_activity("WEB", album, "started_web")
            return ok

    def web_play_station(self, name):
        with self.lock:
            station = self.get_station(name=name)
            if not station:
                return False
            print(f"🌐 Web: tuning to {station['name']}")
            self._cut_airplay()
            ok = self._start_radio(station, 'web')
            if ok:
                self.logger.log_activity("WEB", station['name'], "started_radio_web")
            return ok

    def _now_label(self):
        station = self.radio.station or self.paused_station
        return station['name'] if station else self.music_player.current_album

    def web_stop(self):
        with self.lock:
            if self.source:
                self.logger.log_activity("WEB", self._now_label() or "", "stopped_web")
            self._stop()

    def web_skip(self):
        with self.lock:
            if self.radio.is_playing or self.paused_station:
                return  # nothing to skip on live radio
            if not self.music_player.is_paused:
                self.music_player.skip()

    # Master volume = the sound card's hardware "PCM" control, so it applies to sticker,
    # web and AirPlay audio alike (AirPlay's own volume from the phone scales on top).
    AMIXER = ['amixer', '-q', '-M', '-c', 'Headphones']

    def master_volume(self):
        try:
            out = subprocess.run(['amixer', '-M', '-c', 'Headphones', 'sget', 'PCM'],
                                 capture_output=True, text=True, timeout=2).stdout
            m = re.search(r'\[(\d+)%\]', out)
            return int(m.group(1)) / 100 if m else None
        except Exception:
            return None

    def web_volume(self, volume):
        pct = int(round(max(0.0, min(1.0, float(volume))) * 100))
        subprocess.run(self.AMIXER + ['sset', 'PCM', f'{pct}%'], timeout=2)

    def _take_back_speaker(self):
        if self.paused_station:
            station, self.paused_station = self.paused_station, None
            self.paused_by_airplay = False
            self.radio.play(station)  # pygame keeps the card released
            return
        if self.paused_by_airplay:
            self.paused_by_airplay = False
            self.music_player.resume_after_release()
        else:
            self.music_player.reacquire_device()

    def web_disconnect_airplay(self):
        with self.lock:
            if not self.airplay_active:
                return
            self._cut_airplay()
            self._take_back_speaker()

    def airplay_started(self):
        with self.lock:
            print("📱 AirPlay started")
            self.airplay_active = True
            if self.radio.is_playing:
                station = self.radio.station
                self.radio.stop()  # live radio can't pause; it restarts when AirPlay ends
                self.paused_station = station
                self.paused_by_airplay = True
            mp = self.music_player
            if mp.is_playing and not mp.is_paused:
                self.paused_by_airplay = True
            mp.release_device()

    def airplay_ended(self):
        # Checked before taking the lock: when we cut AirPlay off ourselves, this hook
        # fires while we may be holding the lock and waiting for the sound card.
        if not self.airplay_active:
            return
        def later():
            time.sleep(0.5)  # give the receiver a moment to close the sound card
            with self.lock:
                if self.airplay_active:
                    return  # a new AirPlay session started meanwhile
                self._take_back_speaker()
        with self.lock:
            if not self.airplay_active:
                return
            print("📱 AirPlay ended")
            self.airplay_active = False
        threading.Thread(target=later, daemon=True).start()

    def state(self):
        volume = self.master_volume()
        with self.lock:
            station = self.radio.station or self.paused_station
            if station:
                return {
                    'album': station['name'],
                    'song': self.radio.now_playing(),
                    'radio': True,
                    'freq': station.get('freq', ''),
                    'tagline': station.get('tagline', ''),
                    'source': self.source,
                    'paused': self.paused_station is not None,
                    'airplay': self.airplay_active,
                    'volume': volume if volume is not None else 0,
                }
            mp = self.music_player
            return {
                'album': mp.current_album if mp.is_playing else None,
                'song': mp.get_current_song(),
                'source': self.source,
                'paused': mp.is_paused and self.paused_by_airplay,
                'airplay': self.airplay_active,
                'volume': volume if volume is not None else 0,
            }

    # ---------- main loop ----------

    def run(self):
        print("NFC Music Player started...")
        print("Monitoring for NFC tags...")
        if not os.path.exists(self.config['usb_mount_path']):
            print(f"⚠️  USB drive not found at: {self.config['usb_mount_path']}")
        else:
            print(f"✅ Music path: {self.config['usb_mount_path']}")

        try:
            import web
            web.start(self, port=self.config.get('web_port', 80))
        except Exception as e:
            print(f"⚠️  Web server failed to start: {e}")

        try:
            missed_polls = 0
            while True:
                nfc_id = self.nfc_reader.read_tag()
                if nfc_id:
                    missed_polls = 0
                    if nfc_id != self.present_tag:
                        self.handle_new_tag(nfc_id)
                elif self.present_tag:
                    # Only treat the tag as removed after several misses in a row
                    missed_polls += 1
                    if missed_polls >= self.REMOVE_AFTER_MISSES:
                        missed_polls = 0
                        self.handle_tag_removed()
                time.sleep(0.5)
        except KeyboardInterrupt:
            print("\nShutting down...")
            self.radio.stop()
            self.music_player.stop()
            self.nfc_reader.cleanup()


def _sigterm(*_):
    raise KeyboardInterrupt


if __name__ == "__main__":
    controller = NFCMusicController()
    # Registered after pygame/SDL init so SDL can't replace it
    signal.signal(signal.SIGTERM, _sigterm)
    controller.run()
