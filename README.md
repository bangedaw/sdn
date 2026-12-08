# NetBox-to-Containerlab CI

Fondasi tugas besar SDN Topic 23: perubahan NetBox akan diuji pada twin
FRR sebelum hasil validasi ditulis kembali. Saat ini tersedia model Pydantic,
Protocol, Settings, hierarki error, fixture sintetis ring empat router, dan unit test.
Persiapan P1 mencakup konfigurasi lab manual empat router, smoke lab dua router,
preflight Linux dan pengumpulan bukti. P1 terbukti di Containerlab 0.79.0 pada I1;
lihat [Integrasi I1](#integrasi-i1).
P3 menyediakan `ContainerlabManager` untuk deploy, inspect, destroy, dan cleanup
eksplisit, beserta unit test dan test lifecycle Linux yang harus diaktifkan.
Lifecycle P3 lulus terhadap Containerlab 0.79.0 pada I1.
E5 menyediakan webhook ingress FastAPI dan `JobQueue` satu worker; lihat bagian
[Webhook ingress (E5)](#webhook-ingress-e5). E1/E2 menyediakan stack NetBox,
bootstrap, seed/reset golden topology, dan rekaman API nyata; lihat
[NetBox bootstrap dan golden state (E2)](#netbox-bootstrap-dan-golden-state-e2).
E3 menyediakan `NetBoxTopologyFetcher` (NetBox ke IR); lihat
[Fetcher NetBox ke IR (E3)](#fetcher-netbox-ke-ir-e3). E4 menyediakan
`NetBoxReporter` untuk write-back hasil run ke NetBox; lihat
[Reporter NetBox (E4)](#reporter-netbox-e4). E6 membuat webhook dan Event Rule
lewat bootstrap; lihat [Event Rule dan webhook (E6)](#event-rule-dan-webhook-e6).
P2 menyediakan `JinjaLabRenderer`, empat template paket, serta pemetaan interface
C1 tanpa koneksi NetBox/lab. Perbandingan kandidat golden dan topologi enam node
diuji secara statis; pembuktian startup FRR tersedia sebagai test Linux opt-in.
P4 menyediakan `PipelineOrchestrator` dan `StageTimer` dengan unit test berbasis
Protocol/fake, penanganan kegagalan dan hasil lokal.
`pipeline/composition.py` merangkai E3/E4/P2/P3/P4 dan worker E5, serta jalur
E3/P2/P5 untuk baseline. Komponen M1-M4 wajib dipasok eksplisit; tidak ada default
palsu atau layanan yang dimulai saat import.
P5 menyediakan target persisten, playbook Ansible dan runner pengukuran;
[panduan P5](experiments/baselines/ansible/README.md) memisahkan persiapan,
apply tanpa pengukuran, reset dan integrasi M4. DoD CSV/runtime P5 belum terpenuhi.
M1-M7 menyediakan probe FRR, check, konvergensi, metrik, 20 skenario, baseline manual
dan notebook; lihat [Validasi, metrik, dan eksperimen (M1-M7)](#validasi-metrik-dan-eksperimen-m1-m7).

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
# Untuk ponso di Linux/WSL; instalasi koleksi terpisah ada di panduan P5:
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

Stack NetBox E1 sudah berjalan di mesin edo (Arch Linux native): NetBox
**4.6.10**, netbox-docker **5.0.2**, netbox-bgp **0.19.0**, dengan digest image dan
bukti verifikasi di [deploy/netbox](deploy/netbox/README.md). Lab Containerlab
belum dijalankan. Panduan persiapan dan pembuktian P1 ada di
[golden lab](fixtures/golden_lab/README.md), termasuk smoke test T0.4,
deploy, pemeriksaan delapan peer, 12 ping loopback, cleanup, dan pengulangan.
Rekomendasi awal: Ubuntu 24.04 LTS WSL2 dengan Docker Engine native dan
Containerlab 0.79.0. Ini keputusan sementara yang belum diuji pada mesin pengguna.
Sesi agen mendapat Access denied saat mengakses WSL dan Docker.
Rencana kombinasi NetBox **4.6.x**, netbox-docker **5.0.2**, netbox-bgp **0.19.0**,
dan pynetbox **7.8.0** didukung tabel kompatibilitas upstream; sumber dan batas
verifikasi ada di [bagian 12 desain](docs/pembagian-tugas-netbox-containerlab-ci.md#12-pelengkap-fase-0--draf-untuk-review).
Patch dan digest NetBox sudah dikunci pada E1; versi Containerlab belum dikunci. Rilis FRR **10.7.1**
tercantum upstream, tetapi ketersediaan tag/digest image dan operasinya belum
terverifikasi; `FRR_IMAGE` sengaja kosong sampai P1.

## Direktori dan pemilik

| Lokasi | Isi / pemilik |
|---|---|
| `src/twinci/models/`, `interfaces.py`, `config.py`, `errors.py` | Fondasi bersama; review edo, ponso, manu |
| `src/twinci/netbox/`, `src/twinci/api/`, `deploy/netbox/` | edo: NetBox, fetcher, reporter, ingress, queue |
| `src/twinci/synth/`, `src/twinci/lab/`, `src/twinci/pipeline/` | ponso: renderer, Containerlab, orchestrator |
| `src/twinci/baselines/`, `experiments/baselines/ansible/` | ponso: target persisten, Ansible, runner P5 |
| `src/twinci/validation/`, `src/twinci/metrics/` | manu: probe, check, convergence, metrik |
| `fixtures/` | Golden IR dan ekspektasi; dapat dipakai tanpa NetBox |
| `fixtures/golden_lab/`, `fixtures/smoke_lab/` | Konfigurasi manual P1/T0.4; terbukti di Containerlab 0.79.0 pada I1 |
| `scripts/check-lab-env.sh`, `scripts/collect-lab-evidence.sh` | Preflight dan bukti manual P1; tidak menjalankan installer/deploy/destroy |
| `tests/unit/` | Test kontrak tanpa layanan |
| `tests/twin/` | Test lifecycle P3 ponso dan tempat test validasi manu; di luar default pytest/CI |
| `experiments/` | manu; baseline Ansible oleh ponso |
| `docs/` | Satu dokumen desain/pembagian tugas |
| `.github/workflows/ci.yml` | CI Python + uv, sync locked, Ruff, unit test |
| `runs/` | Artefak lokal, diabaikan Git |

Package yang belum diimplementasikan hanya berisi keterangan kepemilikan;
manager lab P3 dan renderer P2 sudah mempunyai implementasi nyata. Golden IR adalah data sintetis
sesuai C1, bukan rekaman API/FRR. Golden lab manual sudah ditulis; pembuktian
runtime tetap diperlukan pada P1.

## Langkah berikutnya dan review

Integrasi ponso yang bisa dikerjakan tanpa M1-M4 tersedia melalui
`twinci.pipeline.composition`:

- `build_pipeline(settings, *, probe_factory, validator, sampler, metrics)`
  menyambungkan fetcher E3, reporter E4, renderer P2 dan manager P3 ke P4.
- `create_pipeline_app(settings, *, probe_factory, validator, sampler, metrics)`
  menyambungkan instance P4 ke worker E5 selama lifespan FastAPI. Akses recovery
  lokal melalui `app.state.orchestrator.pending_cleanup` dan
  `cleanup_pending_lab()`; tidak menambah endpoint cleanup.
- `build_ansible_baseline(settings, *, target, playbook, sampler, metrics)`
  menyambungkan E3/P2/P5 untuk target yang sudah dipersiapkan. Controller M5
  memanggil `runner.run(job)` dengan mode baseline_ansible secara langsung.

Semua factory hanya merakit objek: tidak deploy, fetch, menulis NetBox atau
memulai worker saat konstruksi. Secret/image diperiksa saat konstruksi komponen;
worker baru mulai pada lifespan aplikasi. Pakai satu worker Uvicorn, tanpa
`--reload` untuk runtime lab. Jangan gunakan `create_default_app` ingress sebagai
pipeline lengkap: factory itu tetap hanya menerima antrean tanpa runner.
Pada I1, pasok implementasi probe_factory/validator/sampler/metrics milik manu
ke factory di atas, lalu jalankan aplikasi hasilnya lewat Uvicorn. Nama class
M1-M4 belum ditentukan oleh ponso. Tidak ada dynamic plugin loader atau CLI yang
mengklaim pipeline siap saat komponen wajib belum tersedia.

- **Bersama:** review perubahan kontrak schema 1.2 (`config_apply`, baseline tanpa verdict) dan lockfile; jalankan
  `uv sync --locked --group dev` pada checkout setiap anggota, lalu pemeriksaan CI.
- **edo:** E1 sampai E6 sudah tersedia dan smoke test I1 lulus; lihat
  [Integrasi I1](#integrasi-i1). Berikutnya membantu X1.
- **ponso:** P1, startup renderer P2, lifecycle P3, dan P4 dengan komponen asli
  terbukti di Containerlab 0.79.0 pada I1. Review perbaikan adapter inspect P3 dan
  `exec` route default di template P2 (bagian 12.14). Tersisa test reload P5 di
  Linux. Jangan membuat CSV atau verdict palsu.
- **manu:** M1 sampai M7 sudah tersedia. Review check `default_route` yang
  diperketat dan rekaman FRR baru (bagian 12.14). Berikutnya koordinasi X1 di
  mesin acuan.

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
Ruff 0.8.6. Hasil terbaru: **305 unit test lulus** dengan direktori sementara unik
dan cacheprovider dimatikan pada pemeriksaan integrasi terbaru,
`ruff check .`, `ruff format --check .`, dan `uv lock --check --offline` lulus.
Pemeriksaan awal memakai paket global; kegagalan jaringan saat membuat lockfile
dan cache pytest Windows sudah memiliki langkah penyelesaian di atas.
Instalasi bersih pada mesin lain dan job GitHub Actions belum diverifikasi.
Delapan kasus komposisi tambahan memeriksa factory tanpa koneksi/deploy,
konfigurasi tidak lengkap, alur API-worker-fetch-render-report-cleanup asli dengan
transport/lab/M1-M4 fake, kegagalan write-back dan baseline tanpa reporter.
P5 menambahkan 25 kasus unit untuk target persisten, subprocess Ansible dengan
fake, kegagalan bootstrap, korelasi sampel, stage aktif dan baseline tanpa verdict.
Test lab P5 Linux berstatus skipped pada Windows; Ansible syntax-check dan
pengukuran CSV M4 belum dijalankan. Schema sumber kini 1.2; artefak lama 1.1
harus dipertahankan dengan versi kodenya, bukan dilabel ulang.
Enam test tambahan memeriksa wiring, bind mount, serta konfigurasi manual
terhadap golden IR; ini pemeriksaan statis, bukan pembuktian FRR berjalan.
Tambahan 50 kasus P3 menguji lifecycle dengan respons CLI sintetis dan kegagalan
proses. Test lifecycle nyata berstatus skipped di Windows; tidak dihitung lulus.
P2 menambahkan 32 kasus unit test renderer; test Linux hasil render juga di luar
CI dasar. Satu warning deprecation FastAPI/Starlette pada test ingress masih
terlihat. Build distribusi offline belum bisa dijalankan karena hatchling tidak
tersedia di cache; pengemasan wheel masih perlu dicek pada lingkungan berjaringan.
P4 menambahkan 54 kasus timer/orchestrator, termasuk cleanup deploy parsial,
reporter gagal, kombinasi error, retensi, clock skew, persistensi atomik dan
pemanggilan melalui JobQueue. Tidak ada klaim pipeline utuh sudah berjalan.

## Orchestrator dan pengukuran stage (P4)

Implementasi berada di `src/twinci/pipeline/orchestrator.py` dan `timing.py`.
Semua komponen wajib diberikan oleh pemanggil melalui Protocol C3; tidak ada
komponen dummy/default sukses di production. Contoh penyambungan pada I1 setelah
objek komponen asli disiapkan oleh pemilik masing-masing:

```python
from twinci.pipeline.orchestrator import PipelineOrchestrator

pipeline = PipelineOrchestrator(
    source=fetcher, renderer=renderer, lab=lab_manager,
    probe_factory=probe_factory, validator=validator, reporter=reporter,
    sampler=sampler, metrics=metrics_writer, settings=settings,
)
# E5 dapat menerima pipeline.run sebagai runner:
# app = create_app(settings, runner=pipeline.run)
```

Ini contoh komposisi, bukan entrypoint yang sudah dapat menjalankan seluruh
pipeline. E4 dan M1–M4 masih harus menyediakan implementasi aslinya. P4 khusus
mode pipeline; mode baseline menggunakan runner P5/M6 tersendiri.

StageTimer memakai monotonic clock untuk durasi, timestamp UTC, serta lock untuk
current_stage dan snapshot timings. Hanya satu stage aktif; di antara stage
nilainya None. StageTiming tetap didefinisikan hanya di models/metrics.py.
queue_wait diukur dari created_at ingress sampai run mulai; time_to_validation
dari event paling awal (created_at untuk manual) sampai upaya reporter selesai,
termasuk reporter gagal. Teardown berada sesudahnya. Clock skew negatif dicatat
sebagai metrics_error dengan nilai null/interval dihilangkan, tidak dijadikan nol.

Setiap run mendapat direktori baru `runs/<run_id>/` dan lab `twin-<run_id>`.
ID queue biasa dipertahankan; ID nonstandar dan ID berawalan encoded- dipetakan
secara penuh ke `encoded-<UTF8-hex>` agar tetap unik dan tidak menjadi traversal
path. Metadata run_id/correlation_id/trigger/ekspektasi tidak diubah. Run directory
yang sudah ada ditolak, tanpa menimpa hasil atau mencoba deploy.

Sebelum write-back, P4 menyimpan report.json serta snapshot run.json. Setelah
cleanup, stop sampler, dan upaya penulisan metrik, run.json diganti secara atomik
dengan hasil akhir. Reporter/writer menerima deep-copy agar tidak mengubah
hasil otoritatif. Writer menerima snapshot berstatus done; finished_at pada hasil
otoritatif ditetapkan setelah upaya writer dan sebelum persistensi final.

FAIL/ERROR dengan KEEP_LAB_ON_FAIL=true dapat dipertahankan; PASS tetap
dibersihkan, termasuk saat reporter gagal. Deploy parsial memakai bundle sebagai
target destroy bila handle belum tersedia. P4 tidak memanggil cleanup_stale.
Status reporting/cleanup serta error utama tetap terpisah. Error sampler/writer
dan penyimpanan artefak lokal dicatat di metrics_error tanpa mengganti verdict;
sampler.stop tetap dicoba setelah start gagal sebagian. Sampel dengan run_id
lain ditolak agar metrik eksperimen tidak tercampur.

Jika disk menolak persistensi final, snapshot sebelumnya bisa tetap berstatus
running; periksa metrics_error pada hasil return/API dan log, jangan menganggap
snapshot lama sebagai hasil final. Exception biasa komponen membentuk report
ERROR atau error pada kanal terkait; KeyboardInterrupt/SystemExit diteruskan
sesudah upaya finalisasi. Satu lock mencegah overlap pemanggilan pada instance
yang sama; deployment layanan tetap wajib memakai satu worker/instance per host.

Jika cleanup gagal atau lab dipertahankan, `pipeline.pending_cleanup` menyimpan
snapshot target dan run berikutnya pada instance itu berakhir ERROR sebelum
fetch/deploy. Sesudah pemeriksaan/debug selesai, caller dapat memanggil
`pipeline.cleanup_pending_lab()` untuk destroy target tersebut dan membuka
penahan hanya jika cleanup berhasil. Ini operasi eksplisit; lab debug tidak
dihapus otomatis. Status cleanup pada hasil run lama tetap catatan historis.
Penahan ini berada di memori instance, sehingga sebelum worker dihidupkan ulang,
integrasi I1 harus memeriksa/membersihkan resource lama di host sesuai P3.

## Renderer IR ke lab (P2)

```python
import os
from pathlib import Path
from uuid import uuid4

from twinci.models.ir import Topology
from twinci.synth.renderer import JinjaLabRenderer

topo = Topology.model_validate_json(Path("fixtures/golden_ir.json").read_text(encoding="utf-8"))
run_id = uuid4().hex
renderer = JinjaLabRenderer(frr_image=os.environ["FRR_IMAGE"])
bundle = renderer.render(topo, Path("runs") / run_id / "lab", f"twin-{run_id}")
print(bundle.model_dump_json(indent=2))
```

FRR_IMAGE harus tag eksplisit selain latest atau digest sha256 aktual yang sudah
diverifikasi sesuai P1; renderer tidak menghubungi registry. Image ditulis literal
di YAML, sehingga deploy hasil render tidak memerlukan substitusi FRR_IMAGE.
Hasil berupa topology.clab.yml dan frr.conf/daemons/vtysh.conf per node, yang dapat
langsung diberikan ke ContainerlabManager. Render sendiri tidak menjalankan lab.

Template di `src/twinci/synth/templates/` dimuat melalui PackageLoader dengan
StrictUndefined. Output memakai UTF-8/LF, urutan kanonik C2 dan tanpa timestamp
dinamis. Interface lo ditulis terlebih dahulu di FRR agar sesuai acuan manual;
interface data berikutnya mengikuti urutan leksikografis. eth0 dilarang, nama
ethN tidak diganti otomatis, dan lo tidak boleh menjadi endpoint link.

Semua template diselesaikan di memori sebelum membuat file. Direktori output
harus baru, termasuk direktori kosong yang sudah ada akan ditolak. Jika I/O gagal
di tengah penulisan, RenderError dilempar tanpa LabBundle; file parsial dibiarkan
untuk diagnosis. Jangan deploy direktori parsial; pakai direktori run baru saat
mengulang. Renderer tidak menghapus atau menimpa pekerjaan sebelumnya.

Local IP sesi diterapkan melalui update-source; salah remote ASN, duplikat IP,
serta default originate yang dimatikan tetap masuk konfigurasi. Ekspektasi
validasi independen tidak digunakan renderer untuk memperbaiki konfigurasi.
Perbandingan YAML terhadap golden hanya menormalkan nama lab, image dari shell
menjadi literal, dan label fixture menjadi label sumber rendered; konfigurasi
router, daemon, serta vtysh dibandingkan byte per byte. Pelengkap dan status
review tercatat di bagian 12.10 dokumen desain.

## Containerlab manager (P3)

Implementasi: `src/twinci/lab/containerlab.py`. Manager mengikuti Protocol C3,
memakai argv tanpa shell, timeout per proses, serta runtime Docker eksplisit.
Environment `FRR_IMAGE` diteruskan; `CLAB_*` dihapus dari proses anak agar flag
scope/path tidak berubah oleh konfigurasi shell. Manager tidak menambahkan sudo.

Pemakaian oleh caller dengan bundle khusus satu run bernama unik:

```python
from twinci.lab.containerlab import ContainerlabManager

# bundle disediakan renderer P2 atau salinan fixture dengan nama run unik.
# Persiapan salinan untuk uji nyata tersedia di tests/twin/test_lab_manager.py.
manager = ContainerlabManager(timeout_s=180)
handle = manager.deploy(bundle)
# Caller memakai handle untuk probe/validasi, lalu memanggil:
manager.destroy(handle)
```

Contoh ini menunjukkan API; alur try/finally dan retensi diimplementasikan pada
P4. Untuk menjalankan percobaan lengkap sekarang, gunakan test lifecycle opt-in
yang membuat nama lab unik dan selalu mencoba cleanup. Nama node dipetakan dari
label Docker resmi pada container hasil inspect, bukan pola nama container.
Deploy menolak lab dengan nama sama yang sudah ada; caller harus memakai
run_id unik dan tidak memakai destroy untuk mengambil alih lab sesi lain.
P4 kelak mengatur retensi KEEP_LAB_ON_FAIL; manager tidak otomatis rollback.

`destroy(bundle)` juga dapat dipakai setelah deploy gagal sebelum handle
tersedia. Pertahankan file topologi asli sampai cleanup berhasil. File yang
hilang, nama topologi berubah, atau identitas/path tidak cocok menghasilkan
LabError. Manager tidak menggantinya dengan destroy seluruh lab/prefix.

`cleanup_stale(prefix="twin-")` hanya dipanggil secara eksplisit ketika worker
berhenti. Operasi ini menganggap lab ber-prefix tersebut di bawah `runs_dir`
layak dibersihkan, termasuk lab debug yang dipertahankan. Tidak ada deteksi umur
atau worker aktif. Prefix wildcard/kosong ditolak; topologi di luar `runs_dir`
diabaikan. Untuk teardown satu run, selalu gunakan `destroy(target)`.

Deploy/destroy memakai direktori topologi sebagai cwd. `destroy --cleanup`
meminta Containerlab membersihkan direktorinya sendiri dan memeriksa ulang
sisa container/direktori; source topologi/config dan bukti run dipertahankan.
Ketiadaan veth/network sisa tetap perlu pembuktian Linux sesuai P1/P3.
Petunjuk uji nyata: [tests/twin](tests/twin/README.md).

## Webhook ingress (E5)

Implementasi: `src/twinci/api/` (`webhook.py`, `queue.py`, `app.py`), sesuai C7
dan bagian 12.2 desain. Menjalankan ingress di host (butuh `WEBHOOK_SECRET` di `.env`):

```bash
uv run uvicorn twinci.api.app:create_default_app --factory --host 0.0.0.0 --port 8001
```

Host `0.0.0.0` diperlukan agar `netbox-worker` dapat menjangkau ingress lewat
`host.docker.internal`. Tanpa runner, job hanya antre; orchestrator P4 kelak
dipasang lewat `create_app(settings, runner=orchestrator.run)`.

| Perilaku | Keputusan |
|---|---|
| Signature | HMAC-SHA512 hex atas body mentah pada `X-Hook-Signature`; salah atau hilang memberi 401 |
| Normalisasi | `request.user` dan `request.id` diutamakan; `username` dan `request_id` di level atas deprecated di NetBox 4.6 dan dihapus di 4.7 |
| Anti-loop | Event dari `CI_USERNAME` dibalas `ignored_user` |
| Cakupan | `dcim.device`, `dcim.interface`, `dcim.cable`, `ipam.ipaddress`, `netbox_bgp.bgpsession` (nama tipe plugin diverifikasi E2) |
| Debounce | Event bergabung ke job pending terbaru hanya jika datang kurang dari `DEBOUNCE_S` sejak event terakhir job itu, job belum mulai, bukan job manual, tanpa context skenario, dan ekspektasi sama. Setiap event yang bergabung memundurkan waktu rilis job |
| Worker | Satu thread; job disalin sebagai snapshot saat mulai. Exception di luar orchestrator dicatat sebagai run `ERROR` |
| Ekspektasi | `VALIDATION_EXPECTATIONS_FILE` dibaca setiap submit; file rusak memberi 503 |
| `run_id` | `YYYYMMDDtHHMMSSz-<8 hex>` huruf kecil agar `twin-<run_id>` lolos pola `LabBundle.lab_name` |
| Penyimpanan run | Di memori proses; hilang saat ingress berhenti |

Payload di `fixtures/webhook_payloads/` adalah rekaman nyata dari NetBox 4.6.10 (E6),
kecuali `site_created.json`; lihat [Event Rule dan webhook (E6)](#event-rule-dan-webhook-e6).

## NetBox bootstrap dan golden state (E2)

Butuh stack E1 berjalan dan `.env` berisi `NETBOX_ADMIN_TOKEN` (token v2 admin dengan
write enabled). Semua perintah dijalankan dari root repo dan aman diulang.

```bash
uv run python -m twinci.netbox.bootstrap
uv run python scripts/seed_netbox.py
uv run python scripts/reset_netbox.py
uv run python scripts/record_netbox_api.py
```

| Perintah | Token | Isi |
|---|---|---|
| `twinci.netbox.bootstrap` | admin | Tag `twin`, role `router`, platform `frr`, device type `frr-router`, RIR privat `twinci-private`, custom field C1, user `twin-ci` dan `operator`, permission `twinci-write`/`twinci-read`, webhook dan Event Rule `twin-ci` (E6), token v2 kedua user. Token baru ditulis ke `.env` hanya jika token yang ada tidak lolos `/api/authentication-check/` sebagai user yang benar |
| `scripts/seed_netbox.py` | `twin-ci` | Membuat atau menyamakan objek golden dari `fixtures/golden_ir.json`, tanpa menghapus apa pun |
| `scripts/reset_netbox.py` | `twin-ci` | Sama dengan seed, ditambah menghapus objek di cakupan twin yang tidak ada di golden (device bertag `twin`, interface, IP, kabel, sesi) |
| `scripts/record_netbox_api.py` | `twin-ci` | Merekam respons API cakupan twin ke `fixtures/netbox_api/` |

Semua tulisan memakai upsert yang hanya mengirim PATCH bila ada field berbeda,
sehingga run ulang tidak membuat change log atau webhook baru. Urutan reset dibuat
aman terhadap FK netbox-bgp: sesi yang tidak diinginkan dihapus dulu, IP dan
interface ekstra baru dihapus setelah sesi golden diarahkan ulang.

Verifikasi 1 Desember 2026 (NetBox 4.6.10):

| Pemeriksaan | Hasil |
|---|---|
| Bootstrap dua kali | Run pertama `created=16`; run berikutnya `unchanged=16` |
| Seed dua kali | Run pertama `created=47`; run kedua `unchanged=47` |
| Reset setelah mutasi oleh `operator` meniru CR07, CR08, CR10, CR11, CR12, CR16 plus IP ekstra di `r3:lo` | `created=3, updated=4, deleted=6`; reset dan seed berikutnya `unchanged=47` |
| IP duplikat (CR10) | Diterima NetBox karena `ENFORCE_GLOBAL_UNIQUE=false` |
| Rekaman API | 4 device, 12 interface, 12 IP, 4 kabel, 8 sesi; tidak ada token atau password |

User `operator` dibuat dengan password acak kecuali `NETBOX_OPERATOR_PASSWORD` diisi
sebelum bootstrap pertama. Untuk login UI sebagai operator, set password-nya:
`docker compose exec netbox /opt/netbox/netbox/manage.py changepassword operator`
dari `deploy/netbox/netbox-docker`.

ASN yang dibuat skenario (misalnya 65099 pada CR07) berada di luar cakupan twin dan
tidak dihapus reset; objek itu tidak memengaruhi fetch.

## Fetcher NetBox ke IR (E3)

Implementasi: `src/twinci/netbox/client.py` (`NetBoxClient`) dan
`src/twinci/netbox/fetcher.py` (`NetBoxTopologyFetcher`, memenuhi `TopologySource`).

```python
from twinci.config import Settings
from twinci.netbox.client import NetBoxClient
from twinci.netbox.fetcher import NetBoxTopologyFetcher

settings = Settings()
topology = NetBoxTopologyFetcher(
    NetBoxClient.from_settings(settings), settings.twin_scope_tag
).fetch()
```

Lima query `NetBoxClient` sama dengan `fixtures/netbox_api/manifest.json`: device
bertag cakupan dan berstatus active, lalu interface, IP, kabel, dan sesi BGP
dengan filter `device_id` device tersebut.

| Masukan dari NetBox | Perlakuan |
|---|---|
| Role bukan `router`, platform bukan `frr`, atau tanpa site | `DataContractError` |
| Nama interface di luar `lo`/`ethN`, termasuk `eth0` | `DataContractError` |
| `lo` tanpa IP, atau IP loopback bukan `/32` | `DataContractError` |
| Lebih dari satu IPv4 pada satu interface | `DataContractError` |
| `local_as` berbeda antar sesi satu device, atau device tanpa sesi aktif | `DataContractError` (ASN node diturunkan dari `local_as`) |
| Kabel ke interface di luar cakupan atau bukan satu terminasi per sisi | `DataContractError` |
| Payload tak terduga (field hilang) | `DataContractError` |
| IP duplikat, remote ASN salah, default originate hilang | Diteruskan ke IR untuk diuji twin |
| Sesi berstatus selain `active` | Diabaikan |
| IPv6 dan IP yang tidak terpasang di interface cakupan | Diabaikan |
| Sesi tanpa nama | Diberi nama `<node>-<remote_ip>` |
| `remote_node` | Dari FK `remote_address` ke pemilik IP, sehingga tetap tepat saat IP duplikat |

Verifikasi: unit test mengubah rekaman API nyata menjadi IR yang sama persis dengan
`fixtures/golden_ir.json`, termasuk saat urutan respons API dibalik. Terhadap NetBox
4.6.10 yang menyala, fetch golden state menghasilkan IR yang sama (sekitar 0,4 detik);
CR07 diteruskan dengan remote ASN 65099, sedangkan CR13 ditolak sebagai
`DataContractError` sesuai C2.

## Reporter NetBox (E4)

Implementasi: `src/twinci/netbox/reporter.py` (`NetBoxReporter`, memenuhi
`ResultReporter`). Metode tulis ada di `NetBoxClient`: `get_object`,
`set_custom_fields`, dan `add_journal`.

```python
from twinci.config import Settings
from twinci.netbox.reporter import NetBoxReporter

reporter = NetBoxReporter.from_settings(Settings())
outcome = reporter.report(run)
```

| Verdict | `twin_validation` | Journal `kind` | Isi journal |
|---|---|---|---|
| PASS | `verified` | `success` | Jumlah check lulus dan durasi konvergensi |
| FAIL | `failed` | `danger` | Daftar check gagal beserta detailnya |
| ERROR (atau `run.report` kosong) | `error` | `warning` | `error_detail`, atau `run.error` |

- Field `twin_validation` dan `twin_last_run` (= `run_id`) ditulis ke semua device
  aktif bertag cakupan yang masih ada saat pelaporan.
- Journal ditempel pada objek di `trigger` (duplikat digabung). Run manual memakai
  device cakupan. Isi journal juga mencantumkan trigger atau alasan run manual.
- Target trigger diresolusi lewat `object_type` + `object_id` dengan GET terlebih
  dahulu. Respons 404, event tanpa ID, dan tipe objek di luar C7 masuk
  `skipped_targets`. Jika tidak ada trigger yang tersisa, journal dipasang pada
  device cakupan dan menyebut objek yang hilang.
- Status: semua tulisan berhasil berarti `succeeded`. Ada target terlewat atau
  sebagian gagal berarti `partial`. Tidak ada tulisan yang berhasil dan ada error
  koneksi/auth/5xx berarti `failed`. Tidak ada target sama sekali berarti
  `partial`. Reporter tidak melempar exception untuk kegagalan NetBox.
- Semua tulisan memakai token `twin-ci`, sehingga diabaikan ingress (C7).

Verifikasi terhadap NetBox 4.6.10 dengan token `twin-ci`:

- Run manual PASS: empat device bernilai `verified` dan masing-masing mendapat
  journal `success`.
- Run FAIL dengan trigger IP, sesi BGP, dan kabel: journal `danger` menempel pada
  ketiga objek, termasuk `netbox_bgp.bgpsession`.
- Run ERROR dengan trigger IP yang sudah terhapus: hasilnya `partial` dengan
  `skipped_targets`, dan journal `warning` jatuh ke empat device.
- Field `twin_validation` dengan `ui_editable: no` tetap bisa ditulis lewat API.

## Event Rule dan webhook (E6)

`twinci.netbox.bootstrap` kini juga membuat dua objek berikut, dan bootstrap
memerlukan `WEBHOOK_SECRET` di `.env`:

| Objek | Isi |
|---|---|
| Webhook `twin-ci` | `POST` JSON ke `WEBHOOK_URL`, dengan default `http://host.docker.internal:<API_PORT>/webhook/netbox`. Secret sama dengan `WEBHOOK_SECRET`, dan body memakai payload default NetBox |
| Event Rule `twin-ci` | Object type sama persis dengan `WEBHOOK_OBJECT_TYPES` ingress; event created, updated, dan deleted; action webhook `twin-ci`. `extras.journalentry` tidak termasuk, sehingga journal dari reporter E4 tidak memicu run |

Merekam ulang payload webhook asli (ingress harus dimatikan karena port-nya dipakai):

```bash
uv run python scripts/record_webhook_payloads.py --count 5
```

Script ini mendengarkan di `API_PORT`, menolak signature yang salah, dan menyimpan
setiap body sebagai `<model>_<event>.json`. Tulisan oleh `twin-ci` diberi akhiran
`_by_twin_ci`.

Verifikasi terhadap NetBox 4.6.10:

| Pemeriksaan | Hasil |
|---|---|
| Bootstrap dua kali | Run pertama membuat webhook dan Event Rule; run kedua `unchanged=18` |
| Operator mengubah IP, sesi BGP, membuat lalu menghapus interface; `twin-ci` mengubah device | Lima webhook bertanda tangan valid diterima dari `netbox-worker` lewat `host.docker.internal`, lalu direkam ke `fixtures/webhook_payloads/` |
| FastAPI ingress asli, operator mengubah IP | `202 Accepted` dari `netbox-worker`; `GET /runs` menampilkan run `queued` dengan trigger `updated ipam.ipaddress` oleh `operator` |
| FastAPI ingress asli, `twin-ci` mengubah device | `200 OK` (`ignored_user`), tidak ada run baru |
| Event `deleted` | Payload tetap membawa `data.id`, sehingga reporter E4 dapat mencatatnya sebagai target terhapus |

## Validasi, metrik, dan eksperimen (M1-M7)

Pipeline lengkap dengan komponen asli (butuh Linux/WSL2 dengan Containerlab):

```bash
uv run uvicorn twinci.runtime:create_runtime_app --factory --host 0.0.0.0 --port 8001
```

| Tugas | Lokasi |
|---|---|
| M1 `FrrProbe` dan parser | `src/twinci/validation/probe.py`, rekaman di `fixtures/frr_outputs/` |
| M2 empat check, M3 konvergensi | `src/twinci/validation/{checks,runner}.py` |
| M4 `PsutilSampler`, `CsvMetricsWriter` | `src/twinci/metrics/` |
| M5 skenario dan runner | `src/twinci/experiments/`, [experiments/](experiments/README.md) |
| M6 baseline manual | [runbook](experiments/baselines/manual_runbook.md) |
| M7 analisis | `experiments/analysis.ipynb` |

Perilaku check `default_route` dijelaskan di bagian 12.14 dokumen desain.

Verifikasi 7 Desember 2026 (NetBox 4.6, FRR 10.7.1, Docker Desktop di Windows). Lab
dinyalakan dengan pengganti Containerlab yang tidak masuk repo, jadi **P3 dan Containerlab
belum terbukti**, dan waktunya bukan data eksperimen:

| Pemeriksaan | Hasil |
|---|---|
| Golden lab | Konvergen sekitar 3 detik, 34 check PASS |
| Remote AS salah | `timed_out=true`, verdict FAIL |
| 20 skenario lewat webhook, masing-masing sekali | 15 valid PASS; CR07, CR10, CR16, CR18 FAIL; CR13 ERROR |
| Repetisi kedua CR01, CR05, CR08 | Hasil sama, reset bekerja |
| Notebook | Berjalan sampai akhir dengan CSV dari run di atas |

Hasil di Containerlab sungguhan ada di [Integrasi I1](#integrasi-i1).

## Integrasi I1

Dijalankan 8 Desember 2026 di host Arch Linux native milik edo: Docker 29.10.1,
Containerlab 0.79.0 (paket Arch resmi dari rilis upstream, checksum cocok, mode
non-root lewat grup `clab_admins`), FRR 10.7.1
(`quay.io/frrouting/frr@sha256:e995beaa…`), NetBox 4.6.10 + netbox-bgp 0.19.0.

```bash
uv run uvicorn twinci.runtime:create_runtime_app --factory --host 0.0.0.0 --port 8001
```

| Tahap | Hasil |
|---|---|
| Preflight `scripts/check-lab-env.sh` (lewat `uv run` agar `python3` = 3.12) | Lulus |
| Smoke dua router (T0.4) | 2 peer Established, ping loopback 0% loss, destroy tanpa sisa container |
| Golden lab P1 | 8 sesi Established, route BGP ke semua loopback, 12 ping 0% loss, link host sebelum dan sesudah destroy identik |
| Route default BGP P1 | Awalnya tidak `selected` karena default `eth0`; setelah `exec` bagian 12.14, `selected` di r2, r3, r4 |
| `tests/twin/test_validation_live.py` (M2/M3) | 5/5 lulus |
| `tests/twin/test_lab_manager.py` (P3) | Lulus setelah adapter inspect diperbaiki |
| `tests/twin/test_renderer.py` (P2) | Lulus setelah adapter inspect diperbaiki |
| Smoke I1: `operator` mengubah satu IP | Webhook diterima, lab `twin-<run_id>` 4 node menyala, konvergen 2,8 detik, 34 check PASS, keempat device `verified` di NetBox, reporting `succeeded`, cleanup `succeeded`, tidak ada container tersisa |
| `experiments/runner.py CR01 CR07 CR16 --repetitions 1` | CR01 PASS, CR07 FAIL (sesi tidak Established, menunggu timeout 90 detik), CR16 FAIL; NetBox kembali ke golden |

Waktu stage smoke I1 (detik): queue_wait 3,0; api_fetch 0,7; render 0,01;
lab_deploy 1,4; bgp_convergence 5,0; test_exec 4,9; report 1,5; teardown 0,8.
Time to validation 16,6 detik. Angka ini bukti fungsi, bukan data X1.

Temuan dan perbaikannya:

| Temuan | Perbaikan |
|---|---|
| `containerlab inspect --name <lab>` keluar 1 bila lab belum ada, sehingga deploy pertama P3 selalu gagal | Adapter memakai `inspect --all` lalu memfilter nama lab |
| Default kernel lewat `eth0` mengalahkan default BGP (distance 0), sehingga twin tidak membuktikan default route | `exec: ip route del default` di template P2 dan golden lab; check `default_route` mewajibkan BGP `selected` (bagian 12.14) |
| Subnet manajemen Containerlab `172.20.20.0/24` bentrok dengan network Docker lain di host (`172.20.0.0/16`) | Hentikan proyek pemilik network itu selama uji lab; lihat panduan golden lab |
