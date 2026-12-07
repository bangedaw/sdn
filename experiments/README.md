# Eksperimen (manu; baseline Ansible oleh ponso)

| Lokasi | Isi |
|---|---|
| `scenarios/CR01..CR20.yaml` | 20 change request (C9): 15 valid, 5 salah |
| `runner.py` | Menjalankan skenario untuk mode `pipeline` atau `baseline_ansible` |
| `baselines/manual_runbook.md`, `baselines/manual_timer.py` | Baseline manual dan stopwatch-nya (M6) |
| `baselines/ansible/` | [Baseline Ansible](baselines/ansible/README.md) (P5) |
| `analysis.ipynb` | Tabel dan grafik untuk laporan (M7) |

## Menjalankan pipeline

Butuh stack NetBox (E1), bootstrap dan seed (E2), Containerlab, dan `.env` lengkap.
Jalankan dari root repo. Terminal pertama, service pipeline:

```bash
uv run uvicorn twinci.runtime:create_runtime_app --factory --host 0.0.0.0 --port 8001
```

Terminal kedua:

```bash
uv run python experiments/runner.py CR01 CR07 --repetitions 1   # coba dulu
uv run python experiments/runner.py                             # 20 skenario x 5
uv run python experiments/runner.py --resume                    # lanjutkan yang terputus
```

Setiap percobaan: reset NetBox sebagai `twin-ci`, terapkan perubahan sebagai `operator`,
lalu tunggu run yang memuat **tepat** request ID perubahan itu. Bila tidak ada, terpecah
menjadi beberapa run, atau tercampur perubahan lain, percobaan dicatat `error` dan tidak
ditebak. Karena itu **jangan mengubah NetBox selama eksperimen berjalan**.

## Menjalankan baseline Ansible

Siapkan target sesuai [panduan P5](baselines/ansible/README.md), dan **matikan service pipeline**:

```bash
uv run python experiments/runner.py --mode baseline_ansible --target <dir>/target.json
```

Skenario yang menambah atau menghapus node/link (CR06, CR08, CR11, CR14, CR20) dicatat
`skipped`, karena target P5 hanya mendukung perubahan konfigurasi.

## Hasil

Semua ada di `runs/metrics/`: `results.csv`, `stage_timings.csv`, `resource_samples.csv`
(C8), dan `experiment_runs.csv` yang memetakan `run_id` ke skenario dan repetisi.

```bash
uv sync --locked --group analysis
uv run --group analysis jupyter lab experiments/analysis.ipynb
```

## Format skenario

Mengikuti C9, dengan dua tambahan:

- `$ref` boleh bersarang dan punya `field` opsional (default `id`), misalnya
  `field: cable.id` untuk menemukan kabel sebuah interface.
- `{nonce}` di dalam string diganti nilai acak, supaya mengubah field yang tidak
  ikut di-reset tetap menghasilkan perubahan di setiap repetisi.

ASN yang dirujuk skenario dibuat runner sebelum mulai, karena tidak termasuk cakupan webhook.
