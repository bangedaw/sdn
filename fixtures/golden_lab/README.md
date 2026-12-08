# Golden lab manual — persiapan lingkungan dan P1

Sumber desain: [C1–C4 dan keputusan P1](../../docs/pembagian-tugas-netbox-containerlab-ci.md).
Lab ring `r1—r2—r3—r4—r1` ditulis manual, bukan hasil renderer P2.
Smoke dua router untuk T0.4 ada di `../smoke_lab/`.

**Status: konfigurasi dan tes statis tersedia; smoke/deploy/konvergensi/cleanup
nyata BELUM DIVERIFIKASI.** Sesi agen mendapat Access denied pada WSL dan Docker.
Tes Python tidak membuktikan sintaks diterima FRR atau kedelapan sesi Established.

## Keputusan awal

- Rekomendasi distro baru: **Ubuntu 24.04 LTS di WSL2**; Python 3.12 tersedia
  pada seri distro ini. Linux native tetap didukung. Ini pelengkap opsi Ubuntu
  22.04 pada desain awal; distro yang sudah bekerja tidak perlu dihapus.
- Gunakan **Docker Engine di distro Linux**. Pada distro ini nonaktifkan
  integrasi Docker Desktop sesuai rancangan proyek; jangan menghapus instalasi
  Desktop yang mungkin dipakai proyek lain.
- Target Containerlab **0.79.0**, sesuai seri rancangan dan
  [rilis resmi 0.79](https://containerlab.dev/rn/0.79/). Versi yang benar-benar
  digunakan harus dicatat pada bukti, bukan diasumsikan sudah terpasang.
- Kandidat FRR **10.7.1**, tetapi registry/digest belum terverifikasi dari sesi
  ini. Tidak ada fallback ke latest. Topologi memerlukan `FRR_IMAGE` eksplisit;
  gunakan digest hasil pull untuk run pembuktian yang dapat diulang.
- Data-plane memakai IP zebra dari `frr.conf`, forwarding IPv4 aktif di
  namespace container, rp_filter dinonaktifkan untuk jalur ring asimetris.
  `eth0` tetap manajemen; tidak ada alamat link yang dipasang melalui exec.
- Bind ketiga file read-only; jangan `write memory`. Perubahan referensi dibuat
  pada file host kemudian redeploy. Label `twinci.fixture` dan `twinci.node`
  membantu pengumpulan bukti tanpa menebak nama container.

Keputusan ini rekomendasi implementasi sementara; belum persetujuan tim.
Tidak ada perubahan model atau signature kontrak.

Pelengkap P2: konfigurasi manual golden dan smoke sekarang mengikat local IP
setiap sesi secara eksplisit dengan `neighbor ... update-source ...`. Ini
memastikan field local_ip dalam IR tidak diabaikan atau diperbaiki diam-diam
oleh pemilihan alamat otomatis FRR. IP/ASN/topologi tidak berubah. Pelengkap ini
masih perlu review dan pembuktian runtime bersama kandidat konfigurasi lainnya;
referensi manual tidak dibuat ulang otomatis dari template renderer.

## 1. Siapkan Linux/WSL

Di PowerShell pengguna, periksa distro sebelum membuat yang baru:

```powershell
wsl --status
wsl --list --verbose
# Hanya bila belum mempunyai distro yang akan digunakan:
wsl --install -d Ubuntu-24.04
```

Pastikan distro terpilih memakai WSL2. Ikuti kebutuhan restart/login Windows
yang ditampilkan installer. Seluruh perintah berikut dijalankan di terminal
Ubuntu/Linux, bukan Git Bash/PowerShell. Simpan checkout lab di filesystem Linux
(misalnya `~/projects/sdn`), supaya permission bind mount dan tooling native
konsisten. Transfer pekerjaan melalui Git sesudah perubahan ini di-commit;
jangan kehilangan perubahan checkout Windows atau membuat dua branch bernama
sama dengan isi berbeda di dua clone.

Pasang Docker Engine dari [petunjuk Ubuntu resmi](https://docs.docker.com/engine/install/ubuntu/)
(repository apt resmi dan service lokal). Jangan menyalin `.venv` Windows ke
Linux. Untuk Python gunakan `uv sync --locked --group dev` di checkout Linux.
Pasang uv **0.9.10** menggunakan [installer resmi](https://docs.astral.sh/uv/getting-started/installation/)
berversi; unduh dan periksa skrip sebelum menjalankannya:

```bash
curl -fsSL https://astral.sh/uv/0.9.10/install.sh -o /tmp/twinci-install-uv.sh
less /tmp/twinci-install-uv.sh
sh /tmp/twinci-install-uv.sh
# Buka ulang terminal jika uv belum masuk PATH.
uv python install 3.12
uv sync --locked --group dev
```

Pasang Containerlab dari [petunjuk resmi](https://containerlab.dev/install/),
pilih versi 0.79.0 serta paket arsitektur yang sesuai dari release upstream,
dan verifikasi checksum rilis sebelum memasangnya. Catat versi Docker yang
benar-benar terpasang. Tidak ada installer sistem otomatis dalam repo ini.

Perintah Docker di bawah mengasumsikan akun pengguna sudah dapat mengakses
daemon Linux lokal melalui konfigurasi akses resmi. Untuk Containerlab yang
memerlukan sudo, teruskan hanya `FRR_IMAGE`, misalnya
`sudo --preserve-env=FRR_IMAGE containerlab ...`; jangan menjalankan `sudo uv`.

## 2. Verifikasi dan pilih image

Jalankan dari root repo. Kandidat di bawah bukan klaim bahwa tag tersedia:

```bash
mkdir -p runs/p1
docker manifest inspect quay.io/frrouting/frr:10.7.1 > runs/p1/image-manifest.json
# Lanjut hanya jika manifest ditemukan dan arsitektur host didukung.
docker pull quay.io/frrouting/frr:10.7.1
docker image inspect quay.io/frrouting/frr:10.7.1 \
  --format '{{range .RepoDigests}}{{println .}}{{end}}'
```

Pilih RepoDigest `quay.io/frrouting/frr@sha256:...` yang benar dari output nyata,
lalu `export FRR_IMAGE='<digest tersebut>'`. Jangan menyalin placeholder secara
literal. Jika tag tidak tersedia, hentikan dan pilih rilis/tag resmi yang memang
tersedia; catat perubahan versi pada bagian keputusan P1 dalam dokumen desain.

```bash
set -o pipefail
bash scripts/check-lab-env.sh | tee runs/p1/environment.txt
```

Preflight hanya membaca lingkungan dan image lokal; tidak pull/deploy/install.
Script memerlukan `python3` versi 3.12, uv, Containerlab, dan Docker Linux.
Jika memakai Python managed uv, pastikan juga python3 pada PATH sesuai versi
tersebut. `FRR_IMAGE` tidak otomatis diambil dari `.env` oleh Containerlab;
export variabel di shell atau teruskan secara eksplisit saat memakai sudo.

## 3. Smoke dua router (T0.4)

```bash
containerlab deploy -t fixtures/smoke_lab/topology.clab.yml
containerlab inspect -t fixtures/smoke_lab/topology.clab.yml
containerlab inspect -t fixtures/smoke_lab/topology.clab.yml --format json \
  > runs/p1/smoke-inspect.json
bash scripts/collect-lab-evidence.sh smoke
```

Ambil screenshot inspect sesuai T0.4. Periksa dua peer (masing-masing satu)
Established dan ping dua arah memakai sumber loopback, loss 0%. Collector
menyimpan setiap eksekusi pada direktori unik yang ditampilkan di stdout.
Apabila FRR belum siap/peer belum Established, periksa log lalu ulangi collector;
script ini tidak melakukan polling konvergensi M3 atau memberi verdict M2.

```bash
containerlab destroy -t fixtures/smoke_lab/topology.clab.yml --cleanup
docker ps --all --filter label=twinci.fixture=smoke
```

Jika deploy gagal sebagian, tetap jalankan destroy dengan topologi yang sama.
Jangan gunakan docker system prune atau destroy seluruh lab pada host.

## 4. Deploy dan buktikan golden ring (P1)

```bash
ip -details link show > runs/p1/host-links-before.txt
containerlab deploy -t fixtures/golden_lab/topology.clab.yml
containerlab inspect -t fixtures/golden_lab/topology.clab.yml
containerlab inspect -t fixtures/golden_lab/topology.clab.yml --format json \
  > runs/p1/golden-inspect.json
bash scripts/collect-lab-evidence.sh golden
```

Collector memakai ID container yang ditemukan lewat label fixture/node, bukan
nama container yang dirangkai. Ia menyimpan show version, running-config,
summary BGP, route IPv4, alamat interface, log, serta 12 ping berarah dari setiap
loopback ke tiga loopback lain. Exit nonzero menandakan ada perintah/ping gagal;
exit zero **bukan** bukti semua check lulus. Tidak ada parser/probe produksi
atau implementasi validator dalam script P1 ini.

Review bukti yang terkumpul:

- Empat container running, tidak restart berulang.
- Masing-masing node mempunyai dua peer Established; total delapan sesi.
- Dua IP data-plane /31 dan satu loopback /32 per node cocok golden IR.
- Setiap router mempunyai route **BGP** ke tiga loopback lain.
- r2/r3/r4 mempunyai route **BGP selected** `0.0.0.0/0`. Default kernel/manajemen
  lewat eth0 tidak memenuhi syarat ini. r1 adalah originator, tidak diwajibkan
  mempunyai route default BGP lokal.
- Seluruh 12 ping memakai sumber loopback dan loss 0%.
- Log/running-config tidak menunjukkan perintah konfigurasi ditolak.

Setiap node menjalankan `ip route del default` lewat `exec` saat deploy, sehingga
default manajemen `eth0` tidak menutupi default BGP (bagian 12.14 desain). Jika
deploy gagal dengan pesan subnet `172.20.20.0/24` overlap network Docker lain,
hentikan proyek pemilik network tersebut selama uji lab; jangan mengubah
`mgmt` di topologi hanya untuk satu host.

Gunakan nama/ID aktual dari inspect/collector untuk diagnosis manual:
`docker exec <ID-aktual> vtysh -c 'show bgp summary'`.
Jika peer Established tetapi prefix kosong, periksa policy eBGP dan konfigurasi
network loopback. Jika alamat link kosong, periksa daemon zebra, mgmtd, log
startup, permission file, dan path bind. Jangan menyuntikkan IP memakai exec
untuk menyamarkan kegagalan penerapan `frr.conf`.

## 5. Cleanup dan pengulangan

Sebelum destroy, simpan inspect dan interface host untuk bukti cleanup:

```bash
containerlab inspect interfaces -t fixtures/golden_lab/topology.clab.yml \
  > runs/p1/golden-interfaces-before.txt
containerlab destroy -t fixtures/golden_lab/topology.clab.yml --cleanup
docker ps --all --filter label=twinci.fixture=golden
ip -details link show > runs/p1/host-links-after.txt
```

Pastikan tidak ada container fixture tersisa dan link/veth milik lab tersebut
sudah hilang dengan membandingkan snapshot sebelum deploy, inspect interfaces,
dan snapshot sesudah destroy. Jaringan manajemen bersama dapat tetap digunakan lab lain;
jangan menghapus resource global secara paksa. Ulangi deploy → collect → destroy
sekali lagi dengan digest yang sama dan direktori evidence baru. Bukti run
sebelumnya tetap tersimpan karena collector menggunakan direktori unik.

## 6. Penyelesaian dan handoff

P1 baru boleh disebut selesai setelah smoke, delapan sesi, route, seluruh ping,
cleanup, dan pengulangan di atas benar-benar lolos. Sampai saat itu fixture ini
**kandidat referensi**, belum golden output yang tervalidasi untuk P2.

Catat tanggal, kernel/WSL, versi Docker/Containerlab, digest FRR, commit sumber,
hasil setiap item, dan lokasi bukti nyata pada ringkasan PR. Bukti mentah lokal
ada di `runs/` (diabaikan Git); bagikan bukti yang relevan melalui PR tanpa
secret. Manu kemudian merekam output nyata yang dibutuhkan M1 ke
`fixtures/frr_outputs/` dengan penamaan/format miliknya. P2 baru menggunakan
file ini sebagai target setelah hasil P1 direview.

Referensi teknis: [FRR BGP](https://docs.frrouting.org/en/latest/bgp.html),
[startup image 10.7.1](https://github.com/FRRouting/frr/blob/frr-10.7.1/docker/alpine/docker-start),
[daemon 10.7.1](https://github.com/FRRouting/frr/blob/frr-10.7.1/tools/etc/frr/daemons),
[Containerlab Linux](https://containerlab.dev/manual/kinds/linux/),
[variabel topologi](https://containerlab.dev/manual/topo-def-file/#environment-variables).
