# NetBox-to-Containerlab CI

Fondasi tugas besar SDN Topic 23: perubahan NetBox akan diuji pada twin
FRR sebelum hasil validasi ditulis kembali. Saat ini tersedia model Pydantic,
Protocol, Settings, hierarki error, fixture sintetis ring empat router, dan unit test.
Persiapan P1 mencakup konfigurasi lab manual empat router, smoke lab dua router,
preflight Linux dan pengumpulan bukti. **P1 belum dinyatakan lulus di lab nyata**.
Fetcher, webhook/queue, renderer, lab manager, orchestrator, probe, validator,
reporter, sampler, baseline, dan eksperimen **belum diimplementasikan**.

Acuan tunggal: [pembagian tugas dan desain C1–C12](docs/pembagian-tugas-netbox-containerlab-ci.md).
Pelengkap Fase 0 di bagian 12 masih draf review ketiga anggota.
Spesifikasi resmi terpisah tidak tersedia untuk pengecekan konflik.

## Tooling Python

Python **3.12**, uv **0.9.10** (sama dengan CI). Pemeriksaan dasar bisa dijalankan
di Windows; NetBox/Containerlab nantinya membutuhkan Linux native atau WSL2
dengan Docker Engine dan Containerlab, sesuai pilihan lingkungan di desain.

`uv.lock` sudah tersedia setelah dibuat melalui terminal pengguna. Pemeriksaan
`uv lock --check --offline` lulus. Sertakan lockfile ini dalam commit.
Untuk instalasi dari checkout proyek:

```bash
uv sync --locked --group dev
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
uv run --no-sync pytest tests/unit
```

Setelah lockfile tersedia, anggota lain mulai dari `uv sync --locked --group dev`.
Dependency runtime mencakup stack aplikasi di desain. Grup `dev` berisi Ruff,
pytest, httpx; grup `analysis` (pandas, matplotlib, JupyterLab) dan `baseline`
(ansible-core, Linux/WSL) tidak dipasang oleh pemeriksaan dasar:

```bash
uv sync --locked --group analysis
# Untuk ponso di Linux/WSL; koleksi community.docker disiapkan pada P5:
uv sync --locked --group baseline
```

Tidak perlu `.env`, token, Docker, root, atau koneksi NetBox untuk unit test.
Salin `.env.example` ke `.env` ketika komponen terkait mulai dipakai. Settings
tidak menghubungi layanan dan menunda pemeriksaan secret sampai `require_netbox`,
`require_webhook`, atau `require_lab` dipanggil pemilik komponen.

### Jika pytest mendapat Access denied di Windows

Jika `tmp_path` gagal mengakses `Temp/pytest-of-sabeink` atau pytest tidak dapat
menulis `.pytest_cache`, gunakan direktori baru yang unik untuk setiap eksekusi.
Jalankan dari root repo melalui PowerShell:

```powershell
$pytestRunDir = Join-Path (Get-Location) ('.pytest-local-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $pytestRunDir | Out-Null
uv run --no-sync pytest tests/unit --basetemp "$pytestRunDir/tmp" -o "cache_dir=$pytestRunDir/cache"
```

Ini mengalihkan folder sementara dan cache tanpa mengubah izin folder lama.
Direktori `.pytest-local-*` diabaikan Git. Jalankan kembali seluruh blok untuk
membuat lokasi baru, termasuk saat berpindah antara terminal pengguna dan agen.
`--basetemp` dapat menghapus isi target sebelum test; karena itu gunakan subfolder
`tmp` dari lokasi unik di atas, bukan direktori berisi pekerjaan lain.

## Infrastruktur terpisah

Belum ada instalasi sistem, layanan, image pull, atau lab yang dijalankan.
Panduan persiapan dan pembuktian P1 ada di
[golden lab](fixtures/golden_lab/README.md), termasuk smoke test T0.4,
deploy, pemeriksaan delapan peer, 12 ping loopback, cleanup, dan pengulangan.
Rekomendasi awal: Ubuntu 24.04 LTS WSL2 dengan Docker Engine native dan
Containerlab 0.79.0. Ini keputusan sementara yang belum diuji pada mesin pengguna.
Sesi agen mendapat Access denied saat mengakses WSL dan Docker.
Rencana kombinasi NetBox **4.6.x**, netbox-docker **5.0.2**, netbox-bgp **0.19.0**,
dan pynetbox **7.8.0** didukung tabel kompatibilitas upstream; sumber dan batas
verifikasi ada di [bagian 12 desain](docs/pembagian-tugas-netbox-containerlab-ci.md#12-pelengkap-fase-0--draf-untuk-review).
Patch/tag/digest NetBox dan Containerlab belum dikunci. Rilis FRR **10.7.1**
tercantum upstream, tetapi ketersediaan tag/digest image dan operasinya belum
terverifikasi; `FRR_IMAGE` sengaja kosong sampai P1.

## Direktori dan pemilik

| Lokasi | Isi / pemilik |
|---|---|
| `src/twinci/models/`, `interfaces.py`, `config.py`, `errors.py` | Fondasi bersama; review edo, ponso, manu |
| `src/twinci/netbox/`, `src/twinci/api/`, `deploy/netbox/` | edo: NetBox, fetcher, reporter, ingress, queue |
| `src/twinci/synth/`, `src/twinci/lab/`, `src/twinci/pipeline/` | ponso: renderer, Containerlab, orchestrator |
| `src/twinci/validation/`, `src/twinci/metrics/` | manu: probe, check, convergence, metrik |
| `fixtures/` | Golden IR dan ekspektasi; dapat dipakai tanpa NetBox |
| `fixtures/golden_lab/`, `fixtures/smoke_lab/` | Kandidat konfigurasi manual P1/T0.4; bukti runtime masih diperlukan |
| `scripts/check-lab-env.sh`, `scripts/collect-lab-evidence.sh` | Preflight dan bukti manual P1; tidak menjalankan installer/deploy/destroy |
| `tests/unit/` | Test kontrak tanpa layanan |
| `tests/twin/` | Tempat test lab manu; tidak dikumpulkan oleh default pytest/CI |
| `experiments/` | manu; baseline Ansible oleh ponso |
| `docs/` | Satu dokumen desain/pembagian tugas |
| `.github/workflows/ci.yml` | CI Python + uv, sync locked, Ruff, unit test |
| `runs/` | Artefak lokal, diabaikan Git |

Package komponen hanya mempunyai keterangan batas kepemilikan, tanpa
implementasi dummy yang mengembalikan sukses. Golden IR adalah data sintetis
sesuai C1, bukan rekaman API/FRR. Golden lab manual sudah ditulis; pembuktian
runtime tetap diperlukan pada P1.

## Langkah berikutnya dan review

- **Bersama:** review perubahan kontrak schema 1.1 dan lockfile; jalankan
  `uv sync --locked --group dev` pada checkout setiap anggota, lalu pemeriksaan CI.
- **edo:** E1 verifikasi patch/image stack, kemudian E2 bootstrap/seed dan
  rekam API nyata; E3/E4 bergantung E2. E5 dapat mulai dari Protocol dan fixture
  setelah review, dengan queue satu worker dan metadata job yang utuh.
- **ponso:** jalankan panduan P1 untuk membuktikan golden lab manual, delapan peer
  Established dan cleanup; P3 bisa mulai dari kontrak lifecycle. P2 menunggu target P1;
  P4 bisa memakai fake dan wajib menguji cleanup setelah reporter/deploy gagal.
- **manu:** M4 sampler/writer bisa mulai dari kontrak metrik, M1 parser/probe
  dari Protocol; output FRR nyata menunggu P1. M2/M3 bergantung M1. Jangan
  menggunakan konfigurasi kandidat untuk mematikan kebutuhan default route.

Masih perlu keputusan tim: pilihan WSL, mesin acuan, deadline resmi,
`ENFORCE_GLOBAL_UNIQUE`, golden topology, pytest tanpa pyATS, interpretasi CR13,
dan baseline/repetisinya. Transport korelasi request ID NetBox dan pengaitan
metadata skenario juga perlu dibuktikan pada E2/E5; hasil ambigu harus ditolak.
Seluruh daftar dan dampaknya ada di bagian 11–12 desain.

Rekomendasi: branch per tugas, PR dengan satu reviewer lain dan check
`Basic CI / unit` wajib hijau, tanpa direct push ke branch utama. Perubahan
kontrak/model/Protocol/CSV/skenario wajib review ketiga anggota dan kenaikan
schema. Aturan ini baru rekomendasi; branch protection tidak diubah.

## Hasil pemeriksaan setup

Pemeriksaan terbaru memakai `.venv` proyek: Python 3.12.4, pytest 8.4.2 dan
Ruff 0.8.6. Hasil terbaru: **32 unit test lulus** dengan direktori sementara/cache unik,
`ruff check .`, `ruff format --check .`, dan `uv lock --check --offline` lulus.
Pemeriksaan awal memakai paket global; kegagalan jaringan saat membuat lockfile
dan cache pytest Windows sudah memiliki langkah penyelesaian di atas.
Instalasi bersih pada mesin lain dan job GitHub Actions belum diverifikasi.
Enam test tambahan memeriksa wiring, bind mount, serta konfigurasi manual
terhadap golden IR; ini pemeriksaan statis, bukan pembuktian FRR berjalan.
