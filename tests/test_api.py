from fastapi.testclient import TestClient

from eeds_controller.main import app


def test_health_and_ui():
    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["ok"] is True
        page = client.get("/")
        assert page.status_code == 200
        assert "Broadcast Director" in page.text


def test_demo_obs_scene_stream_audio_color_and_settings():
    with TestClient(app) as client:
        state = client.get("/api/state").json()
        assert state["obs"]["connected"] is True
        assert "ptz1" in state["obs"]["scenes"]
        assert "powerpoint" in state["obs"]["scenes"]
        assert "Drum cam" in state["obs"]["scenes"]
        assert state["ptz"]["cameras"][0]["ip"] == "192.168.1.152"

        switched = client.post("/api/obs/scene/program", json={"sceneName": "ptz1"})
        assert switched.status_code == 200
        assert switched.json()["programScene"] == "ptz1"

        stream = client.post("/api/obs/stream", json={"active": True})
        assert stream.status_code == 200
        assert stream.json()["stream"]["active"] is True
        client.post("/api/obs/stream", json={"active": False})

        mute = client.post("/api/obs/audio/mute", json={"inputName": "Pulpit Mic", "muted": True})
        assert mute.status_code == 200

        color = client.post(
            "/api/obs/color",
            json={"sourceName": "PTZ 1", "gamma": 0.2, "contrast": -0.1},
        )
        assert color.status_code == 200
        assert color.json()["settings"]["gamma"] == 0.2

        reset = client.post("/api/obs/color/reset", json={"sourceName": "PTZ 1", "presetName": "neutral"})
        assert reset.json()["settings"]["gamma"] == 0.0

        settings = client.get("/api/settings").json()
        assert "obsPassword" not in settings
        assert settings["obsPasswordSet"] in {True, False}


def test_ptz_routes_and_auto_director_pause():
    with TestClient(app) as client:
        move = client.post(
            "/api/ptz/move",
            json={"cameraId": "ptz1", "direction": "left", "panSpeed": 8, "tiltSpeed": 8},
        )
        assert move.status_code == 200
        assert move.json()["ok"] is True

        preset = client.post("/api/ptz/preset", json={"cameraId": "ptz2", "action": "recall", "number": 3})
        assert preset.status_code == 200

        cfg = client.post("/api/auto/config", json={"intervalSeconds": 20, "sceneNames": ["ptz1", "choir"]})
        assert cfg.status_code == 200
        assert cfg.json()["sceneNames"] == ["ptz1", "choir"]
        enabled = client.post("/api/auto/enable")
        assert enabled.json()["enabled"] is True

        switched = client.post("/api/obs/scene/program", json={"sceneName": "both cam"})
        assert switched.status_code == 200
        assert switched.json()["programScene"] == "both cam"
        state = client.get("/api/state").json()
        assert state["obs"]["programScene"] == "both cam"
        assert state["autoDirector"]["enabled"] is True
        assert state["autoDirector"]["paused"] is True

        resumed = client.post("/api/auto/resume")
        assert resumed.status_code == 200
        assert resumed.json()["paused"] is False

        bad = client.post("/api/ptz/preset", json={"cameraId": "ptz1", "action": "recall", "number": 12})
        assert bad.status_code == 422


def test_auto_director_setup_error_does_not_block_manual_scene_switch():
    with TestClient(app) as client:
        client.post("/api/auto/disable")
        client.post("/api/auto/config", json={"intervalSeconds": 20, "sceneNames": []})
        enable = client.post("/api/auto/enable")
        assert enable.status_code == 400
        assert "Check at least two scenes" in enable.json()["detail"]
        assert "Scene buttons still switch OBS" in enable.json()["detail"]

        switched = client.post("/api/obs/scene/program", json={"sceneName": "powerpoint"})
        assert switched.status_code == 200
        assert switched.json()["programScene"] == "powerpoint"

        saved = client.post("/api/auto/config", json={"intervalSeconds": 20, "sceneNames": ["Drum cam", "both cam"]})
        assert saved.status_code == 200
        reloaded = client.get("/api/state").json()
        assert reloaded["autoDirector"]["sceneNames"] == ["Drum cam", "both cam"]
        enabled = client.post("/api/auto/enable")
        assert enabled.status_code == 200
        assert enabled.json()["enabled"] is True
        client.post("/api/auto/disable")

        page = client.get("/").text
        assert "Click a scene to check it for the automatic cycle" in page
        assert "These checkboxes do not switch OBS" in page
        assert "auto-scene-check" in client.get("/static/js/app.js").text
