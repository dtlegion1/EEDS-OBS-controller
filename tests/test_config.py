import json
from pathlib import Path

from eeds_controller.config import (
    DEFAULT_CAMERAS,
    load_runtime_config,
    load_settings,
    read_obs_websocket_plugin_config,
    windows_obs_websocket_config_path,
)


def test_windows_obs_config_path():
    path = windows_obs_websocket_config_path(appdata=r"C:\Users\EEDS\AppData\Roaming", platform="win32")
    assert path is not None
    assert path.as_posix().endswith("obs-studio/plugin_config/obs-websocket/config.json")
    assert windows_obs_websocket_config_path(platform="linux") is None


def test_read_plugin_config(tmp_path: Path):
    config_file = tmp_path / "config.json"
    config_file.write_text(
        json.dumps(
            {
                "server_enabled": True,
                "auth_required": True,
                "server_port": 4455,
                "server_password": "local-only-secret",
            }
        ),
        encoding="utf-8",
    )
    result = read_obs_websocket_plugin_config(config_file)
    assert result["found"] is True
    assert result["port"] == 4455
    assert result["password"] == "local-only-secret"
    assert result["host"] == "127.0.0.1"


def test_load_settings_prefers_windows_plugin_then_env(tmp_path: Path, monkeypatch):
    plugin = tmp_path / "config.json"
    plugin.write_text(
        json.dumps({"server_port": 4466, "server_password": "from-obs", "auth_required": True}),
        encoding="utf-8",
    )
    runtime = tmp_path / "controller.json"
    monkeypatch.delenv("OBS_HOST", raising=False)
    monkeypatch.delenv("OBS_PORT", raising=False)
    monkeypatch.delenv("OBS_PASSWORD", raising=False)
    settings = load_settings(
        env_file=tmp_path / "missing.env",
        runtime_path=runtime,
        obs_config_path=plugin,
        platform="win32",
    )
    assert settings.obs_port == 4466
    assert settings.obs_password == "from-obs"
    assert settings.obs_password_source == "obs-config"
    public = settings.public_dict()
    assert "obsPassword" not in public
    assert public["obsPasswordSet"] is True
    assert public["cameras"][0]["ip"] == DEFAULT_CAMERAS[0]["ip"]

    monkeypatch.setenv("OBS_PASSWORD", "from-env")
    monkeypatch.setenv("OBS_PORT", "4477")
    overridden = load_settings(
        env_file=tmp_path / "missing.env",
        runtime_path=runtime,
        obs_config_path=plugin,
        platform="win32",
    )
    assert overridden.obs_password == "from-env"
    assert overridden.obs_port == 4477
    assert overridden.obs_password_source == "env"


def test_missing_plugin_config_is_safe(tmp_path: Path):
    result = read_obs_websocket_plugin_config(tmp_path / "missing.json")
    assert result["found"] is False
    assert result["password"] is None


def test_default_preset_labels_are_copied_per_camera(tmp_path: Path):
    config = load_runtime_config(tmp_path / "missing.json")
    store = config["presetLabelsByCamera"]
    assert store["ptz1"] is not store["ptz2"]
    store["ptz1"]["1"] = "Changed"
    assert store["ptz2"]["1"] != "Changed"
    cameras = {camera["id"]: camera for camera in config["cameras"]}
    assert cameras["ptz1"]["role"] == "Back"
    assert cameras["ptz2"]["role"] == "Side"
    assert cameras["ptz3"]["role"] == "Front"
    assert cameras["drum"]["presetLabels"] == {}
