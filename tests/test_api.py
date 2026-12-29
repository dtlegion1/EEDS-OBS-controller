from fastapi.testclient import TestClient

from eeds_controller.main import app


def test_health_and_camera_hub_ui():
    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["ok"] is True
        page = client.get("/").text
        assert "Camera Hub" in page
        assert "Start Stream" not in page
        assert "Audio Mixer" not in page
        assert "Color Correction" not in page
        assert "joystick" in page


def test_camera_cards_take_and_fixed_camera():
    with TestClient(app) as client:
        state = client.get("/api/state").json()
        ids = {camera["id"] for camera in state["cameras"]}
        assert {"ptz1", "ptz2", "ptz3", "back", "drum", "floor"} <= ids
        ptz1 = next(camera for camera in state["cameras"] if camera["id"] == "ptz1")
        assert ptz1["ip"] == "192.168.1.152"
        assert ptz1["rtspUrl"] == "rtsp://192.168.1.152:554/live/av0"
        drum = next(camera for camera in state["cameras"] if camera["id"] == "drum")
        assert drum["kind"] == "fixed"

        taken = client.post("/api/cameras/take", json={"cameraId": "drum"})
        assert taken.status_code == 200
        assert taken.json()["obs"]["programScene"] == "Drum cam"
        drum_state = next(camera for camera in taken.json()["cameras"] if camera["id"] == "drum")
        assert drum_state["onProgram"] is True


def test_mock_visca_ptz_and_director_cycle():
    with TestClient(app) as client:
        moved = client.post(
            "/api/ptz/move",
            json={"cameraId": "ptz1", "direction": "left", "panSpeed": 8, "tiltSpeed": 8},
        )
        assert moved.status_code == 200
        assert moved.json()["demo"] is True
        mock = client.get("/api/ptz/mock/ptz1").json()
        assert mock["lastCommand"] == "8101060108080103ff"
        assert mock["moving"] is True

        stopped = client.post(
            "/api/ptz/move",
            json={"cameraId": "ptz1", "direction": "stop", "panSpeed": 1, "tiltSpeed": 1},
        )
        assert stopped.status_code == 200

        preset = client.post("/api/ptz/preset", json={"cameraId": "ptz2", "action": "recall", "number": 3})
        assert preset.status_code == 200
        assert client.get("/api/ptz/mock/ptz2").json()["lastPreset"] == 3

        client.post("/api/auto/disable")
        empty = client.post("/api/auto/config", json={"minSeconds": 12, "maxSeconds": 20, "shots": []})
        assert empty.status_code == 200
        refused = client.post("/api/auto/enable")
        assert refused.status_code == 400
        assert "at least two camera shots" in refused.json()["detail"]

        saved = client.post(
            "/api/auto/config",
            json={
                "minSeconds": 10,
                "maxSeconds": 18,
                "shots": [
                    {"cameraId": "ptz1", "preset": 1},
                    {"cameraId": "drum", "preset": None},
                ],
            },
        )
        assert saved.status_code == 200
        assert saved.json()["shots"][0]["cameraId"] == "ptz1"
        enabled = client.post("/api/auto/enable")
        assert enabled.status_code == 200
        assert enabled.json()["status"] == "on"

        taken = client.post("/api/cameras/take", json={"cameraId": "floor"})
        assert taken.status_code == 200
        state = client.get("/api/state").json()
        assert state["obs"]["programScene"] == "floor cam"
        assert state["autoDirector"]["status"] == "paused"

        resumed = client.post("/api/auto/resume")
        assert resumed.json()["status"] == "on"
        client.post("/api/auto/disable")

        fixed = client.post(
            "/api/ptz/home",
            json={"cameraId": "drum"},
        )
        assert fixed.status_code == 400
