from __future__ import annotations

import math
import struct

SAMPLE_RATE = 16000
BLOCK_SAMPLES = 640
LOW_FREQS = (697.0, 770.0, 852.0, 941.0)
HIGH_FREQS = (1209.0, 1336.0, 1477.0)
KEYPAD = (
    ("1", "2", "3"),
    ("4", "5", "6"),
    ("7", "8", "9"),
    ("*", "0", "#"),
)


def _goertzel_power(samples: tuple[int, ...], freq: float) -> float:
    n = len(samples)
    k = round(n * freq / SAMPLE_RATE)
    omega = (2.0 * math.pi * k) / n
    coeff = 2.0 * math.cos(omega)
    s0 = 0.0
    s1 = 0.0
    s2 = 0.0
    for x in samples:
        s0 = x + coeff * s1 - s2
        s2 = s1
        s1 = s0
    return s1 * s1 + s2 * s2 - coeff * s1 * s2


class InbandDtmfDecoder:
    def __init__(self) -> None:
        self._buf = bytearray()
        self._last_key: str | None = None
        self._emitted = False

    def feed(self, pcm16k_bytes: bytes) -> list[str]:
        self._buf.extend(pcm16k_bytes)
        detected: list[str] = []
        block_bytes = BLOCK_SAMPLES * 2
        while len(self._buf) >= block_bytes:
            raw = bytes(self._buf[:block_bytes])
            del self._buf[:block_bytes]
            key = self._detect_block(raw)
            if key is None:
                self._last_key = None
                self._emitted = False
            elif key == self._last_key:
                if not self._emitted:
                    detected.append(key)
                    self._emitted = True
            else:
                self._last_key = key
                self._emitted = False
        return detected

    @staticmethod
    def _detect_block(raw: bytes) -> str | None:
        samples = struct.unpack(f"<{BLOCK_SAMPLES}h", raw)
        total_energy = float(sum(x * x for x in samples))
        if total_energy < BLOCK_SAMPLES * 300.0 * 300.0:
            return None

        low_powers = [_goertzel_power(samples, f) for f in LOW_FREQS]
        high_powers = [_goertzel_power(samples, f) for f in HIGH_FREQS]

        best_low_idx = max(range(len(low_powers)), key=low_powers.__getitem__)
        best_high_idx = max(range(len(high_powers)), key=high_powers.__getitem__)
        best_low = low_powers[best_low_idx]
        best_high = high_powers[best_high_idx]

        other_low = max(p for i, p in enumerate(low_powers) if i != best_low_idx)
        other_high = max(p for i, p in enumerate(high_powers) if i != best_high_idx)
        if best_low <= other_low * 4.0 or best_high <= other_high * 4.0:
            return None
        if best_low <= 0.0 or best_high <= 0.0:
            return None
        twist = best_low / best_high
        if twist < 0.2 or twist > 5.0:
            return None

        tone_energy = (2.0 * (best_low + best_high)) / BLOCK_SAMPLES
        if tone_energy < total_energy * 0.42:
            return None
        return KEYPAD[best_low_idx][best_high_idx]
