# Rekaman output FRR (M1)

Output mentah FRR **10.7.1** (`quay.io/frrouting/frr@sha256:e995beaa50fdc9edb35eadcfefa29b7f062cc06f2b812613789b68fa541554d2`),
direkam 8 Desember 2026 dengan `scripts/record_frr_outputs.py` dari golden lab
Containerlab 0.79.0 (Docker 29.10.1, Arch Linux).

| Direktori | Keadaan |
|---|---|
| `golden/` | Konfigurasi golden, delapan sesi Established |
| `wrong_asn/` | Remote AS r1 ke r2 diubah ke 65099 lewat vtysh (seperti CR07); sesi r1-r2 `Idle` |

Setiap node lab menjalankan `ip route del default` saat deploy, sehingga default
manajemen `eth0` tidak menutupi default dari BGP. Di r2, r3, dan r4, route
`0.0.0.0/0` pada `golden/*_ip_route.json` berasal dari BGP dan `selected`. Lihat
bagian 12.14 dokumen desain.
