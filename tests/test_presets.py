import json
import os
from pathlib import Path

from fastapi.testclient import TestClient

from eeds_controller.config import (
    DEFAULT_PRESET_LABELS,
    PRESET_MAX,
    load_runtime_config,
    save_runtime_config,
)
from eeds_controller.main import app
from eeds_controller.visca import preset


LEGACY_SHARED_LABELS = {
    "1": "Pulpit",
    "2": "Wide",
    "3": "Worship",
    "4": "Balcony",
    "5": "Altar",
    "6": "Entrance",
    "7": "Baptistry",
    "8": "Piano",
    "9": "Pastor Close",
}


def _legacy_cameras_without_labels() -> list[dict]:
    return [
        {"id": "ptz1", "name": "PTZ 1", "ip": "192.168.1.152", "obsSource": "PTZ 1"},
        {"id": "ptz2", "name": "PTZ 2", "ip": "192.168.1.123", "obsSource": "PTZ 2"},
        {"id": "ptz3", "name": "PTZ 3", "ip": "192.168.1.253", "obsSource": "PTZ 3"},
    ]


def test_app_supports_nine_visca_presets():
    assert PRESET_MAX == 9
    assert set(DEFAULT_PRESET_LABELS) == {str(n) for n in range(1, 10)}
    assert preset("recall", 9) == bytes.fromhex("8101043f0209ff")


def test_migration_copies_shared_names_onto_each_camera(tmp_path: Path):
    path = tmp_path / "controller.json"
    path.write_text(
        json.dumps(
            {
                "cameras": _legacy_cameras_without_labels(),
                "presetLabels": LEGACY_SHARED_LABELS,
            }
        ),
        encoding="utf-8",
    )

    config = load_runtime_config(path)
    backup = path.with_name(path.name + ".bak")
    assert backup.is_file()
    backed_up = json.loads(backup.read_text(encoding="utf-8"))
    assert backed_up["presetLabels"]["4"] == "Balcony"
    assert "presetLabelsByCamera" not in backed_up

    store = config["presetLabelsByCamera"]
    assert set(store) >= {"ptz1", "ptz2", "ptz3"}
    for camera_id in ("ptz1", "ptz2", "ptz3"):
        assert store[camera_id]["4"] == "Balcony"
        camera = next(item for item in config["cameras"] if item["id"] == camera_id)
        assert camera["presetLabels"]["4"] == "Balcony"
        assert camera["presetLabels"]["1"] == "Pulpit"

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["presetLabelsVersion"] == 2
    assert "presetLabels" not in saved
    assert saved["presetLabelsByCamera"]["ptz2"]["4"] == "Balcony"

    # A second load must keep the migrated names and must not replace the original backup.
    backup.write_text(json.dumps({"preserved": True}), encoding="utf-8")
    again = load_runtime_config(path)
    assert again["presetLabelsByCamera"]["ptz1"]["4"] == "Balcony"
    assert json.loads(backup.read_text(encoding="utf-8")) == {"preserved": True}


def test_migration_keeps_existing_per_camera_names(tmp_path: Path):
    path = tmp_path / "controller.json"
    path.write_text(
        json.dumps(
            {
                "cameras": [
                    {
                        "id": "ptz1",
                        "name": "PTZ 1",
                        "kind": "ptz",
                        "ip": "192.168.1.152",
                        "presetLabels": {**LEGACY_SHARED_LABELS, "1": "Back Pulpit"},
                    },
                    {
                        "id": "ptz2",
                        "name": "PTZ 2",
                        "kind": "ptz",
                        "ip": "192.168.1.123",
                        "presetLabels": {**LEGACY_SHARED_LABELS, "1": "Side Pulpit"},
                    },
                    {
                        "id": "ptz3",
                        "name": "PTZ 3",
                        "kind": "ptz",
                        "ip": "192.168.1.253",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )

    config = load_runtime_config(path)
    assert config["presetLabelsByCamera"]["ptz1"]["1"] == "Back Pulpit"
    assert config["presetLabelsByCamera"]["ptz2"]["1"] == "Side Pulpit"
    # Camera with no saved names inherits the shared defaults, not another camera's custom name.
    assert config["presetLabelsByCamera"]["ptz3"]["1"] == "Pulpit"
    assert path.with_name(path.name + ".bak").is_file()


def test_rename_is_isolated_per_camera():
    runtime = Path(os.environ["EEDS_RUNTIME_CONFIG"])

    with TestClient(app) as client:
        renamed = client.post(
            "/api/ptz/preset/label",
            json={"cameraId": "ptz1", "number": 4, "label": "Back Balcony"},
        )
        assert renamed.status_code == 200
        assert renamed.json()["presetLabels"]["4"] == "Back Balcony"

        state = client.get("/api/state").json()
        labels = {camera["id"]: camera["presetLabels"] for camera in state["cameras"] if camera["kind"] == "ptz"}
        assert labels["ptz1"]["4"] == "Back Balcony"
        assert labels["ptz2"]["4"] != "Back Balcony"
        assert labels["ptz3"]["4"] != "Back Balcony"
        assert state["presetLabelsByCamera"]["ptz1"]["4"] == "Back Balcony"
        assert state["presetCount"] == 9

        stored = json.loads(runtime.read_text(encoding="utf-8"))
        assert stored["presetLabelsByCamera"]["ptz1"]["4"] == "Back Balcony"
        assert stored["presetLabelsByCamera"]["ptz2"]["4"] == labels["ptz2"]["4"]

        # Label edits must not send VISCA or move a camera.
        mock = client.get("/api/ptz/mock/ptz1").json()
        assert mock["lastCommand"] == ""
        assert mock["lastPreset"] is None


def test_recall_targets_the_requested_camera_only():
    with TestClient(app) as client:
        recalled = client.post("/api/ptz/preset", json={"cameraId": "ptz3", "action": "recall", "number": 5})
        assert recalled.status_code == 200
        assert client.get("/api/ptz/mock/ptz3").json()["lastPreset"] == 5
        assert client.get("/api/ptz/mock/ptz1").json()["lastPreset"] is None
        assert client.get("/api/ptz/mock/ptz2").json()["lastPreset"] is None


def test_ui_exposes_per_camera_preset_panel():
    with TestClient(app) as client:
        page = client.get("/").text
        assert "preset-heading" in page
        assert "preset-camera-switch" in page
        assert "Rename selected preset" in page
        script = client.get("/static/js/app.js").text
        assert "Presets —" in script
        assert "presetLabelsByCamera" in script
