"""Microphone input and whistle pitch detection.

  mic = Microphone()
  detector = PitchDetector()
  for samples in mic.read_available():
      db, peak_freq = detector.analyze(samples)   # peak_freq is None when no whistle
  mic.close()
"""

import numpy as np
import pyaudio

from config import CHUNK, DETECT_MAX, MIC_NAME, F_MIN, MIN_LEVEL_DB, RATE, WHISTLE_THRESHOLD_DB


class Microphone:
    """Mono 16-bit mic stream, read in frames of CHUNK samples."""

    def __init__(self, rate=RATE, chunk=CHUNK, name=MIC_NAME):
        self.rate = rate
        self.chunk = chunk
        self._audio = pyaudio.PyAudio()
        self._stream = self._audio.open(format=pyaudio.paInt16, channels=1, rate=rate, input=True,
                                        input_device_index=self._find_device(name), frames_per_buffer=chunk)

    def _find_device(self, name):
        """Index of the input device whose name contains `name`, or None for the system default.

        Prefers that device on the default host API (MME on Windows): other APIs can garble the audio
        (DirectSound does for the RØDE), and MME cuts names to 31 characters, so it is found by prefix.
        """
        if name:
            inputs = [self._audio.get_device_info_by_index(i) for i in range(self._audio.get_device_count())]
            inputs = [info for info in inputs if info["maxInputChannels"] > 0]
            matches = [info for info in inputs if name.lower() in info["name"].lower()]
            default_api = self._audio.get_default_host_api_info()["index"]
            preferred = [(match, info) for match in matches for info in inputs
                         if info["hostApi"] == default_api and match["name"].startswith(info["name"])]
            if preferred or matches:
                match, info = preferred[0] if preferred else (matches[0], matches[0])
                api = self._audio.get_host_api_info_by_index(info["hostApi"])["name"]
                print(f"Using microphone: {match['name']} ({api})")
                return info["index"]
            print(f"No microphone matching {name!r}, using the system default")
        return None

    def read_available(self):
        """Yield every frame waiting in the buffer so callers never fall behind.

        Blocks for one frame if none is waiting yet. Frames are float32 arrays.
        """
        available = max(self._stream.get_read_available() // self.chunk, 1)
        for _ in range(available):
            raw = self._stream.read(self.chunk, exception_on_overflow=False)
            yield np.frombuffer(raw, dtype=np.int16).astype(np.float32)

    def close(self):
        self._stream.stop_stream()
        self._stream.close()
        self._audio.terminate()


class PitchDetector:
    """Finds the loudest frequency in [f_min, f_max] and decides if it is a whistle."""

    def __init__(self, threshold=WHISTLE_THRESHOLD_DB, min_level=MIN_LEVEL_DB, f_min=F_MIN, f_max=DETECT_MAX,
                 rate=RATE, chunk=CHUNK):
        self.threshold = threshold  # dB the peak must be above the band median
        self.min_level = min_level  # dB the peak itself must reach: rejects distant whistles
        freqs = np.fft.rfftfreq(chunk, 1 / rate)
        self.band = (freqs >= f_min) & (freqs <= f_max)
        self.band_freqs = freqs[self.band]
        self.window = np.hanning(chunk)

    def analyze(self, samples):
        """FFT one frame. Returns (db, peak_freq).

        db is the band spectrum in dB (one value per entry of band_freqs).
        peak_freq is the loudest frequency in Hz, or None if it isn't a whistle.
        """
        spectrum = np.abs(np.fft.rfft(samples * self.window))[self.band]
        db = 20 * np.log10(spectrum + 1e-9)

        peak_idx = int(np.argmax(db))
        is_whistle = db[peak_idx] - np.median(db) >= self.threshold and db[peak_idx] >= self.min_level
        peak_freq = float(self.band_freqs[peak_idx]) if is_whistle else None
        return db, peak_freq
