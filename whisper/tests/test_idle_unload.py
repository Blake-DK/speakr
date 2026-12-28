"""The Arc engine gives its GPU memory back when idle and loads again on demand.

Needs no GPU and no model: a fake openvino_genai stands in. From the repo root:

    docker run --rm --memory 512m -v "$PWD/whisper":/w:ro -w /w \
      ghcr.io/blake-dk/speakr-whisper-arc:latest python3 tests/test_idle_unload.py
"""
import os
import sys
import threading
import time
import types

os.environ["WHISPER_IDLE_UNLOAD_SECONDS"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

built: list[str] = []
hold = threading.Event()
hold.set()


class FakePipeline:
    def __init__(self, model_dir, device, **kwargs):
        built.append(model_dir)

    def generate(self, samples, **kwargs):
        hold.wait(10)
        return "hello"


sys.modules["openvino_genai"] = types.SimpleNamespace(WhisperPipeline=FakePipeline)
sys.modules["huggingface_hub"] = types.SimpleNamespace(snapshot_download=lambda model_id, cache_dir: model_id)

import numpy as np  # noqa: E402

import engine_arc as engine  # noqa: E402

audio = np.zeros(engine.SAMPLE_RATE * 5, dtype=np.float32)


def wait_until(condition, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.05)
    return False


# Loaded at start, dropped once idle; the chosen model is remembered.
other = engine.MODELS[1]["id"]
engine.load(other)
assert built == [other]
assert wait_until(lambda: engine._pipe is None), "not unloaded when idle"
assert engine.current_model() == other

# The next requests load that same model once, also when two arrive together.
results = []
threads = [threading.Thread(target=lambda: results.append(engine.transcribe(audio, "en", "transcribe"))) for _ in range(2)]
[t.start() for t in threads]
[t.join() for t in threads]
assert results == ["hello", "hello"]
assert built == [other, other]

# A transcription longer than the idle time is not interrupted.
hold.clear()
t = threading.Thread(target=lambda: results.append(engine.transcribe(audio, "en", "transcribe")))
t.start()
time.sleep(2.5)
assert engine._pipe is not None, "unloaded while transcribing"
hold.set()
t.join()
assert results[-1] == "hello" and built == [other, other]
assert wait_until(lambda: engine._pipe is None), "not unloaded after the long one"
print("ok")
