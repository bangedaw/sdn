# Webhook payload fixtures

Real bodies sent by the `twin-ci` Event Rule on NetBox 4.6.10 + netbox-bgp 0.19.0,
captured with `scripts/record_webhook_payloads.py` after the HMAC-SHA512 signature
was verified. `site_created.json` is the only synthetic file, because the Event Rule
never sends `dcim.site`; it keeps covering the ingress `out_of_scope` path.

| File | Change | Purpose |
|---|---|---|
| `ipaddress_updated.json` | `operator` PATCH on an IP | In-scope change |
| `bgpsession_updated.json` | `operator` PATCH on a BGP session | Plugin object type, coalescing |
| `interface_created.json` | `operator` creates `eth9` on `r1` | Created event |
| `interface_deleted.json` | `operator` deletes that `eth9` | Deleted event still carries `data.id` |
| `device_updated_by_twin_ci.json` | `twin-ci` writes a custom field | Pipeline write-back, must be ignored |
| `site_created.json` | Synthetic | Object type outside the twin scope |

Top-level `username` and `request_id` are deprecated in NetBox 4.6 and removed in
4.7; ingress reads `request.user` and `request.id` first.
