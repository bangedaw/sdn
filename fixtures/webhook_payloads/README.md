# Webhook payload fixtures

Synthetic bodies shaped after the NetBox 4.6 default Event Rule webhook body
(`docs/integrations/webhooks.md` and `extras/webhooks.py` at tag `v4.6.0`).
They are not recordings. Replace or extend them with real captures during E6.

| File | Purpose |
|---|---|
| `ipaddress_updated.json` | In-scope change by `operator` |
| `bgpsession_updated.json` | Second object touched by the same request, used for coalescing |
| `device_updated_by_twin_ci.json` | Write-back by the pipeline user, must be ignored |
| `site_created.json` | Object type outside the twin scope |

Top-level `username` and `request_id` are deprecated in NetBox 4.6 and removed in
4.7; ingress reads `request.user` and `request.id` first.
