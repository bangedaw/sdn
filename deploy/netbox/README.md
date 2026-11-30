# Infrastruktur NetBox (E1, edo)

Stack NetBox lokal untuk twinci: netbox-docker **5.0.2** dengan NetBox **4.6.10**
dan plugin netbox-bgp **0.19.0**. Upstream netbox-docker tidak di-vendor; `setup.sh`
meng-clone tag yang dikunci ke `netbox-docker/` (diabaikan Git) lalu menyalin file
override dari direktori ini.

| File | Isi |
|---|---|
| `setup.sh` | Clone netbox-docker pada `NETBOX_DOCKER_REF` (default `5.0.2`), tolak checkout tag lain, salin override. Aman dijalankan ulang |
| `docker-compose.override.yml` | Image plugin lokal, port `8000`, `GRANIAN_WORKERS=2`, `start_period` 600 detik, `ENFORCE_GLOBAL_UNIQUE=false`, `extra_hosts` pada `netbox-worker` |
| `Dockerfile-Plugins` | Base `netboxcommunity/netbox:v4.6-5.0.2`, pasang plugin lewat `uv pip`, `collectstatic` |
| `plugin_requirements.txt` | `netbox-bgp==0.19.0` |
| `configuration/plugins.py` | `PLUGINS = ["netbox_bgp"]` |

## Menjalankan

Butuh Docker Engine + Compose v2 di Linux native atau WSL2.

```bash
cd deploy/netbox
./setup.sh
cd netbox-docker
docker compose build netbox
docker compose up -d
docker compose ps
```

Start pertama menjalankan migrasi database. Di mesin acuan edo butuh sekitar dua
menit sebelum `netbox` healthy; `start_period` bawaan 90 detik tidak cukup sehingga
`netbox-worker` gagal start. Override menaikkannya menjadi 600 detik. Jika worker
tetap berstatus `Created`, jalankan `docker compose up -d` sekali lagi.

Buat akun admin sekali secara interaktif (akun `twin-ci` dan `operator` dibuat
`bootstrap.py` pada E2):

```bash
docker compose exec netbox /opt/netbox/netbox/manage.py createsuperuser
```

UI: <http://localhost:8000>. Port host dapat diubah dengan `NETBOX_PORT`, lalu
sesuaikan `NETBOX_URL` di `.env`.

Setiap kali file di direktori ini berubah, jalankan ulang `./setup.sh` dan
`docker compose build netbox` sebelum `docker compose up -d`.

Menghentikan stack: `docker compose down`. Menghapus seluruh data NetBox:
`docker compose down -v`.

## Verifikasi E1 (1 Desember 2026, Arch Linux, Docker 29.9.3, Compose 5.7.0)

| Pemeriksaan | Hasil |
|---|---|
| Base image | `netboxcommunity/netbox@sha256:91b823a05cb51004f07acc2228ccc2993f38b0f0bf711b403b0fdf85e51277e8` |
| Versi di image | NetBox 4.6.10 (`release.yaml`), netbox-bgp 0.19.0, Django 6.0.8 |
| Status service | `netbox`, `netbox-worker`, `postgres`, `redis`, `redis-cache` healthy |
| Plugin | `settings.PLUGINS == ["netbox_bgp"]`, 41 migrasi `netbox_bgp` diterapkan, `/api/plugins/bgp/` membalas 403 tanpa token |
| Object type BGP session | `netbox_bgp.bgpsession`, sama dengan cakupan webhook E5 |
| Webhook ke host | Dari `netbox-worker`, `host.docker.internal` = `172.17.0.1`; `http://host.docker.internal:8001/` membalas 200 dari listener di host `0.0.0.0:8001` |
| `ENFORCE_GLOBAL_UNIQUE` | `False` di `netbox` dan `netbox-worker` (diset lewat environment override, keputusan bagian 11 no. 2) |

`docker compose exec netbox ... manage.py` mencetak `FutureWarning` bahwa
`LOGIN_REQUIRED` deprecated; ini berasal dari konfigurasi upstream netbox-docker.

Nama field API BGP session dan token v2 untuk `twin-ci`/`operator` dibuktikan
pada E2 (lihat README utama). Payload webhook nyata dibuktikan pada E6.
