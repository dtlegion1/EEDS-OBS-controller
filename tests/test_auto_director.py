import pytest

from eeds_controller.auto_director import AutoDirector


@pytest.mark.asyncio
async def test_auto_director_starts_off_and_pauses_on_manual_take():
    director = AutoDirector()
    assert director.snapshot()["status"] == "off"
    director.configure(10, 16, [{"cameraId": "ptz1"}, {"cameraId": "drum"}])
    director.enable()
    assert director.snapshot()["status"] == "on"
    director.note_manual_take()
    assert director.snapshot()["status"] == "paused"
    director.resume()
    assert director.snapshot()["status"] == "on"
    director.disable()
    assert director.snapshot()["status"] == "off"


def test_auto_director_requires_two_shots():
    director = AutoDirector()
    director.configure(12, 20, [{"cameraId": "ptz1"}])
    try:
        director.enable()
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "at least two camera shots" in str(exc)


def test_auto_director_skips_moving_ptz_and_honors_speaker_hook():
    director = AutoDirector()
    director.configure(
        8,
        8,
        [{"cameraId": "ptz1", "preset": 1}, {"cameraId": "drum"}, {"cameraId": "floor"}],
    )
    director.set_busy_checker(lambda camera_id: camera_id == "drum")
    shot = director.next_shot()
    assert shot["cameraId"] != "drum"

    director.set_speaker_hook(lambda: "floor")
    preferred = director.next_shot()
    assert preferred["cameraId"] == "floor"


def test_shot_duration_stays_within_min_max():
    director = AutoDirector()
    director.configure(9, 11, [{"cameraId": "ptz1"}, {"cameraId": "drum"}])
    director.rng.seed(1)
    for _ in range(20):
        seconds = director._shot_seconds()
        assert 9 <= seconds <= 11
