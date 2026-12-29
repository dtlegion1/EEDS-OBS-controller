from eeds_controller.mock_visca import MockVisca
from eeds_controller.visca import pan_tilt, preset


def test_mock_visca_records_move_and_stop():
    mock = MockVisca()
    mock.send("ptz1", pan_tilt("left", 8, 8), hold_seconds=2)
    assert mock.snapshot("ptz1")["lastCommand"] == "8101060108080103ff"
    assert mock.is_moving("ptz1") is True
    mock.send("ptz1", pan_tilt("stop", 1, 1))
    assert mock.is_moving("ptz1") is False


def test_mock_visca_records_preset_recall():
    mock = MockVisca()
    mock.send("ptz2", preset("recall", 3), hold_seconds=2)
    snap = mock.snapshot("ptz2")
    assert snap["lastPreset"] == 3
    assert snap["moving"] is True
