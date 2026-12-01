import argparse
import secrets
import sys
from dataclasses import dataclass
from pathlib import Path

import pynetbox
from pydantic import SecretStr

from twinci.api.webhook import WEBHOOK_OBJECT_TYPES
from twinci.config import Settings
from twinci.errors import ConfigurationError, TwinCIError
from twinci.netbox.client import authenticated_username, connect, netbox_status
from twinci.netbox.sync import SyncLog, find_one, upsert

TOKEN_DESCRIPTION = "twinci-bootstrap"
WEBHOOK_NAME = "twin-ci"
EVENT_RULE_NAME = "twin-ci"
EVENT_TYPES = ["object_created", "object_deleted", "object_updated"]
OPERATOR_USERNAME = "operator"
VALIDATION_CHOICES = [
    ["pending", "Pending"],
    ["verified", "Verified"],
    ["failed", "Failed"],
    ["error", "Error"],
]
WRITE_OBJECT_TYPES = sorted(
    [
        "dcim.cable",
        "dcim.device",
        "dcim.interface",
        "dcim.site",
        "extras.journalentry",
        "ipam.asn",
        "ipam.ipaddress",
        "netbox_bgp.bgpsession",
    ]
)
READ_OBJECT_TYPES = sorted(
    [
        "dcim.devicerole",
        "dcim.devicetype",
        "dcim.manufacturer",
        "dcim.platform",
        "extras.customfield",
        "extras.customfieldchoiceset",
        "extras.tag",
        "ipam.rir",
    ]
)


class BootstrapSettings(Settings):
    netbox_admin_token: SecretStr | None = None
    netbox_operator_password: SecretStr | None = None
    webhook_url: str | None = None

    def resolved_webhook_url(self) -> str:
        return self.webhook_url or f"http://host.docker.internal:{self.api_port}/webhook/netbox"


@dataclass(frozen=True)
class Reference:
    tag: str
    role: str = "router"
    platform: str = "frr"
    manufacturer: str = "frrouting"
    device_type: str = "frr-router"
    rir: str = "twinci-private"


def ensure_reference(api: pynetbox.api, ref: Reference, log: SyncLog) -> None:
    upsert(
        api.extras.tags,
        {"slug": ref.tag},
        {"name": ref.tag, "slug": ref.tag, "description": "Devices mirrored into the twin"},
        log,
        f"tag {ref.tag}",
    )
    upsert(
        api.dcim.device_roles,
        {"slug": ref.role},
        {"name": ref.role, "slug": ref.role, "color": "2196f3"},
        log,
        f"role {ref.role}",
    )
    upsert(
        api.dcim.platforms,
        {"slug": ref.platform},
        {"name": "FRRouting", "slug": ref.platform},
        log,
        f"platform {ref.platform}",
    )
    manufacturer = upsert(
        api.dcim.manufacturers,
        {"slug": ref.manufacturer},
        {"name": "FRRouting", "slug": ref.manufacturer},
        log,
        f"manufacturer {ref.manufacturer}",
    )
    upsert(
        api.dcim.device_types,
        {"slug": ref.device_type},
        {"manufacturer": manufacturer.id, "model": "FRR router", "slug": ref.device_type},
        log,
        f"device type {ref.device_type}",
    )
    upsert(
        api.ipam.rirs,
        {"slug": ref.rir},
        {"name": ref.rir, "slug": ref.rir, "is_private": True},
        log,
        f"rir {ref.rir}",
    )


def ensure_custom_fields(api: pynetbox.api, log: SyncLog) -> None:
    choice_set = upsert(
        api.extras.custom_field_choice_sets,
        {"name": "twin-validation"},
        {"name": "twin-validation", "extra_choices": VALIDATION_CHOICES},
        log,
        "choice set twin-validation",
    )
    fields = [
        {
            "name": "twin_default_originate",
            "label": "Twin default originate",
            "type": "boolean",
            "default": False,
            "ui_editable": "yes",
        },
        {
            "name": "twin_validation",
            "label": "Twin validation",
            "type": "select",
            "choice_set": choice_set.id,
            "ui_editable": "no",
        },
        {
            "name": "twin_last_run",
            "label": "Twin last run",
            "type": "text",
            "ui_editable": "no",
        },
    ]
    for data in fields:
        upsert(
            api.extras.custom_fields,
            {"name": data["name"]},
            {**data, "object_types": ["dcim.device"], "required": False},
            log,
            f"custom field {data['name']}",
        )


def ensure_users(
    api: pynetbox.api,
    usernames: list[str],
    operator_password: str | None,
    log: SyncLog,
) -> dict[str, int]:
    ids = {}
    for username in usernames:
        user = find_one(api.users.users, {"username": username})
        if user is None:
            password = (
                operator_password
                if username == OPERATOR_USERNAME and operator_password
                else secrets.token_urlsafe(32)
            )
            user = api.users.users.create(
                {"username": username, "password": password, "is_active": True}
            )
            log.add("created", f"user {username}")
        else:
            log.add(
                "updated" if user.update({"is_active": True}) else "unchanged", f"user {username}"
            )
        ids[username] = user.id
    user_ids = sorted(ids.values())
    upsert(
        api.users.permissions,
        {"name": "twinci-write"},
        {
            "name": "twinci-write",
            "enabled": True,
            "object_types": WRITE_OBJECT_TYPES,
            "actions": ["add", "change", "delete", "view"],
            "users": user_ids,
        },
        log,
        "permission twinci-write",
    )
    upsert(
        api.users.permissions,
        {"name": "twinci-read"},
        {
            "name": "twinci-read",
            "enabled": True,
            "object_types": READ_OBJECT_TYPES,
            "actions": ["view"],
            "users": user_ids,
        },
        log,
        "permission twinci-read",
    )
    return ids


def webhook_data(url: str, secret: str) -> dict:
    return {
        "name": WEBHOOK_NAME,
        "description": "twinci ingress (C7)",
        "payload_url": url,
        "http_method": "POST",
        "http_content_type": "application/json",
        "additional_headers": "",
        "body_template": "",
        "secret": secret,
        "ssl_verification": True,
    }


def event_rule_data(webhook_id: int) -> dict:
    return {
        "name": EVENT_RULE_NAME,
        "description": "Send twin-scope changes to twinci ingress (C7)",
        "enabled": True,
        "object_types": sorted(WEBHOOK_OBJECT_TYPES),
        "event_types": EVENT_TYPES,
        "conditions": None,
        "action_type": "webhook",
        "action_object_type": "extras.webhook",
        "action_object_id": webhook_id,
    }


def ensure_webhook(api: pynetbox.api, url: str, secret: str, log: SyncLog) -> None:
    webhook = upsert(
        api.extras.webhooks,
        {"name": WEBHOOK_NAME},
        webhook_data(url, secret),
        log,
        f"webhook {WEBHOOK_NAME}",
    )
    upsert(
        api.extras.event_rules,
        {"name": EVENT_RULE_NAME},
        event_rule_data(webhook.id),
        log,
        f"event rule {EVENT_RULE_NAME}",
    )


def token_belongs_to(url: str, token: str | None, username: str) -> bool:
    if not token:
        return False
    try:
        return authenticated_username(connect(url, token)) == username
    except TwinCIError:
        return False


def issue_token(api: pynetbox.api, user_id: int, username: str, log: SyncLog) -> str:
    for stale in api.users.tokens.filter(user_id=user_id, description=TOKEN_DESCRIPTION):
        stale.delete()
        log.add("deleted", f"token {username}")
    created = api.users.tokens.create(
        {"user": user_id, "write_enabled": True, "description": TOKEN_DESCRIPTION}
    )
    log.add("created", f"token {username}")
    return f"nbt_{created.key}.{created.token}"


def update_env_file(path: Path, values: dict[str, str]) -> None:
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    pending = dict(values)
    result = []
    for line in lines:
        key = env_key(line)
        if key in values:
            if key in pending:
                result.append(f"{key}={pending.pop(key)}")
            continue
        result.append(line)
    result.extend(f"{key}={value}" for key, value in pending.items())
    path.write_text("\n".join(result) + "\n", encoding="utf-8")


def env_key(line: str) -> str | None:
    if "=" not in line or line.lstrip().startswith("#"):
        return None
    return line.split("=", 1)[0].strip()


def secret_value(value: SecretStr | None) -> str | None:
    return value.get_secret_value().strip() or None if value is not None else None


def run(settings: BootstrapSettings, env_file: Path) -> SyncLog:
    admin_token = secret_value(settings.netbox_admin_token)
    if not admin_token:
        raise ConfigurationError("NETBOX_ADMIN_TOKEN is required by bootstrap")
    settings.require_webhook()
    url = str(settings.netbox_url)
    api = connect(url, admin_token)
    status = netbox_status(api)
    if "netbox_bgp" not in status.get("plugins", {}):
        raise ConfigurationError("netbox_bgp plugin is not installed in NetBox")
    log = SyncLog()
    ensure_reference(api, Reference(tag=settings.twin_scope_tag), log)
    ensure_custom_fields(api, log)
    ids = ensure_users(
        api,
        [settings.ci_username, OPERATOR_USERNAME],
        secret_value(settings.netbox_operator_password),
        log,
    )
    ensure_webhook(
        api, settings.resolved_webhook_url(), settings.webhook_secret.get_secret_value(), log
    )
    wanted = {
        "NETBOX_TOKEN": (settings.ci_username, secret_value(settings.netbox_token)),
        "NETBOX_OPERATOR_TOKEN": (OPERATOR_USERNAME, secret_value(settings.netbox_operator_token)),
    }
    fresh = {}
    for env_key, (username, current) in wanted.items():
        if token_belongs_to(url, current, username):
            log.add("unchanged", f"token {username}")
            continue
        token = issue_token(api, ids[username], username, log)
        if not token_belongs_to(url, token, username):
            raise ConfigurationError(f"new token for {username} failed authentication")
        fresh[env_key] = token
    if fresh:
        update_env_file(env_file, fresh)
    return log


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Prepare NetBox for twinci (idempotent).")
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    args = parser.parse_args(argv)
    try:
        log = run(BootstrapSettings(_env_file=args.env_file), args.env_file)
    except TwinCIError as exc:
        print(f"bootstrap failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    for action, label in log.changed():
        print(f"{action:9} {label}")
    print(f"bootstrap done: {log.summary()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
