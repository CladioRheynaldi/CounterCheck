import asyncio
import threading
import time
import numpy as np
from scipy.signal import butter, sosfilt, resample_poly
from math import gcd
import soundfile as sf
from .settings import RATE


def load_audio(path):
    audio, rate = sf.read(path, dtype="float32", always_2d=True)
    audio = audio.mean(axis=1)
    if rate != RATE:
        divisor = gcd(rate, RATE)
        audio = resample_poly(audio, RATE // divisor, rate // divisor)
    return np.asarray(audio, dtype=np.float32)


def preprocess(audio):
    audio = np.nan_to_num(np.asarray(audio, dtype=np.float32), nan=0, posinf=1, neginf=-1)
    filtered = sosfilt(butter(2, 60, btype="highpass", fs=RATE, output="sos"), audio)
    return np.clip(filtered, -1, 1).astype(np.float32)


def overlap(target, other, snr=10):
    pass
    other = np.resize(other, target.shape)
    energy = float(np.sqrt(np.mean(other ** 2)))
    if energy < 1e-7:
        return target.copy()
    gain = float(np.sqrt(np.mean(target ** 2))) / (energy * 10 ** (snr / 20))
    mixed = target + gain * other
    return (mixed / max(1, float(np.max(np.abs(mixed))) / .98)).astype(np.float32)


class AudioWorker:
    def __init__(self, engine, emit, epoch=0):
        self.engine, self.emit, self.epoch = engine, emit, epoch
        self.stop_event = threading.Event()
        self.loop = self.session = None
        self.thread = None
        self.last_level_at = 0.0
        self.audio_seconds = 0.0

    def start(self, device=None, path=None):
        self.thread = threading.Thread(target=self._run, args=(device, path), daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()

    def new_order(self, epoch):
        self.epoch = epoch
        if self.loop is not None:
            def reset():
                self.session.new_order()
                self.session.epoch = epoch
            self.loop.call_soon_threadsafe(reset)

    def _run(self, device, path):
        try:
            asyncio.run(self._listen(device, path))
        except Exception as error:
            self.emit(dict(type='error', text=str(error)))
        finally:
            self.loop = None
            self.emit(dict(type='stopped'))

    async def _listen(self, device, path):
        from .stream import Session
        self.loop = asyncio.get_running_loop()
        async def emit(event):
            self.emit(event)
        self.session = Session(self.engine, emit)
        self.session.epoch = self.epoch
        consumer = asyncio.create_task(self.session.run())
        try:
            if path:
                audio = load_audio(path)
                audio = np.concatenate([audio, np.zeros(RATE, dtype=np.float32)])
                for offset in range(0, len(audio), 1600):
                    if self.stop_event.is_set() or consumer.done():
                        break
                    self._push(audio[offset:offset+1600].copy())
                    await asyncio.sleep(.1)
            else:
                import sounddevice as sd
                try:
                    sd.check_input_settings(device=device, channels=1, dtype='float32', samplerate=RATE)
                    rate = RATE
                except sd.PortAudioError:
                    rate = int(sd.query_devices(device, 'input')['default_samplerate'])
                factor = gcd(rate, RATE)
                def callback(data, frames, timing, status):
                    if status:
                        self.emit(dict(type='audio_loss', text=f'Microphone dropped audio: {status}. Start a new order and repeat.'))
                    audio = data[:, 0].copy()
                    if rate != RATE:
                        audio = resample_poly(audio, RATE//factor, rate//factor).astype(np.float32)
                    self.loop.call_soon_threadsafe(self._push, audio)
                with sd.InputStream(device=device, samplerate=rate, channels=1, dtype='float32',
                                    blocksize=int(rate*.1), callback=callback):
                    self.emit(dict(type='capture_started', sample_rate=rate))
                    while not self.stop_event.is_set() and not consumer.done():
                        await asyncio.sleep(.05)
            if consumer.done():
                await consumer
                return
            await self.session.queue.put(None)
            await consumer
        finally:
            if not consumer.done():
                consumer.cancel()
                try:
                    await consumer
                except asyncio.CancelledError:
                    pass

    def _push(self, audio):
        self.audio_seconds += len(audio) / RATE
        now = time.perf_counter()
        if now-self.last_level_at >= .25:
            self.last_level_at = now
            values = np.nan_to_num(audio)
            rms = float(np.sqrt(np.mean(values.astype(np.float64)**2))) if len(values) else 0.0
            self.emit(dict(type='audio_level', rms=rms, peak=float(np.max(np.abs(values))) if len(values) else 0.0,
                           dbfs=float(20*np.log10(max(rms, 1e-10))), audio_seconds=self.audio_seconds))
        if not self.session.push(audio, time.perf_counter()*1000):
            self.emit(dict(type='audio_loss', text='Audio processing fell behind. Start a new order and repeat.'))
