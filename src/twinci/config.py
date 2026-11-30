from pathlib import Path

from pydantic import Field, HttpUrl, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from twinci.errors import ConfigurationError


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        env_ignore_empty=True,
    )

    netbox_url: HttpUrl = HttpUrl("http://localhost:8000")
    netbox_token: SecretStr | None = None
    netbox_operator_token: SecretStr | None = None
    webhook_secret: SecretStr | None = None
    ci_username: str = "twin-ci"
    api_port: int = Field(default=8001, ge=1, le=65535)
    twin_scope_tag: str = "twin"
    frr_image: str | None = None
    runs_dir: Path = Path("runs")
    validation_expectations_file: Path = Path("fixtures/golden_expectations.json")
    debounce_s: float = Field(default=3, ge=0, allow_inf_nan=False)
    convergence_timeout_s: float = Field(default=90, gt=0, allow_inf_nan=False)
    ping_count: int = Field(default=3, gt=0)
    sampler_interval_s: float = Field(default=0.5, gt=0, allow_inf_nan=False)
    keep_lab_on_fail: bool = False

    def require_netbox(self, *, operator: bool = False) -> None:
        token = self.netbox_operator_token if operator else self.netbox_token
        if token is None or not token.get_secret_value().strip():
            name = "NETBOX_OPERATOR_TOKEN" if operator else "NETBOX_TOKEN"
            raise ConfigurationError(f"{name} is required by the NetBox component")

    def require_webhook(self) -> None:
        if self.webhook_secret is None or not self.webhook_secret.get_secret_value().strip():
            raise ConfigurationError("WEBHOOK_SECRET is required by webhook ingress")

    def require_lab(self) -> None:
        if not self.frr_image or self.frr_image.endswith(":latest"):
            raise ConfigurationError("FRR_IMAGE must be a verified explicit tag or digest")
        if ":" not in self.frr_image.rsplit("/", 1)[-1] and "@sha256:" not in self.frr_image:
            raise ConfigurationError("FRR_IMAGE must include an explicit tag or digest")
