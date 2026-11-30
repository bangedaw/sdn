import pytest
from pydantic import ValidationError

from twinci.config import Settings
from twinci.errors import ConfigurationError


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch):
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)


def test_no_secrets_required_for_basic_settings():
    settings = Settings(_env_file=None)
    assert settings.netbox_token is None
    assert settings.api_port == 8001
    with pytest.raises(ConfigurationError, match="NETBOX_TOKEN"):
        settings.require_netbox()
    with pytest.raises(ConfigurationError, match="WEBHOOK_SECRET"):
        settings.require_webhook()
    with pytest.raises(ConfigurationError, match="FRR_IMAGE"):
        settings.require_lab()


def test_settings_from_test_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("NETBOX_URL", "http://test.invalid:8000")
    monkeypatch.setenv("NETBOX_TOKEN", "synthetic-test-token")
    monkeypatch.setenv("WEBHOOK_SECRET", "synthetic-test-hmac")
    monkeypatch.setenv("RUNS_DIR", str(tmp_path))
    monkeypatch.setenv("KEEP_LAB_ON_FAIL", "true")
    monkeypatch.setenv("SAMPLER_INTERVAL_S", "0.25")
    settings = Settings(_env_file=None)
    settings.require_netbox()
    settings.require_webhook()
    assert settings.keep_lab_on_fail
    assert settings.runs_dir == tmp_path
    assert settings.sampler_interval_s == 0.25
    assert "synthetic-test-token" not in repr(settings)
    with pytest.raises(ConfigurationError, match="NETBOX_OPERATOR_TOKEN"):
        settings.require_netbox(operator=True)


def test_dotenv_and_invalid_environment(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("API_PORT=8101\nNETBOX_TOKEN=\n", encoding="utf-8")
    assert Settings(_env_file=env).api_port == 8101
    assert Settings(_env_file=env).netbox_token is None
    monkeypatch.setenv("PING_COUNT", "0")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
