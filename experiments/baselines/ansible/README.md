# P5: baseline konfigurasi Ansible (ponso)

Baseline ini mengambil IR NetBox melalui E3, merender konfigurasi melalui P2,
lalu menerapkannya ke lab persisten melalui `community.docker`. Lab dibuat sekali
sebelum pengukuran dan dibersihkan secara eksplisit setelah seluruh pengukuran.
Ansible exit code 0 berarti penerapan selesai; tidak menghasilkan verdict routing
PASS, convergence, validasi M2/M3, atau write-back NetBox.

## Prasyarat dan instalasi

Jalankan dari root repo pada Linux native/WSL2 dengan Docker Engine lokal melalui
`unix:///var/run/docker.sock`, Containerlab, dan hak akses yang sudah disiapkan
sesuai panduan [P1](../../../fixtures/golden_lab/README.md). Jangan gunakan daemon
Docker jarak jauh: label path topologi harus cocok dengan path absolut di host ini.
`FRR_IMAGE` harus berisi tag/digest eksplisit yang dibuktikan pada P1. Tag pada
test unit adalah masukan sintetis, bukan bukti tersedianya image.

```bash
uv sync --locked --group baseline
uv run --no-sync ansible-galaxy collection install -r experiments/baselines/ansible/requirements.yml
uv run --no-sync ansible-playbook --syntax-check experiments/baselines/ansible/apply.yml
```

Grup baseline sudah tercantum dalam `uv.lock`; koleksi Ansible dipasang terpisah,
dengan versi `community.docker==4.8.2` dalam requirements.yml. Metadata upstream
menetapkan ansible-core >=2.15; rentang proyek 2.18 memenuhi syarat tersebut.
Ini verifikasi kompatibilitas metadata, belum pembuktian eksekusi di lingkungan P1.

## Menyiapkan dan mencoba target tanpa pengukuran

Direktori output harus baru. Semua perintah berikut benar-benar mengubah lab;
gunakan hanya target baseline privat dan satu pengendali pada satu waktu.

```bash
uv run --no-sync python experiments/baselines/ansible/control.py prepare \
  --out runs/baseline-target --lab-name twin-baseline-reference

# Offline: terapkan IR kandidat eksplisit. Tidak menghasilkan CSV eksperimen.
uv run --no-sync python experiments/baselines/ansible/control.py apply-unmeasured \
  --target runs/baseline-target/target.json \
  --ir fixtures/golden_ir.json --out runs/baseline-apply-001

# E3 live: hilangkan --ir; NETBOX_URL/NETBOX_TOKEN harus disiapkan.
# Reset konfigurasi lab di luar pengukuran, tanpa mereset NetBox:
uv run --no-sync python experiments/baselines/ansible/control.py reset \
  --target runs/baseline-target/target.json --out runs/baseline-reset-001

# Setelah seluruh percobaan selesai:
uv run --no-sync python experiments/baselines/ansible/control.py destroy \
  --target runs/baseline-target/target.json
```

Persiapan memakai salinan output renderer, menghapus bind `frr.conf` hanya pada
salinan itu dan menambahkan label baseline. File konfigurasi di container menjadi
writable; `daemons`/`vtysh.conf` tetap read-only. Konfigurasi manual P1 dan keluaran
renderer biasa tidak diubah. Bootstrap gagal, termasuk deploy parsial, selalu
mencoba destroy target milik persiapan tersebut. Sesudah persiapan sukses,
target.json menyimpan identitas dan konfigurasi awal; jangan pindahkan direktori
target atau jalankan perintah dari host/WSL berbeda.

Playbook memeriksa semua container, label resmi Containerlab, marker baseline,
status running, mount dan alat reload sebelum menyalin konfigurasi. Full candidate
disalin ke `/etc/frr/frr.conf` lalu disinkronkan memakai `frr-reload.py --reload`:
penghapusan perintah lama ikut diterapkan. Tidak memakai `vtysh -f` yang hanya
menambahkan perintah. Reload gagal dapat meninggalkan keadaan parsial; simpan log,
lakukan reset eksplisit dan pastikan keadaan awal sebelum repetisi berikutnya.
Tidak ada rollback otomatis atau restart/deploy tersembunyi.

## Pengukuran melalui runner P5

`twinci.baselines.runner.AnsibleBaselineRunner` memerlukan `TopologySource`,
`LabRenderer`, `BaselineTarget`, `AnsibleConfigApplier`, `Settings`, serta
`ResourceSampler` dan `MetricsWriter` asli dari M4. Panggil `run(PipelineJob)`
dengan `context.mode="baseline_ansible"`; metadata scenario_id, repetition,
expected_verdict dan correlation_id tetap dibawa tanpa menciptakan actual verdict.
Ekspektasi C12 tetap dibawa untuk korelasi, tidak dievaluasi oleh baseline.

Stage: `api_fetch`, `render`, `config_apply`. Sampel mencakup interval run tersebut;
bootstrap, reset, teardown dan antrean eksperimen tidak dimasukkan. `run.report`
dan `time_to_validation_s` tetap null. Kegagalan fetch/render/apply masuk run.error;
kegagalan sampler/writer/persistensi masuk metrics_error. run.json adalah hasil
lokal final, sementara CSV harus dibuat oleh writer M4. Writer menerima snapshot
done; error write_result/persistensi yang terjadi kemudian terlihat di run.json,
return atau log. Target tetap hidup pada sukses maupun gagal; cleanup_status
not_needed merujuk teardown per run yang memang tidak dijalankan.

M4 belum tersedia di checkout ini. Runner sudah bisa diuji menggunakan fake unit,
tetapi DoD P5 berupa satu skenario nyata dan `stage_timings.csv` mode baseline
**belum terpenuhi**. Jangan memakai `apply-unmeasured` sebagai dataset pengukuran.
Factory `twinci.pipeline.composition.build_ansible_baseline(settings, target=...,
playbook=..., sampler=..., metrics=...)` sudah merangkai fetcher NetBox E3,
renderer dan applier asli. Pasok instance M4 saat tersedia, lalu panggil
`runner.run(job)`; tidak perlu menulis ulang sambungan E3/P2/P5. Factory tidak
menyiapkan/deploy target dan tidak memanggil reporter atau validator.
Integrasi M4 harus menerima report null dan stage config_apply; tidak boleh
mengubah null menjadi PASS/ERROR routing. Pengendali eksperimen M5 mengatur urutan
reset NetBox (E2), reset lab, mutasi operator, fetch dan run dengan korelasi eksplisit.
Kegagalan apply harus menghentikan repetisi sampai target berhasil dipulihkan.

Versi ini menerima perubahan konfigurasi (IP/loopback, ASN, default originate)
pada node/link yang tetap. Perubahan node/link ditolak sebelum apply. Skenario
struktur perlu keputusan tim tentang target fisik yang adil sebelum eksperimen;
dukungan 20 skenario penuh belum diklaim. Satu instance menserialkan run; tidak
ada lock antar proses/instance. Jangan gunakan target yang sama secara paralel,
dan jangan jalankan baseline bersamaan dengan pipeline saat mengukur resource.

## Verifikasi dan keputusan kontrak

```bash
TWINCI_RUN_ANSIBLE_BASELINE=1 uv run --no-sync pytest tests/twin/test_ansible_baseline_live.py
```

Test ini membuat target sendiri, mengubah loopback/default originate, memeriksa
perintah lama terhapus, identitas container tetap, lalu reset dan cleanup. Ini
uji penerapan konfigurasi, bukan validator routing atau dataset eksperimen. Belum
dijalankan terhadap Linux/FRR nyata dalam sesi implementasi ini.

Stage baru config_apply menaikkan envelope bersama dari schema 1.1 ke **1.2**;
review edo, ponso, manu wajib sebelum merge. Fixture sumber sudah diperbarui.
Artefak 1.1 ditolak loader 1.2: pertahankan hasil lama beserta versi kodenya,
regenerasi IR/ekspektasi masukan dengan versi baru; jangan mengganti label versi
pada hasil eksperimen lama. Keputusan ini dan batas struktur masih draf review
di [desain tunggal bagian 12.12](../../../docs/pembagian-tugas-netbox-containerlab-ci.md).

Sumber: [metadata community.docker 4.8.2](https://github.com/ansible-collections/community.docker/blob/4.8.2/meta/runtime.yml),
[copy_into](https://docs.ansible.com/ansible/latest/collections/community/docker/docker_container_copy_into_module.html),
[exec](https://docs.ansible.com/ansible/latest/collections/community/docker/docker_container_exec_module.html),
[FRR reload 10.7.1](https://github.com/FRRouting/frr/blob/frr-10.7.1/tools/frr-reload.py).
