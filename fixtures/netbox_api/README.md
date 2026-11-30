# NetBox API recordings

Real responses recorded by `scripts/record_netbox_api.py` with the `twin-ci` token
after `scripts/reset_netbox.py`, against NetBox 4.6.10 with netbox-bgp 0.19.0.
Queries, versions and counts are in `manifest.json`. The fetcher (E3) must issue
the same queries so these files stay a faithful stand-in for NetBox in unit tests.

Re-record after changing the golden topology or upgrading NetBox:

```bash
uv run python scripts/reset_netbox.py
uv run python scripts/record_netbox_api.py
```

IDs and URLs are specific to the recording instance. Tests should match objects by
name and relation, never by literal ID.
