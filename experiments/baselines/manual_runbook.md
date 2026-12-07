# Baseline 2: staging lab manual (M6)

Satu orang memvalidasi satu perubahan NetBox **tanpa pipeline**: membaca data,
menulis konfigurasi, menyalakan lab, memeriksa, melapor, lalu membersihkan.
Waktunya dibandingkan dengan pipeline.

## Aturan supaya adil

- Mesin, image FRR, dan skenario sama dengan eksperimen pipeline.
- Jangan memakai renderer, `FrrProbe`, atau hasil run pipeline. Copy-paste dari
  `fixtures/golden_lab/` boleh, karena engineer sungguhan juga punya template.
- Pelaksana tidak boleh tahu lebih dulu apakah skenarionya salah atau valid.
  Minta anggota lain memilih dan menerapkan skenarionya.
- Catat siapa pelaksananya. Orang yang sudah berkali-kali mencoba akan lebih cepat.

## Persiapan (tidak dihitung)

1. Matikan service pipeline (port 8001), supaya perubahan tidak memicu run.
2. Kembalikan NetBox ke golden state: `uv run python scripts/reset_netbox.py`.
3. Anggota lain menerapkan perubahan `experiments/scenarios/CRnn.yaml` lewat UI
   NetBox sebagai `operator`, lalu hanya memberi tahu nomor skenarionya.
4. Siapkan salinan kerja dan image:

   ```bash
   rm -rf ~/manual-lab && cp -r fixtures/golden_lab ~/manual-lab
   sed -i 's/^name: .*/name: twin-manual/' ~/manual-lab/topology.clab.yml
   export FRR_IMAGE=quay.io/frrouting/frr:10.7.1
   ```

5. Jalankan stopwatch di terminal kedua:

   ```bash
   uv run python experiments/baselines/manual_timer.py CR07 1
   ```

   Setiap langkah di bawah diakhiri dengan Enter di stopwatch. Ctrl+C membatalkan
   percobaan tanpa menulis apa pun.

## Langkah yang diukur

**1. `api_fetch`: baca NetBox.** Dari UI, catat untuk semua device bertag `twin`:
site, IP semua interface, kabel, `twin_default_originate`, dan semua BGP session
(local/remote IP dan AS). Bandingkan dengan `fixtures/golden_topology.md`.

**2. `render`: tulis konfigurasi.** Sesuaikan `~/manual-lab`:

| Yang berubah | Yang diedit |
|---|---|
| IP link atau loopback | `interface`, `router-id`, `network`, dan `neighbor`/`update-source` **di kedua sisi** |
| ASN | `router bgp` dan `remote-as` di semua tetangga |
| Default originate | baris `default-originate` per neighbor |
| Link baru atau hilang | `links` di `topology.clab.yml`, interface, dan neighbor di kedua sisi |
| Router baru | blok node di `topology.clab.yml` dan direktori `configs/rN` |

Salin data NetBox apa adanya, termasuk yang tampak salah. Tugasnya menguji, bukan memperbaiki.

**3. `lab_deploy`.**

```bash
containerlab deploy -t ~/manual-lab/topology.clab.yml
containerlab inspect -t ~/manual-lab/topology.clab.yml
```

Nama container di bawah (`<rN>`) diambil dari output inspect.

**4. `bgp_convergence`.** Ulangi di setiap router sampai semua `Established`, paling lama 90 detik:

```bash
docker exec <rN> vtysh -c "show bgp summary"
```

**5. `test_exec`.**

| Check | Cara | Lulus jika |
|---|---|---|
| `bgp_established` | `show bgp summary` | semua sesi di NetBox Established |
| `expected_prefixes` | `docker exec <rN> vtysh -c "show ip route bgp"` | ada `B>` ke loopback semua router lain |
| `default_route` | `docker exec <rN> vtysh -c "show ip route 0.0.0.0/0"` | setiap router selain originator punya entri `bgp`, dan ada originator. Entri `kernel` lewat eth0 adalah jaringan manajemen: tidak dihitung, tetapi juga tidak apa-apa bila ia yang terpilih |
| `reachability` | `docker exec <rN> ping -c 3 -I <loopback sendiri> <loopback lain>` | 0% loss ke semua router di site lain |

**6. `report`.** Tambahkan journal entry di objek yang berubah: PASS atau FAIL, dan check yang gagal.

**7. `teardown`.**

```bash
containerlab destroy -t ~/manual-lab/topology.clab.yml --cleanup
```

## Pencatatan

Stopwatch menambah baris bermode `baseline_manual` ke `runs/metrics/stage_timings.csv`
dan `results.csv`, jadi langsung terbaca `experiments/analysis.ipynb`. Waktu menjawab
pertanyaan PASS/FAIL tidak masuk durasi langkah, tetapi masuk `time_to_validation_s`.

Isi juga lembar ini. Kolom kesalahan tidak bisa dicatat otomatis dan berguna untuk laporan.

| Tanggal | Pelaksana | Skenario | Repetisi | run_id | Salah ketik atau langkah diulang | Catatan |
|---|---|---|---|---|---|---|
| | | | | | | |

Usulan jumlah percobaan (bagian 11 no. 9): CR02, CR05, CR07, CR08, CR16, masing-masing
dua kali. Itu mencakup perubahan IP, ASN, node baru, dan dua kesalahan.
