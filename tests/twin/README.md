# Uji lab nyata — di luar CI dasar

CI dan default pytest hanya mengumpulkan `tests/unit`.

## Lifecycle P3 (ponso)

`test_lab_manager.py` membuat salinan golden lab di direktori sementara dengan
nama unik `twin-lifecycle-<uuid>`. Ia melakukan deploy → inspect → destroy,
menangani cleanup lewat finally bila deploy gagal sebagian, dan menguji destroy
berulang. Ia tidak menguji delapan sesi BGP atau konvergensi (P1/M2/M3).

Prasyarat: Linux native/WSL2, Docker Engine lokal dan akses daemon, Containerlab
dengan izin networking yang sesuai, serta image FRR yang telah diverifikasi dan
di-pull. Persiapan mengikuti [panduan P1](../../fixtures/golden_lab/README.md).
Jalankan dari root checkout Linux setelah unit test lulus:

```bash
uv sync --locked --group dev
# Export FRR_IMAGE dengan tag/digest nyata sesuai panduan P1 terlebih dahulu.
TWINCI_RUN_LIFECYCLE=1 uv run --no-sync pytest tests/twin/test_lab_manager.py -v
```

Tanpa flag eksplisit atau pada Windows, test **skipped**, bukan bukti lulus.
Dengan flag aktif tetapi konfigurasi/dependency tidak tersedia, test gagal.
Test tidak mengaktifkan sudo, tidak memanggil cleanup_stale atau destroy --all,
dan tidak memakai nama tetap twin-golden milik lab manual.

Bandingkan daftar interface host sebelum/sesudah dan periksa Docker network
untuk memastikan tidak ada veth/network sisa. Simpan versi Docker/Containerlab,
digest image, hasil pytest dan bukti cleanup yang nyata pada PR. Test lulus
terhadap Containerlab 0.79.0 pada I1 (8 Desember 2026) setelah adapter memakai
`inspect --all`, karena `inspect --name` keluar 1 untuk lab yang belum ada. Jika
versi lain berbeda, perbarui adapter dan unit test berdasarkan output nyata tanpa
mengarang rekaman fixture.

## Startup hasil renderer P2 (ponso)

Setelah P1 terbukti dan akses daemon siap, jalankan:

```bash
# FRR_IMAGE harus sudah diexport dengan tag/digest terverifikasi.
TWINCI_RUN_RENDERED_LAB=1 uv run --no-sync pytest tests/twin/test_renderer.py -v
```

Test merender golden IR ke direktori sementara/nama run unik, deploy melalui
manager P3, memeriksa hostname/ASN/network loopback pada running-config FRR,
dan mencoba cleanup dalam finally termasuk jika handle belum tersedia.
Tanpa flag eksplisit atau di Windows, test skipped. Ini bukan bukti semua sesi
Established, semua route diterima, atau seluruh ping lulus; pemeriksaan tersebut
tetap mengikuti P1 dan implementasi validator manu. Test lulus terhadap
Containerlab 0.79.0 pada I1 (8 Desember 2026).

## Validasi M2/M3 (manu)

`test_validation_live.py` menjalankan `FrrProbe`, penantian konvergensi, dan keempat check
terhadap lab yang **sudah menyala**. Tidak men-deploy atau menghapus apa pun.

```bash
containerlab deploy -t fixtures/golden_lab/topology.clab.yml
TWINCI_LAB_NAME=twin-golden uv run --no-sync pytest tests/twin/test_validation_live.py -v
```

Container dicari lewat label `containerlab` dan `twinci.node`. Untuk topologi selain golden,
isi `TWINCI_LAB_IR` dengan path file IR-nya.
