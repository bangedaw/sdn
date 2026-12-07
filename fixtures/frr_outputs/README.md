# Rekaman output FRR (M1)

Output mentah FRR **10.7.1** (`quay.io/frrouting/frr@sha256:e995beaa50fdc9edb35eadcfefa29b7f062cc06f2b812613789b68fa541554d2`),
direkam 7 Desember 2026 dengan `scripts/record_frr_outputs.py`.

| Direktori | Keadaan |
|---|---|
| `golden/` | Konfigurasi golden, delapan sesi Established |
| `wrong_asn/` | Remote AS sesi `r1-r2` diubah ke 65099 (seperti CR07) |

Router berjalan sebagai container Docker Desktop dengan link macvlan dan konfigurasi dari
renderer P2, **bukan lewat Containerlab**. Format JSON FRR sama, tetapi alamat jaringan
manajemen (`172.17.0.0/16`) akan berbeda di Containerlab.

Perhatikan `golden/r2_ip_route.json`: default BGP tidak `selected` karena kalah dari
default kernel lewat eth0. Lihat bagian 12.14 dokumen desain.
