import pygame
import os
import glob
import threading
import random
import time


class MusicPlayer:
    def __init__(self, config):
        pygame.mixer.pre_init(frequency=22050, size=-16, channels=2, buffer=512)
        pygame.mixer.init()
        self.device_released = False
        self.track_offset = 0.0  # seconds into the track when play() was last called

        self.config = config
        self.current_playlist = []
        self.current_index = 0
        self.current_album = None
        self.is_playing = False
        self.is_paused = False
        self.is_shuffled = False
        self.playback_thread = None
        self._skip = False

        self.volume = config['audio_settings'].get('volume', 0.7)
        pygame.mixer.music.set_volume(self.volume)
        print(f"Audio initialized - Volume: {int(self.volume*100)}%")

    def play_album(self, album_name, shuffle=False):
        album_path = os.path.join(self.config['usb_mount_path'], album_name)

        if not os.path.exists(album_path):
            print(f"❌ Album path not found: {album_path}")
            return False

        mp3_files = sorted(glob.glob(os.path.join(album_path, "*.mp3")))
        if not mp3_files:
            print(f"❌ No MP3 files found in {album_path}")
            return False

        self.stop()
        if not self.reacquire_device():
            print("❌ Audio device busy, can't play")
            return False

        if shuffle:
            random.shuffle(mp3_files)
        self.is_shuffled = shuffle
        self.current_playlist = mp3_files
        self.current_index = 0
        self.current_album = album_name
        self.is_playing = True
        self.is_paused = False

        shuffle_text = " (shuffled)" if shuffle else ""
        print(f"🎵 Starting album: {album_name}{shuffle_text} ({len(mp3_files)} tracks)")

        self.playback_thread = threading.Thread(target=self._play_loop, daemon=True)
        self.playback_thread.start()
        return True

    def play_all(self, label="Shuffle"):
        """Every MP3 on the drive, shuffled (the web page's "Shuffle" album)."""
        root = self.config['usb_mount_path']
        mp3_files = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith('.')]
            mp3_files += [os.path.join(dirpath, f) for f in filenames
                          if f.lower().endswith('.mp3') and not f.startswith('.')]
        if not mp3_files:
            print(f"❌ No MP3 files found under {root}")
            return False

        self.stop()
        if not self.reacquire_device():
            print("❌ Audio device busy, can't play")
            return False

        random.shuffle(mp3_files)
        self.is_shuffled = True
        self.current_playlist = mp3_files
        self.current_index = 0
        self.current_album = label
        self.is_playing = True
        self.is_paused = False
        print(f"🔀 Shuffling everything ({len(mp3_files)} tracks)")

        self.playback_thread = threading.Thread(target=self._play_loop, daemon=True)
        self.playback_thread.start()
        return True

    def _play_loop(self):
        playlist = self.current_playlist
        while self.is_playing and playlist is self.current_playlist and playlist:
            try:
                current_song = playlist[self.current_index]
                track_info = f"♪ Now playing: {os.path.basename(current_song)}"
                if self.is_shuffled:
                    track_info += f" [track {self.current_index + 1}/{len(playlist)}]"
                print(track_info)

                self._skip = False
                while self.is_paused and self.is_playing:  # device may be handed to AirPlay
                    pygame.time.wait(100)
                if not self.is_playing:
                    break
                self.track_offset = 0.0
                pygame.mixer.music.load(current_song)
                pygame.mixer.music.play()

                # get_busy() is False while paused, so keep waiting while paused
                while self.is_playing and not self._skip and (
                        self.is_paused or pygame.mixer.music.get_busy()):
                    pygame.time.wait(100)

                if self.is_playing:
                    self.current_index = (self.current_index + 1) % len(playlist)
                    if not self._skip:
                        pygame.time.wait(500)

            except Exception as e:
                print(f"❌ Playback error: {e}")
                if self.is_playing and playlist:
                    self.current_index = (self.current_index + 1) % len(playlist)
                    pygame.time.wait(1000)
                else:
                    break

    def pause(self):
        if self.is_playing and not self.is_paused:
            self.is_paused = True
            pygame.mixer.music.pause()
            print("⏸  Paused")

    def resume(self):
        if self.is_playing and self.is_paused:
            self.is_paused = False
            pygame.mixer.music.unpause()
            print("▶️  Resumed")

    def position(self):
        try:
            return self.track_offset + max(0, pygame.mixer.music.get_pos()) / 1000.0
        except pygame.error:
            return self.track_offset

    def release_device(self):
        """Pause (remembering the spot in the track) and free the sound card for AirPlay."""
        if self.device_released:
            return
        if self.is_playing and not self.is_paused:
            self.track_offset = self.position()
            self.is_paused = True  # the play loop checks this before touching the mixer
            pygame.mixer.music.pause()
            print(f"⏸  Paused at {self.track_offset:.0f}s")
        time.sleep(0.25)  # let the play loop settle into its paused wait
        pygame.mixer.quit()
        self.device_released = True
        print("🔈 Sound card released")

    def reacquire_device(self, timeout=8.0):
        """Re-open the sound card (AirPlay may take a moment to let go of it)."""
        if not self.device_released:
            return True
        deadline = time.monotonic() + timeout
        while True:
            try:
                pygame.mixer.init()
                break
            except pygame.error as e:
                if time.monotonic() > deadline:
                    print(f"❌ Couldn't reopen sound card: {e}")
                    return False
                time.sleep(0.3)
        pygame.mixer.music.set_volume(self.volume)
        self.device_released = False
        print("🔊 Sound card reacquired")
        return True

    def resume_after_release(self):
        """Reopen the card and continue the paused track from where it stopped."""
        if not self.reacquire_device():
            return False
        if self.is_playing and self.is_paused and self.current_playlist:
            song = self.current_playlist[self.current_index]
            pygame.mixer.music.load(song)
            pygame.mixer.music.play(start=self.track_offset)
            self.is_paused = False
            print(f"▶️  Resumed at {self.track_offset:.0f}s")
        return True

    def skip(self):
        if self.is_playing:
            self._skip = True
            pygame.mixer.music.stop()

    def set_volume(self, volume):
        self.volume = max(0.0, min(1.0, float(volume)))
        if not self.device_released:
            pygame.mixer.music.set_volume(self.volume)

    def stop(self):
        if self.is_playing:
            stop_text = "🛑 Stopping playback"
            if self.is_shuffled:
                stop_text += " (shuffled)"
            print(f"{stop_text}...")

        self.is_playing = False
        self.is_paused = False
        self.is_shuffled = False
        if not self.device_released:
            pygame.mixer.music.stop()

        if self.playback_thread and self.playback_thread.is_alive():
            self.playback_thread.join(timeout=2)

        self.current_playlist = []
        self.current_index = 0
        self.current_album = None

    def get_current_song(self):
        if self.is_playing and self.current_playlist:
            path = self.current_playlist[self.current_index]
            album_path = os.path.join(self.config['usb_mount_path'], self.current_album or '')
            if os.path.dirname(path) != album_path:  # Shuffle: say which album it's from
                folder = os.path.relpath(os.path.dirname(path), self.config['usb_mount_path'])
                return f"{folder} · {os.path.basename(path)}"
            return os.path.basename(path)
        return None
