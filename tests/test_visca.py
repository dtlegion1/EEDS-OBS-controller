from eeds_controller.visca import (
    focus,
    hex_payload,
    home,
    pan_tilt,
    preset,
    wrap_sony_visca,
    zoom,
)


def test_pan_tilt_left_packet():
    packet = pan_tilt("left", pan_speed=8, tilt_speed=8)
    assert packet == bytes.fromhex("8101060108080103ff")


def test_pan_tilt_stop_and_diagonal():
    assert pan_tilt("stop", 1, 1) == bytes.fromhex("8101060101010303ff")
    assert pan_tilt("upright", 0x10, 0x0C) == bytes.fromhex("81010601100c0201ff")


def test_zoom_focus_preset_home_packets():
    assert zoom("in", 4) == bytes.fromhex("8101040724ff")
    assert zoom("out", 4) == bytes.fromhex("8101040734ff")
    assert zoom("stop") == bytes.fromhex("8101040700ff")
    assert focus("auto") == bytes.fromhex("8101043802ff")
    assert focus("near", 4) == bytes.fromhex("8101040834ff")
    assert focus("far", 4) == bytes.fromhex("8101040824ff")
    assert preset("recall", 3) == bytes.fromhex("8101043f0203ff")
    assert preset("save", 1) == bytes.fromhex("8101043f0101ff")
    assert home() == bytes.fromhex("81010604ff")


def test_sony_visca_over_ip_header():
    payload = preset("recall", 3)
    framed = wrap_sony_visca(payload, sequence=1)
    assert framed[:2] == bytes.fromhex("0100")
    assert framed[2:4] == len(payload).to_bytes(2, "big")
    assert framed[4:8] == (1).to_bytes(4, "big")
    assert framed[8:] == payload
    assert hex_payload(payload) == "8101043f0203ff"


def test_preset_range_validation():
    try:
        preset("recall", 12)
        assert False, "expected ValueError"
    except ValueError:
        pass
