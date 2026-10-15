"""L2-PERF-TRACE: where a model call's time goes on LEVI's side (levi/inference/timing.py)."""

import threading

import cv2
import numpy as np

from levi.inference import provider, timing


def _png(path, side=64):
    cv2.imwrite(str(path), np.full((side, side, 3), 127, np.uint8))
    return path


def test_a_call_collects_image_encoding_and_requests(tmp_path):
    image = _png(tmp_path / "a.png")
    with timing.meter() as box:
        provider.encode_image(image)
        provider.encode_image(image)
        timing.add(request_seconds=0.25, requests_sent=1, bytes_in=100)
    assert box["images_encoded"] == 2 and box["image_bytes"] == 2 * image.stat().st_size
    assert (
        box["encode_seconds"] > 0
        and box["request_seconds"] == 0.25
        and box["bytes_in"] == 100
    )


def test_outside_a_call_nothing_is_collected(tmp_path):
    provider.encode_image(
        _png(tmp_path / "a.png")
    )  # must not raise or leak into a later call
    with timing.meter() as box:
        pass
    assert box == dict.fromkeys(timing.FIELDS, 0)


def test_start_and_finish_without_a_block():
    clock = timing.start()
    timing.add(encode_seconds=0.123456, images_encoded=1)
    out = timing.finish(*clock)
    assert out["encode_seconds"] == 0.1235 and out["images_encoded"] == 1
    timing.add(images_encoded=5)  # after finish: not counted anywhere
    assert out["images_encoded"] == 1


def test_calls_in_other_threads_do_not_mix():
    seen = {}

    def work(name, n):
        with timing.meter() as box:
            for _ in range(n):
                timing.add(images_encoded=1)
        seen[name] = box["images_encoded"]

    threads = [threading.Thread(target=work, args=(f"t{i}", i + 1)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert seen == {"t0": 1, "t1": 2, "t2": 3, "t3": 4}


def test_a_resized_image_counts_the_bytes_the_model_receives(tmp_path):
    from types import SimpleNamespace

    big = _png(tmp_path / "big.png", side=400)
    with timing.meter() as box:
        provider.encode_image(big, SimpleNamespace(image_max_side=100))
    assert 0 < box["image_bytes"] < big.stat().st_size
