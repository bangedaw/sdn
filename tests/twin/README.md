# Uji lab nyata — di luar CI dasar

CI dan default pytest hanya mengumpulkan `tests/unit`. Manu tetap pemilik
wrapper validasi M2; belum ada implementasi checks/convergence di sini.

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
digest image, hasil pytest dan bukti cleanup yang nyata pada PR. Test belum
dibuktikan terhadap Containerlab 0.79.0; jika format inspect berbeda, perbarui
adapter dan unit test berdasarkan output nyata tanpa mengarang rekaman fixture.
