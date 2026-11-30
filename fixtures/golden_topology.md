# Golden topology C1 — fixture sintetis

Ring: `r1 — r2 — r3 — r4 — r1`. Delapan sesi eBGP, satu per arah link.
Sumber nilai: [C1 dokumen desain](../docs/pembagian-tugas-netbox-containerlab-ci.md#c1-konvensi-data-di-netbox).
Fixture dibuat tangan, bukan hasil fetch NetBox atau eksekusi FRR.
Timestamp `fetched_at` adalah waktu referensi tetap, bukan bukti pengambilan API.
Konfigurasi manual tersedia di [golden_lab/](golden_lab/README.md).
Pembuktian konvergensi nyata tetap tugas P1 (ponso), belum dinyatakan lulus.

| Device | Site | ASN | Loopback | default_originate |
|---|---|---|---|---|
| r1 | bdg | 65001 | 10.255.0.1/32 | true |
| r2 | jkt | 65002 | 10.255.0.2/32 | false |
| r3 | sby | 65003 | 10.255.0.3/32 | false |
| r4 | bdg | 65004 | 10.255.0.4/32 | false |

| Link | Sisi A | IP A | Sisi B | IP B | Sesi |
|---|---|---|---|---|---|
| L1 | r1:eth1 | 10.0.12.0/31 | r2:eth1 | 10.0.12.1/31 | r1-r2, r2-r1 |
| L2 | r2:eth2 | 10.0.23.0/31 | r3:eth1 | 10.0.23.1/31 | r2-r3, r3-r2 |
| L3 | r3:eth2 | 10.0.34.0/31 | r4:eth1 | 10.0.34.1/31 | r3-r4, r4-r3 |
| L4 | r4:eth2 | 10.0.14.1/31 | r1:eth2 | 10.0.14.0/31 | r4-r1, r1-r4 |

Setiap node juga mempunyai interface `lo` dengan IP loopback pada tabel.
Seluruh device menggunakan tag `twin`, status `active`, role `router`, platform `frr`.
IP, ASN, site dan delapan sesi diserialisasi di [golden_ir.json](golden_ir.json).
Urutan kanonik JSON mengikuti C2; L4 dinormalisasi menjadi r1 ke r4.

[golden_expectations.json](golden_expectations.json) menyatakan kebutuhan layanan
default route secara independen dari konfigurasi kandidat. Prefix loopback,
peer, dan pasangan ping lintas site mengikuti IR kandidat sehingga perubahan valid
loopback, ASN, site, serta penambahan node tetap didukung. Kebutuhan default tetap
true saat CR16 mematikan semua originator; check tidak boleh dilewati.
