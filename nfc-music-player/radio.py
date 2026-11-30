"""Internet radio: plays a stream through mpv (pygame can't play streams).

The Pi's headphone output can only be opened by one program at a time, so the
controller makes pygame let go of the sound card before calling play(), the same
handoff used for AirPlay.
"""
import json
import os
import shutil
import socket
import subprocess
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
STATIONS_FILE = os.path.join(HERE, 'stations.json')
IPC_PATH = '/tmp/jukebox-mpv.sock'
AUDIO_DEVICE = 'alsa/plughw:CARD=Headphones,DEV=0'


def load_stations():
    """[{name, freq, tagline, url}] from stations.json (empty list if missing)."""
    try:
        with open(STATIONS_FILE) as f:
            return [s for s in json.load(f) if s.get('name') and s.get('url')]
    except (OSError, ValueError) as e:
        print(f"⚠️  No radio stations loaded: {e}")
        return []


class RadioPlayer:
    RETRY_DELAY = 5  # seconds before restarting mpv after the stream drops

    def __init__(self, volume=0.7):
        self.volume = volume  # mpv software volume, matched to the album player's
        self.station = None   # dict of the station that should be playing, or None
        self.proc = None
        self.lock = threading.RLock()
        self._title = None
        self._title_at = 0.0
        self._gen = 0         # bumped on every play/stop so old watchdogs quit

    @staticmethod
    def available():
        return shutil.which('mpv') is not None

    @property
    def is_playing(self):
        return self.station is not None

    def play(self, station):
        with self.lock:
            self.stop()
            if not self.available():
                print("❌ mpv is not installed (sudo apt install mpv)")
                return False
            self.station = station
            self._gen += 1
            self._spawn()
            threading.Thread(target=self._watchdog, args=(self._gen,), daemon=True).start()
            print(f"📻 Radio: {station['name']}")
            return True

    def _spawn(self):
        try:
            os.unlink(IPC_PATH)
        except FileNotFoundError:
            pass
        self._title = None
        self.proc = subprocess.Popen(
            ['mpv', '--no-video', '--no-terminal', '--really-quiet',
             '--ao=alsa', f'--audio-device={AUDIO_DEVICE}',
             f'--volume={int(self.volume * 100)}',
             '--cache=yes', '--cache-secs=10',
             '--stream-lavf-o=reconnect=1,reconnect_streamed=1,reconnect_delay_max=10',
             '--user-agent=jukebox-radio/1.0',
             f'--input-ipc-server={IPC_PATH}',
             self.station['url']],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _watchdog(self, gen):
        """Restart mpv if the stream dies while this station should still be playing."""
        while True:
            time.sleep(1)
            with self.lock:
                if gen != self._gen or not self.station:
                    return
                if self.proc and self.proc.poll() is None:
                    continue
                print(f"⚠️  Radio stream ended, retrying in {self.RETRY_DELAY}s")
            time.sleep(self.RETRY_DELAY)
            with self.lock:
                if gen != self._gen or not self.station:
                    return
                self._spawn()

    def stop(self):
        """Stop mpv and wait until it has closed the sound card."""
        with self.lock:
            self._gen += 1
            if self.station:
                print("🛑 Stopping radio")
            self.station = None
            self._title = None
            proc, self.proc = self.proc, None
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)

    def now_playing(self):
        """The stream's current song/show title (ICY metadata), cached for 3s."""
        if not self.station:
            return None
        if time.monotonic() - self._title_at < 3:
            return self._title
        self._title_at = time.monotonic()
        title = self._ipc('media-title')
        # With no ICY title mpv falls back to the URL or file name; hide that
        url_name = self.station['url'].split('?')[0].rstrip('/').rsplit('/', 1)[-1]
        if not title or title == url_name or '/' in title or title.startswith('http'):
            title = None
        self._title = title
        return title

    def _ipc(self, prop):
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(0.5)
                s.connect(IPC_PATH)
                s.sendall(json.dumps({'command': ['get_property', prop]}).encode() + b'\n')
                buf = b''
                while b'\n' not in buf:
                    chunk = s.recv(4096)
                    if not chunk:
                        break
                    buf += chunk
                for line in buf.split(b'\n'):
                    if not line:
                        continue
                    msg = json.loads(line)
                    if 'error' in msg:  # skip async events, take the reply
                        return msg.get('data') if msg['error'] == 'success' else None
        except (OSError, ValueError):
            pass
        return None
