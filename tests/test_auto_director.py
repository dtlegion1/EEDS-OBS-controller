import pytest

from eeds_controller.auto_director import AutoDirector


@pytest.mark.asyncio
async def test_auto_director_starts_disabled_and_pauses_on_manual():
    director = AutoDirector()
    assert director.enabled is False
    director.configure(20, ["Wide", "Pulpit"])
    director.enable()
    assert director.enabled is True
    director.note_manual_scene()
    snap = director.snapshot()
    assert snap["enabled"] is True
    assert snap["paused"] is True
    director.resume()
    assert director.snapshot()["paused"] is False
    director.disable()
    assert director.snapshot()["enabled"] is False


def test_auto_director_requires_two_scenes():
    director = AutoDirector()
    director.configure(20, ["Wide"])
    try:
        director.enable()
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "Check at least two scenes" in str(exc)
        assert "Scene buttons still switch OBS" in str(exc)
