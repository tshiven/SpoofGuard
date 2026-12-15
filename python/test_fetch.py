"""Check that an interrupted download ends up identical to an uninterrupted one."""
import numpy as np
import pytest

import fetch
from resample import DOWN

SECONDS = 30  # 3 pieces


@pytest.fixture
def server(tmp_path, monkeypatch):
    """A fake recording, with pieces shrunk from 1 GB to 0.12 s."""
    samples = 960 * DOWN
    raw = np.random.default_rng(0).integers(-5000, 5000, 2 * 3 * samples).astype("<i2")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(fetch, "PIECE_BYTES", 4 * samples)
    calls = []

    def download(url, start, path):
        calls.append(start)
        if calls == server_fails_at:
            raise ConnectionError
        raw.view(np.uint8)[start:start + 4 * samples].tofile(path)

    server_fails_at = []
    monkeypatch.setattr(fetch, "download", download)
    return server_fails_at, 4 * samples


def outputs(name):
    return [open(f"data/{name}_2048k_{kind}.bin", "rb").read() for kind in ("float32", "2bit")]


def test_interrupted_run_gives_the_same_files(server, tmp_path):
    fails_at, size = server
    (tmp_path / "data").mkdir()
    fetch.main("whole", SECONDS)
    fails_at += [0, size, 2 * size] + [0, size]  # stop during the 2nd run's piece 2
    with pytest.raises(ConnectionError):
        fetch.main("cut", SECONDS)
    with open("data/cut_2048k_float32.bin", "ab") as f:
        f.write(b"half-written junk")  # as if power failed during a write
    fetch.main("cut", SECONDS)
    assert outputs("cut") == outputs("whole")
    assert len(outputs("cut")[0]) == 3 * 960 * 256 * 8
    assert not list((tmp_path / "data").glob("*.part"))
