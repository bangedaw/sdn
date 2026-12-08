# Pembagian Tugas Implementasi: NetBox-to-Containerlab CI

Tugas Besar SDN, Topic 23: *Automated NetBox-to-Containerlab Continuous Integration Pipeline for Routing Validation*

| Nama | Fokus utama |
|---|---|
| **edo** | Sisi NetBox: instalasi, data model, fetcher, write-back, webhook ingress (FastAPI) |
| **ponso** | Sisi lab: golden lab manual, renderer (Jinja2), lab manager (Containerlab), orchestrator, baseline Ansible |
| **manu** | Sisi validasi: probe FRR, test suite, convergence, metrik (psutil), skenario eksperimen, baseline manual, analisis |

Dokumen ini adalah usulan. **Status setup Fase 0: draf untuk review edo, ponso, dan manu; belum disetujui atau dibekukan tim.** Bagian berlabel **Pelengkap Fase 0** adalah usulan setup yang menggantikan rincian lama yang disebut eksplisit; ketentuan lain tetap berasal dari dokumen awal. Semua nilai yang ditandai **(usulan)** boleh diubah saat Fase 0, asalkan kontraknya ikut diperbarui.

---

Schema implementasi saat ini **1.2** (pelengkap P5, bagian 12.12); kontrak tetap
memerlukan review ketiga anggota sebelum merge. Catatan schema 1.1 pada riwayat
Fase 0 menunjukkan versi sebelumnya, bukan dukungan pembacaan dua versi.

## Daftar Isi

1. [Prinsip pembagian](#1-prinsip-pembagian)
2. [Stack teknologi](#2-stack-teknologi)
3. [Arsitektur singkat dan alur pipeline](#3-arsitektur-singkat-dan-alur-pipeline)
4. [Struktur repository](#4-struktur-repository)
5. [Kontrak](#5-kontrak)
6. [Desain class](#6-desain-class)
7. [Pembagian tugas per orang](#7-pembagian-tugas-per-orang)
8. [Graf dependensi](#8-graf-dependensi)
9. [Jadwal paralel per fase](#9-jadwal-paralel-per-fase)
10. [Aturan kerja tim](#10-aturan-kerja-tim)
11. [Hal yang masih perlu diputuskan](#11-hal-yang-masih-perlu-diputuskan)
12. [Pelengkap Fase 0 dan keputusan implementasi awal](#12-pelengkap-fase-0--draf-untuk-review)

---

## 1. Prinsip pembagian

Supaya tiga orang bisa bekerja bersamaan tanpa saling menunggu, proyek dipecah berdasarkan **tiga sisi pipeline**, lalu dihubungkan oleh **kontrak** yang disepakati di awal.

- **Kontrak dulu, kode kemudian.** Fase 0 (sekitar 2 hari) dipakai bersama untuk membekukan model data perantara (IR), format laporan, format metrik, dan interface antar-komponen.
- **Golden topology sebagai titik temu.** Satu topologi contoh (4 router) dipakai semua orang. Ada versi JSON (`golden_ir.json`) dan versi lab manual (`golden_lab/`). Dengan ini, ponso dan manu tidak perlu menunggu NetBox selesai.
- **Interface berbentuk `Protocol`.** Setiap komponen bisa diganti dengan *fake* saat unit test, sehingga orchestrator bisa ditulis sebelum komponen aslinya jadi.
- **Integrasi hanya sekali di akhir fase pembangunan**, dikerjakan bersama.

---

## 2. Stack teknologi

Dokumen awal menyatakan versi dicek per 30 November 2026. Hasil verifikasi setup dan keterbatasannya dicatat pada bagian 12; ini bukan bukti instalasi. Kunci versi yang benar-benar terpasang saat Fase 0 dan catat di `README.md`.

### 2.1 Infrastruktur

| Komponen | Pilihan | Versi | Catatan |
|---|---|---|---|
| OS (edo) | Arch Linux, native | - | Docker dan Containerlab langsung di host |
| OS (ponso, manu) | Windows + WSL2 | WSL 2.4.4 atau lebih baru | Pilihan A: distro **wsl-containerlab** dari srl-labs (sudah berisi Containerlab). Pilihan B: Ubuntu 22.04 di WSL2 lalu pasang Docker Engine dan Containerlab sendiri. Jangan pakai integrasi Docker Desktop untuk distro ini |
| Container runtime | Docker Engine + Docker Compose v2 | terbaru saat setup | |
| NetBox | NetBox Community via **netbox-docker** | NetBox **4.6.x**, netbox-docker **5.0.2** | Sudah termasuk PostgreSQL, Redis, dan worker |
| Plugin BGP | **netbox-bgp** | **0.19.0** (untuk NetBox 4.6.x) | Menyediakan objek BGP session di NetBox |
| Lab | **Containerlab** | kunci saat setup (rilis terbaru yang ditemukan: 0.79, Agustus 2026) | Butuh hak root atau grup yang diizinkan, ikuti panduan instalasi |
| Router virtual | **FRRouting**, image `quay.io/frrouting/frr` | **10.7.1** (usulan, cek tag tersedia) | Node `kind: linux` |

**Kenapa NetBox 4.6, bukan 4.7?** Ketiga komponen yang kita butuhkan sudah terkonfirmasi kompatibel di 4.6: netbox-docker 5.0.2, netbox-bgp 0.19.0, dan pynetbox 7.8.0. Pada verifikasi setup, tabel pynetbox sudah mencantumkan NetBox 4.7 dengan pynetbox 7.9.0; matriks netbox-bgp yang diperiksa masih membatasi 0.19.0 ke NetBox 4.6.x. Karena itu rencana tetap 4.6. Kalau kalian ingin 4.7, cek dulu tabel tersebut.

### 2.2 Aplikasi (Python)

| Kebutuhan | Library | Dipakai oleh |
|---|---|---|
| Bahasa | Python 3.12 | semua |
| Package manager | `uv` (dengan `uv.lock`) | semua |
| Web service dan webhook | FastAPI + Uvicorn | edo |
| Model data dan validasi | Pydantic v2, pydantic-settings | semua |
| Client NetBox | pynetbox 7.8.0 (mendukung token v2 sejak 7.6.0) | edo, manu |
| Template | Jinja2 | ponso |
| YAML | PyYAML | ponso, manu |
| Pengukuran resource | psutil | manu |
| Test | pytest, httpx (untuk `TestClient` FastAPI) | semua |
| Linting | ruff | semua |
| Baseline Ansible | ansible-core + koleksi `community.docker` | ponso |
| Analisis | pandas, matplotlib, Jupyter | manu |
| CI kode | GitHub Actions (ruff + unit test) | edo setup |

**Kenapa tidak memakai pyATS?** Dokumen sumber menyebut "pytest / pyATS". FRR sudah bisa mengeluarkan output dalam format JSON (`show bgp summary json`, `show ip route json`), jadi parser tambahan dari pyATS tidak diperlukan. Memakai pytest saja membuat stack lebih ringan. Ini usulan, boleh dibahas lagi.

### 2.3 Catatan teknis penting

- **Token API.** Sejak NetBox 4.5, token default adalah v2 dengan header `Authorization: Bearer nbt_<key>.<token>`. Token v1 (`Authorization: Token <token>`) sudah deprecated dan akan dihapus di NetBox 5.0. Gunakan v2.
- **Webhook di NetBox 4.x** dipicu lewat **Event Rule**. Kalau webhook diberi secret, NetBox menambahkan header `X-Hook-Signature` berisi HMAC SHA-512 (hex) dari body request.
- **IP duplikat.** Secara default NetBox menolak IP duplikat di tabel global (`ENFORCE_GLOBAL_UNIQUE = True`). Agar skenario "IP duplikat" bisa dibuat, parameter ini perlu diubah menjadi `False` lewat dynamic configuration. Ini perlu diputuskan tim (lihat bagian 11).
- **FRR dan eBGP.** FRR versi baru secara default tidak menukar route eBGP tanpa policy (`bgp ebgp-requires-policy`). Template harus menulis `no bgp ebgp-requires-policy`, atau memakai route-map. Kalau lupa, BGP akan Established tetapi tidak ada prefix yang diterima.
- **File konfigurasi FRR.** Dokumen sumber menyebut `vtysh.conf`, tetapi konfigurasi routing FRR sebenarnya ada di `frr.conf`. Renderer menghasilkan tiga file per node: `frr.conf` (konfigurasi routing dan IP), `daemons` (mengaktifkan `bgpd`), dan `vtysh.conf`.
- **Webhook dari container ke host.** NetBox berjalan di container, sedangkan FastAPI berjalan di host. Tambahkan `extra_hosts: ["host.docker.internal:host-gateway"]` pada service `netbox-worker` di `docker-compose.override.yml`, lalu pakai URL `http://host.docker.internal:8001/webhook/netbox`.

---

## 3. Arsitektur singkat dan alur pipeline

```mermaid
flowchart LR
    U[Operator mengubah data] --> NB[(NetBox 4.6<br/>+ netbox-bgp)]
    NB -- Event Rule: webhook --> API[FastAPI ingress<br/>edo]
    API --> Q[JobQueue<br/>debounce, 1 worker]
    Q --> O[Pipeline Orchestrator<br/>ponso]
    O -- 1. fetch --> F[TopologyFetcher<br/>edo]
    F -- REST API --> NB
    O -- 2. render --> R[LabRenderer<br/>ponso]
    O -- 3. deploy --> L[ContainerlabManager<br/>ponso]
    L --> T[(Virtual twin<br/>3 sampai 6 node FRR)]
    O -- 4. tunggu konvergensi<br/>5. jalankan tes --> V[ConvergenceWaiter + ValidationRunner<br/>manu]
    V -- docker exec vtysh --> T
    O -- 6. lapor --> RP[NetBoxReporter<br/>edo]
    RP --> NB
    O -- 7. teardown --> L
    S[ResourceSampler psutil<br/>manu] -. sepanjang run .- O
```

Urutan tahap dan nama stage yang dipakai di pengukuran (lihat kontrak C8):

| No | Stage | Isi |
|---|---|---|
| 0 | `queue_wait` | Dari event diterima sampai job mulai diproses |
| 1 | `api_fetch` | Ambil data NetBox dan susun IR (= "API parse" di dokumen sumber) |
| 2 | `render` | Hasilkan `topology.clab.yml` dan konfigurasi FRR |
| 3 | `lab_deploy` | `containerlab deploy` sampai semua container berjalan (= "lab spin-up") |
| 4 | `bgp_convergence` | Tunggu semua sesi BGP yang diharapkan Established, atau timeout |
| 5 | `test_exec` | Jalankan semua check |
| 6 | `report` | Tulis hasil ke NetBox |
| 7 | `teardown` | `containerlab destroy` |

**Time to validation** = waktu dari `timestamp` event NetBox sampai stage `report` selesai. Teardown diukur terpisah karena terjadi setelah hasil dilaporkan.

---

## 4. Struktur repository

```
twinci/
├── pyproject.toml            # uv, ruff, pytest config
├── uv.lock
├── README.md                 # cara setup per OS, versi yang dikunci
├── .env.example              # kontrak C10
├── .github/workflows/ci.yml  # ruff + pytest tests/unit
├── deploy/
│   └── netbox/               # override netbox-docker + plugin (edo)
│       ├── docker-compose.override.yml
│       ├── Dockerfile-Plugins
│       ├── plugin_requirements.txt
│       └── configuration/plugins.py
├── src/twinci/
│   ├── config.py             # Settings (C10)
│   ├── errors.py             # hierarki exception (C11)
│   ├── interfaces.py         # Protocol antar-komponen (C3)
│   ├── models/
│   │   ├── ir.py             # Topology IR (C2)      [Fase 0, semua]
│   │   ├── lab.py            # LabBundle, LabHandle (C4)
│   │   ├── probe.py          # BgpPeerState, RouteEntry, PingResult (C5)
│   │   ├── report.py         # CheckResult, ValidationReport, PipelineRun (C6)
│   │   ├── events.py         # NetBoxEvent (C7)
│   │   └── metrics.py        # StageTiming, ResourceSample (C8)
│   ├── netbox/               # edo
│   │   ├── client.py
│   │   ├── fetcher.py
│   │   ├── reporter.py
│   │   └── bootstrap.py      # buat custom field, tag, user, event rule
│   ├── api/                  # edo
│   │   ├── app.py
│   │   └── queue.py
│   ├── synth/                # ponso
│   │   ├── renderer.py
│   │   ├── naming.py
│   │   └── templates/{topology.clab.yml.j2, frr.conf.j2, daemons.j2, vtysh.conf.j2}
│   ├── lab/                  # ponso
│   │   └── containerlab.py
│   ├── pipeline/             # ponso
│   │   ├── orchestrator.py
│   │   └── timing.py
│   ├── validation/           # manu
│   │   ├── probe.py
│   │   ├── convergence.py
│   │   ├── checks.py
│   │   └── runner.py
│   └── metrics/              # manu
│       ├── sampler.py
│       └── writer.py
├── scripts/
│   ├── seed_netbox.py        # isi golden topology (edo)
│   └── reset_netbox.py       # kembalikan ke golden state (edo)
├── fixtures/
│   ├── golden_topology.md    # gambar + tabel IP/ASN (Fase 0)
│   ├── golden_ir.json        # IR golden (Fase 0)
│   ├── golden_lab/           # lab manual (ponso, P1)
│   ├── netbox_api/           # rekaman respons API (edo, E2)
│   ├── frr_outputs/          # rekaman output vtysh JSON (manu, M1)
│   └── webhook_payloads/     # contoh payload webhook (edo, E5)
├── tests/
│   ├── unit/                 # tanpa NetBox dan tanpa lab, jalan di GitHub Actions
│   └── twin/                 # pytest terhadap lab yang sedang berjalan
├── experiments/              # manu (+ ponso untuk baseline Ansible)
│   ├── scenarios/CR01.yaml ... CR20.yaml
│   ├── runner.py
│   ├── baselines/ansible/
│   ├── baselines/manual_runbook.md
│   └── analysis.ipynb
└── runs/                     # hasil run, di .gitignore
```

---

## 5. Kontrak

Kontrak adalah kesepakatan bentuk data dan perilaku di antara komponen. Perubahan kontrak setelah Fase 0 harus disetujui **ketiga anggota** (lihat bagian 10).

### C1. Konvensi data di NetBox

Fetcher hanya bisa bekerja kalau data di NetBox mengikuti aturan berikut.

| Hal | Aturan |
|---|---|
| Cakupan twin | Device dengan tag `twin` dan status `active` |
| Role dan platform | Role `router`, platform slug `frr` |
| Nama device | Huruf kecil, angka, tanda hubung. Dipakai langsung sebagai nama node Containerlab |
| Nama interface data | `eth1`, `eth2`, ..., `ethN`. **`eth0` tidak boleh dipakai** (milik jaringan manajemen Containerlab) |
| Loopback | Interface bernama `lo`, tipe virtual, satu IP `/32`. IP ini juga menjadi router-id |
| IP link | `/31` per link point-to-point **(usulan)** |
| Cable | Hanya antar-interface `ethN` milik dua device dalam cakupan twin |
| BGP session | Objek netbox-bgp, satu objek per sisi (satu link = dua objek). `local_as` semua sesi milik satu device harus sama |
| Custom field `twin_default_originate` | Boolean di `dcim.device`. `true` berarti router ini mengirim default route ke semua tetangga BGP-nya |
| Custom field `twin_validation` | Selection di `dcim.device`: `pending`, `verified`, `failed`, `error`. Ditulis oleh pipeline |
| Custom field `twin_last_run` | Text di `dcim.device`, berisi `run_id` terakhir. Ditulis oleh pipeline |
| User `twin-ci` | Akun milik pipeline. Semua tulisan pipeline dan `reset_netbox.py` memakai token user ini |
| User `operator` | Akun untuk perubahan manual dan skenario eksperimen |

Hasil E2 (netbox-bgp 0.19.0 pada NetBox 4.6.10): endpoint REST `/api/plugins/bgp/session/` (pynetbox `plugins.bgp.session`), object type `netbox_bgp.bgpsession`. Field yang dipakai: `name`, `device` (FK device), `site`, `status` (`active`, `offline`, `planned`, `failed`), `local_address` dan `remote_address` (FK `ipam.ipaddress`, jadi IP kedua sisi wajib ada sebagai objek), `local_as` dan `remote_as` (FK `ipam.asn` dengan RIR `twinci-private`). Filter yang tersedia antara lain `device_id`, `local_address_id`, `remote_address_id`, `local_as_id`, `remote_as_id`. Rekaman respons ada di `fixtures/netbox_api/`.

**Golden topology (usulan):**

| Device | Site | ASN | Loopback | `twin_default_originate` |
|---|---|---|---|---|
| r1 | bdg | 65001 | 10.255.0.1/32 | true |
| r2 | jkt | 65002 | 10.255.0.2/32 | false |
| r3 | sby | 65003 | 10.255.0.3/32 | false |
| r4 | bdg | 65004 | 10.255.0.4/32 | false |

| Link | Sisi A | IP A | Sisi B | IP B |
|---|---|---|---|---|
| L1 | r1:eth1 | 10.0.12.0/31 | r2:eth1 | 10.0.12.1/31 |
| L2 | r2:eth2 | 10.0.23.0/31 | r3:eth1 | 10.0.23.1/31 |
| L3 | r3:eth2 | 10.0.34.0/31 | r4:eth1 | 10.0.34.1/31 |
| L4 | r4:eth2 | 10.0.14.1/31 | r1:eth2 | 10.0.14.0/31 |

Topologi berbentuk ring, semua eBGP, 8 objek BGP session.

### C2. Topology IR (model data perantara)

IR adalah bentuk data netral yang dihasilkan fetcher dan dipakai renderer, check, dan skenario. Ini kontrak paling penting karena menjadi titik temu ketiga orang.

```python
# src/twinci/models/ir.py
"""C2: structural validation without hiding routing faults under test."""

from ipaddress import IPv4Address, IPv4Interface
from typing import Self

from pydantic import AwareDatetime, Field, model_validator

from twinci.models.base import ASN, SCHEMA_VERSION, InterfaceName, Model, NodeName, SchemaVersion


class Interface(Model):
    name: InterfaceName
    ipv4: IPv4Interface | None = None


class Node(Model):
    name: NodeName
    site: str = Field(min_length=1)
    asn: ASN
    loopback: IPv4Interface
    default_originate: bool = False
    interfaces: list[Interface] = Field(default_factory=list)

    @property
    def router_id(self) -> IPv4Address:
        return self.loopback.ip

    def interface(self, name: str) -> Interface:
        for interface in self.interfaces:
            if interface.name == name:
                return interface
        raise KeyError(f"{self.name}:{name}")

    @model_validator(mode="after")
    def structure(self) -> Self:
        names = [i.name for i in self.interfaces]
        if len(names) != len(set(names)):
            raise ValueError("duplicate interface name")
        if self.loopback.network.prefixlen != 32:
            raise ValueError("loopback must be /32")
        if "lo" not in names or self.interface("lo").ipv4 != self.loopback:
            raise ValueError("lo must match node.loopback")
        self.interfaces.sort(key=lambda i: i.name)
        return self


class Endpoint(Model):
    node: NodeName
    interface: InterfaceName

    @property
    def key(self) -> tuple[str, str]:
        return self.node, self.interface


class Link(Model):
    a: Endpoint
    b: Endpoint

    @model_validator(mode="after")
    def canonical_endpoints(self) -> Self:
        if self.b.key < self.a.key:
            self.a, self.b = self.b, self.a
        return self


class BgpSession(Model):
    name: str = Field(min_length=1)
    node: NodeName
    local_ip: IPv4Address
    local_asn: ASN
    remote_ip: IPv4Address
    remote_asn: ASN
    remote_node: NodeName | None = None


class Topology(Model):
    schema_version: SchemaVersion = SCHEMA_VERSION
    scope_tag: str = "twin"
    fetched_at: AwareDatetime
    nodes: list[Node] = Field(min_length=1)
    links: list[Link] = Field(default_factory=list)
    bgp_sessions: list[BgpSession] = Field(default_factory=list)

    def node(self, name: str) -> Node:
        for node in self.nodes:
            if node.name == name:
                return node
        raise KeyError(name)

    def sessions_of(self, node: str) -> list[BgpSession]:
        return [session for session in self.bgp_sessions if session.node == node]

    @model_validator(mode="after")
    def structure_and_order(self) -> Self:
        nodes = {n.name: n for n in self.nodes}
        if len(nodes) != len(self.nodes):
            raise ValueError("duplicate node name")
        used: set[tuple[str, str]] = set()
        for link in self.links:
            if link.a.node == link.b.node:
                raise ValueError("cable must connect different nodes")
            for endpoint in (link.a, link.b):
                if endpoint.node not in nodes:
                    raise ValueError("link references missing node")
                if endpoint.interface == "lo" or endpoint.interface not in {
                    i.name for i in nodes[endpoint.node].interfaces
                }:
                    raise ValueError("link references missing or loopback interface")
                if endpoint.key in used:
                    raise ValueError("interface belongs to more than one cable")
                used.add(endpoint.key)
        names = [s.name for s in self.bgp_sessions]
        if len(names) != len(set(names)):
            raise ValueError("duplicate session name")
        for session in self.bgp_sessions:
            if session.node not in nodes or (
                session.remote_node is not None and session.remote_node not in nodes
            ):
                raise ValueError("session references missing node")
            if session.local_asn != nodes[session.node].asn:
                raise ValueError("local_asn must match owner ASN")
        # Do not reject duplicate addresses, wrong remote ASN or missing peers:
        # these are routing faults that the twin must be able to observe.
        self.nodes.sort(key=lambda n: n.name)
        self.links.sort(key=lambda link: (link.a.key, link.b.key))
        self.bgp_sessions.sort(key=lambda s: (s.node, s.name))
        return self
```

Aturan IR:

- **Pelengkap Fase 0:** urutan kanonik nodes = `name`, interfaces = `name` leksikografis (eth10 sebelum eth2), sessions = `(node, name)`. Endpoint link dinormalisasi agar `(node, interface)` A <= B, lalu links diurutkan berdasarkan `(a.key, b.key)`. Nama node, interface per node, dan sesi harus unik; satu interface hanya punya satu cable. Model menormalkan urutan, bukan memperbaiki konfigurasi routing.
- IR **tidak** memperbaiki atau menolak kesalahan logis seperti IP duplikat atau ASN salah. Kesalahan seperti itu harus lolos ke twin, karena justru itulah yang diuji.
- IR **menolak** data yang melanggar aturan struktur C1 (misalnya interface bernama `GigabitEthernet0/1`, atau `local_as` tidak konsisten). **Pelengkap Fase 0:** model langsung melempar `pydantic.ValidationError`; fetcher/loader wajib membungkusnya sebagai `DataContractError` dan run berakhir dengan verdict `ERROR`.
- `fixtures/golden_ir.json` adalah hasil serialisasi `Topology` untuk golden topology dan dibuat saat Fase 0.

### C3. Interface antar-komponen

Semua komponen diakses orchestrator lewat `Protocol`. Setiap pemilik tugas wajib menyediakan implementasi asli, sedangkan orchestrator dan unit test boleh memakai fake.

```python
# src/twinci/interfaces.py
"""C3: synchronous component boundaries; no implementations or service startup."""

from collections.abc import Sequence
from ipaddress import IPv4Address
from pathlib import Path
from typing import Protocol

from twinci.models.expectations import ValidationExpectations
from twinci.models.ir import Topology
from twinci.models.lab import LabBundle, LabHandle
from twinci.models.metrics import ResourceSample, Stage
from twinci.models.probe import BgpPeerState, PingResult, RouteEntry
from twinci.models.report import (
    CheckResult,
    ConvergenceResult,
    PipelineRun,
    ReportingOutcome,
    ValidationReport,
)


class TopologySource(Protocol):
    def fetch(self) -> Topology: ...


class LabRenderer(Protocol):
    def render(self, topo: Topology, out_dir: Path, lab_name: str) -> LabBundle: ...


class LabManager(Protocol):
    def deploy(self, bundle: LabBundle) -> LabHandle: ...
    def destroy(self, target: LabHandle | LabBundle) -> None: ...
    def cleanup_stale(self, prefix: str = "twin-") -> list[str]: ...


class RouterProbe(Protocol):
    def bgp_peers(self, node: str) -> list[BgpPeerState]: ...
    def routes(self, node: str) -> list[RouteEntry]: ...
    def ping(
        self,
        node: str,
        dst: IPv4Address,
        src: IPv4Address | None = None,
        count: int = 3,
    ) -> PingResult: ...


class ProbeFactory(Protocol):
    def __call__(self, handle: LabHandle) -> RouterProbe: ...


class Validator(Protocol):
    def wait_converged(
        self,
        topo: Topology,
        probe: RouterProbe,
        timeout_s: float,
    ) -> ConvergenceResult: ...
    def validate(
        self,
        topo: Topology,
        probe: RouterProbe,
        convergence: ConvergenceResult,
        expectations: ValidationExpectations,
    ) -> ValidationReport: ...


class Check(Protocol):
    @property
    def check_id(self) -> str: ...
    def run(
        self,
        topo: Topology,
        probe: RouterProbe,
        expectations: ValidationExpectations,
    ) -> list[CheckResult]: ...


class ResultReporter(Protocol):
    def report(self, run: PipelineRun) -> ReportingOutcome: ...


class ActiveStageSource(Protocol):
    @property
    def current_stage(self) -> Stage | None: ...


class ResourceSampler(Protocol):
    def start(self, run_id: str, timer: ActiveStageSource) -> None: ...
    def stop(self) -> list[ResourceSample]: ...


class MetricsWriter(Protocol):
    def write_timings(self, run: PipelineRun) -> None: ...
    def write_samples(self, samples: Sequence[ResourceSample]) -> None: ...
    def write_result(self, run: PipelineRun, samples: Sequence[ResourceSample]) -> None: ...
```

### C4. Lab bundle (keluaran renderer, masukan lab manager)

```python
# src/twinci/models/lab.py
from pathlib import Path

from pydantic import AwareDatetime, Field

from twinci.models.base import Model


class LabBundle(Model):
    lab_name: str = Field(pattern=r"^twin-[a-z0-9-]+$")
    root_dir: Path
    topology_file: Path
    node_dirs: dict[str, Path] = Field(default_factory=dict)


class LabHandle(Model):
    lab_name: str = Field(pattern=r"^twin-[a-z0-9-]+$")
    topology_file: Path
    containers: dict[str, str] = Field(default_factory=dict)
    deployed_at: AwareDatetime
```

Struktur file yang dihasilkan renderer:

```
runs/<run_id>/lab/
├── topology.clab.yml
└── configs/
    └── r1/
        ├── frr.conf       # interface + IP, router bgp, neighbor, network loopback
        ├── daemons        # bgpd=yes, zebra=yes
        └── vtysh.conf     # service integrated-vtysh-config
```

Aturan `topology.clab.yml`:

- `name` = `lab_name`.
- Setiap node: `kind: linux`, `image` dari setting `FRR_IMAGE`, dan `binds` ketiga file ke `/etc/frr/`.
- `links` berisi `endpoints: ["rX:ethN", "rY:ethM"]` sesuai `Topology.links`, diurutkan.
- IP interface dipasang oleh FRR (zebra) lewat `frr.conf`, bukan lewat `exec`.
- Nama container **tidak boleh ditebak**. `LabManager.deploy` mengambilnya dari `containerlab inspect --format json`.

Renderer dianggap benar jika `render(golden_ir)` menghasilkan file yang sama dengan `fixtures/golden_lab/` (kecuali `name`).

**Pelengkap implementasi P2 (draf review):** perbandingan YAML dilakukan secara
struktural dengan normalisasi terbatas pada name, image shell menjadi literal
settings, serta label penanda fixture menjadi sumber rendered. Semua field
wiring/sysctl/bind tetap dibandingkan; konfigurasi FRR/daemon/vtysh harus identik
byte per byte. Kandidat manual dilengkapi update-source eksplisit dari local_ip
sesi (lihat 12.10); belum dianggap acuan yang terbukti berjalan sampai P1 lulus.

### C5. Hasil probe

```python
# src/twinci/models/probe.py
from ipaddress import IPv4Address, IPv4Network
from typing import Self

from pydantic import Field, model_validator

from twinci.models.base import ASN, Model


class BgpPeerState(Model):
    peer_ip: IPv4Address
    remote_asn: ASN | None = None
    state: str
    prefixes_received: int | None = Field(default=None, ge=0)


class RouteEntry(Model):
    prefix: IPv4Network
    protocol: str
    selected: bool


class PingResult(Model):
    src_node: str
    dst: IPv4Address
    sent: int = Field(ge=0)
    received: int = Field(ge=0)

    @model_validator(mode="after")
    def packet_counts(self) -> Self:
        if self.received > self.sent:
            raise ValueError("received cannot exceed sent")
        return self

    @property
    def loss_pct(self) -> float:
        return 100.0 * (self.sent - self.received) / self.sent if self.sent else 100.0
```

Perintah yang dipakai `FrrProbe` (via `docker exec <container> ...`):

| Method | Perintah |
|---|---|
| `bgp_peers` | `vtysh -c "show bgp summary json"` |
| `routes` | `vtysh -c "show ip route json"` |
| `ping` | `ping -c <count> -I <src> <dst>` |

Struktur JSON keluaran FRR harus dicek dari output nyata. Contoh output disimpan di `fixtures/frr_outputs/` (tugas M1) dan parser diuji terhadap file itu.

### C6. Check, laporan validasi, dan run

**Check yang wajib ada** (sesuai dokumen sumber):

| ID check | Lulus jika |
|---|---|
| `bgp_established` | Setiap `BgpSession` di IR punya peer dengan state `Established` di node pemiliknya |
| `expected_prefixes` | Setiap node punya route BGP ke loopback semua node lain |
| `default_route` | **Pelengkap Fase 0:** jika `expectations.require_default_route`, harus ada originator dan seluruh non-originator saat ini punya route BGP selected `0.0.0.0/0`. Tanpa originator, semua node tetap diperiksa dan check gagal; tidak boleh skip (CR16). |
| `reachability` | Ping dari loopback setiap node ke loopback node lain di **site berbeda**, packet loss 0% |

```python
# src/twinci/models/report.py
from enum import StrEnum
from typing import Self

from pydantic import AwareDatetime, Field, model_validator

from twinci.models.base import Model, NonNegative
from twinci.models.jobs import PipelineJob
from twinci.models.metrics import StageTiming


class Status(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    ERROR = "ERROR"


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"


class ReportingStatus(StrEnum):
    NOT_ATTEMPTED = "not_attempted"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"


class CleanupStatus(StrEnum):
    NOT_NEEDED = "not_needed"
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    RETAINED = "retained"
    FAILED = "failed"


class CheckResult(Model):
    check_id: str
    node: str
    target: str
    status: Status
    detail: str = ""


class ConvergenceResult(Model):
    converged: bool
    duration_s: NonNegative
    timed_out: bool

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.converged and self.timed_out:
            raise ValueError("converged and timed_out cannot both be true")
        return self


class ValidationReport(Model):
    verdict: Status
    checks: list[CheckResult] = Field(default_factory=list)
    convergence: ConvergenceResult | None  # Required, null if not reached.
    error_detail: str | None = None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.verdict == Status.ERROR:
            if not self.error_detail:
                raise ValueError("ERROR requires error_detail")
        else:
            if not self.checks or self.convergence is None or self.error_detail is not None:
                raise ValueError("PASS/FAIL requires checks, convergence and no pipeline error")
            expected = (
                Status.FAIL if any(c.status == Status.FAIL for c in self.checks) else Status.PASS
            )
            if any(c.status == Status.ERROR for c in self.checks) or expected != self.verdict:
                raise ValueError("verdict inconsistent with checks")
        return self

    @classmethod
    def error(
        cls,
        detail: str,
        *,
        convergence: ConvergenceResult | None = None,
        checks: list[CheckResult] | None = None,
    ) -> Self:
        return cls(
            verdict=Status.ERROR,
            checks=checks if checks is not None else [],
            convergence=convergence,
            error_detail=detail,
        )


class ReportingOutcome(Model):
    status: ReportingStatus = ReportingStatus.NOT_ATTEMPTED
    skipped_targets: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


class PipelineRun(PipelineJob):
    status: RunStatus = RunStatus.QUEUED
    started_at: AwareDatetime | None = None
    finished_at: AwareDatetime | None = None
    report: ValidationReport | None = None
    timings: list[StageTiming] = Field(default_factory=list)
    time_to_validation_s: NonNegative | None = None
    error: str | None = None
    reporting: ReportingOutcome = Field(default_factory=ReportingOutcome)
    cleanup_status: CleanupStatus = CleanupStatus.NOT_NEEDED
    cleanup_error: str | None = None
    metrics_error: str | None = None

    def should_retain_lab(self, keep_lab_on_fail: bool) -> bool:
        """Reporting and cleanup failures do not alter the validation verdict."""
        if not keep_lab_on_fail:
            return False
        if self.report is not None:
            return self.report.verdict in (Status.FAIL, Status.ERROR)
        return self.error is not None
```

Aturan verdict:

- `PASS`: semua check lulus.
- `FAIL`: setidaknya satu check gagal. Ini artinya **kesalahan berhasil ditangkap**.
- `ERROR`: pipeline sendiri gagal (NetBox tidak bisa diakses, deploy gagal, `DataContractError`). Di analisis, `ERROR` dihitung terpisah dari `FAIL`.

Konvergensi yang timeout **tidak** menghentikan pipeline. Check tetap dijalankan dan biasanya `bgp_established` akan gagal.

### C7. Webhook ingress dan API service

**Event Rule di NetBox (dibuat oleh `bootstrap.py`):**

| Field | Nilai |
|---|---|
| Object types | `dcim.device`, `dcim.interface`, `dcim.cable`, `ipam.ipaddress`, objek BGP session netbox-bgp |
| Events | created, updated, deleted |
| Action | Webhook `twin-ci` |
| URL | `http://host.docker.internal:8001/webhook/netbox` |
| Secret | nilai `WEBHOOK_SECRET` |

Jangan masukkan `extras.journalentry` ke object types, supaya laporan pipeline tidak memicu run baru.

Hasil E6 (NetBox 4.6.10): webhook dan Event Rule `twin-ci` dibuat idempoten oleh `bootstrap.py`. Object type Event Rule diambil dari `WEBHOOK_OBJECT_TYPES` ingress dengan event type `object_created`, `object_updated`, dan `object_deleted`. URL default `http://host.docker.internal:<API_PORT>/webhook/netbox` dapat diganti lewat `WEBHOOK_URL`. Payload nyata (signature valid) terekam di `fixtures/webhook_payloads/`; event `deleted` tetap membawa `data.id`.

**Payload yang dipakai** (subset dari payload default NetBox):

```python
# src/twinci/models/events.py
from typing import Literal

from pydantic import AwareDatetime, Field

from twinci.models.base import Model


class NetBoxEvent(Model):
    event: Literal["created", "updated", "deleted"]
    timestamp: AwareDatetime
    object_type: str
    object_id: int | None = Field(default=None, gt=0)
    user: str | None = None
    request_id: str | None = None
```

**Endpoint FastAPI:**

| Method dan path | Request | Response |
|---|---|---|
| `POST /webhook/netbox` | Body JSON payload NetBox, header `X-Hook-Signature` | `202 {"accepted": true, "run_id": "...", "coalesced": false}` |
| | Signature salah | `401` |
| | User = `CI_USERNAME` | `200 {"accepted": false, "reason": "ignored_user"}` |
| | Object type di luar daftar | `200 {"accepted": false, "reason": "out_of_scope"}` |
| `POST /runs` | `{"reason": "manual"}` | `202 {"run_id": "..."}` |
| `GET /runs?triggered_after=<ISO8601>` | - | `200 [PipelineRun ringkas, ...]` |
| `GET /runs/{run_id}` | - | `200 PipelineRun` atau `404` |
| `GET /health` | - | `200 {"status": "ok", "queue_depth": 0}` |

Aturan perilaku:

- Endpoint webhook **harus membalas cepat** (target di bawah 1 detik). Pekerjaan berat dilakukan worker, bukan di dalam request.
- **Debounce:** event yang datang dalam `DEBOUNCE_S` detik digabung ke job yang sama selama job belum mulai. Satu perubahan sering menyentuh beberapa objek (misalnya IP di dua sisi link), dan semuanya harus dites sebagai satu kesatuan.
- **Satu worker saja.** Hanya satu twin yang boleh berjalan dalam satu waktu, supaya pengukuran resource tidak bercampur.
- **Anti-loop:** event dari user `twin-ci` selalu diabaikan.

### C8. Metrik (format file)

Semua file ditulis ke `runs/metrics/` dalam format CSV.

`stage_timings.csv`

| Kolom | Tipe | Contoh |
|---|---|---|
| run_id | str | 20261201T101500Z-3f2a9c1b |
| scenario_id | str | CR07 (kosong jika bukan eksperimen) |
| repetition | int | 3 |
| mode | str | `pipeline`, `baseline_ansible`, `baseline_manual` |
| stage | str | stage pipeline bagian 3; khusus mode baseline_ansible: api_fetch, render, config_apply (12.12) |
| started_at | ISO8601 | |
| duration_s | float | 12.48 |

`resource_samples.csv` (interval `SAMPLER_INTERVAL_S`)

| Kolom | Tipe |
|---|---|
| run_id | str |
| ts | ISO8601 |
| stage | str (stage yang sedang berjalan saat sampel diambil) |
| cpu_percent | float (seluruh host) |
| mem_used_mb | float |
| mem_percent | float |

`results.csv` (satu baris per run)

| Kolom | Tipe |
|---|---|
| run_id, scenario_id, repetition, mode | |
| expected_verdict | PASS / FAIL |
| actual_verdict | PASS / FAIL / ERROR |
| time_to_validation_s | float |
| teardown_s | float |
| cpu_peak, cpu_mean | float |
| mem_peak_mb, mem_mean_mb | float |

### C9. Format skenario eksperimen

```yaml
# experiments/scenarios/CR07.yaml
id: CR07
title: Remote AS sesi r1 ke r2 salah
faulty: true
fault_class: wrong_asn            # duplicate_ip | wrong_asn | no_default_route | none
expected_verdict: FAIL
changes:                          # dijalankan berurutan memakai token operator
  - op: update                    # create | update | delete
    endpoint: plugins.bgp.session # path pynetbox, terverifikasi E2
    lookup: {name: r1-r2}
    data:
      remote_as: {$ref: {endpoint: ipam.asns, lookup: {asn: 65099}}}
```

Aturan:

- `$ref` di-resolve menjadi `id` oleh runner sebelum dikirim.
- Setiap run dimulai dari golden state: runner memanggil `reset_netbox.py` (memakai token `twin-ci`, jadi tidak memicu pipeline), lalu menerapkan `changes` dengan token `operator`.
- **Pelengkap Fase 0:** waktu hanya filter pencarian, bukan identitas hasil. Runner merekam request ID perubahan dari NetBox, mencocokkan `trigger[*].request_id`, kemudian mem-poll `GET /runs/{run_id}`. Harus cocok tepat satu run yang memuat seluruh request ID yang diharapkan dan tanpa request ID asing. Nol/multi run atau event tercampur adalah error korelasi eksperimen; jangan pilih hasil paling baru. Serialkan reset, perubahan dan penantian hasil hingga run done; jangan menjalankan operator lain selama eksperimen.

**Usulan 20 change request** (15 valid, 5 salah, sesuai dokumen sumber):

| ID | Perubahan | Salah? | Kelas |
|---|---|---|---|
| CR01 | Ubah deskripsi device r2 | tidak | none |
| CR02 | Ganti subnet L1 ke /31 lain (IP dua sisi + 2 sesi) | tidak | none |
| CR03 | Ganti subnet L3 | tidak | none |
| CR04 | Ganti loopback r3 | tidak | none |
| CR05 | Ganti ASN r4 secara konsisten (sesi r4 dan sesi tetangganya) | tidak | none |
| CR06 | Tambah link baru r1 ke r3 beserta IP dan 2 sesi | tidak | none |
| CR07 | Remote AS sesi r1 ke r2 salah | **ya** | wrong_asn |
| CR08 | Tambah router r5 (site jkt) terhubung ke r2 | tidak | none |
| CR09 | Pindahkan default originate dari r1 ke r3 | tidak | none |
| CR10 | IP r2:eth2 diganti sama dengan IP r1:eth1 | **ya** | duplicate_ip |
| CR11 | Hapus link L4 beserta sesinya (ring menjadi garis, masih terhubung) | tidak | none |
| CR12 | Ubah site r4 dari bdg ke sby | tidak | none |
| CR13 | Local AS sesi r3 tidak sama dengan ASN r3 | **ya** | wrong_asn |
| CR14 | Tambah router r5 dan r6 sekaligus (topologi 6 node) | tidak | none |
| CR15 | Ganti subnet L2 dan L4 dalam satu perubahan | tidak | none |
| CR16 | Matikan default originate di r1 | **ya** | no_default_route |
| CR17 | Ganti ASN r2 secara konsisten | tidak | none |
| CR18 | Loopback r4 diganti sama dengan loopback r2 | **ya** | duplicate_ip |
| CR19 | Ganti loopback r1 dan r2 | tidak | none |
| CR20 | Tambah link paralel r2 ke r3 dengan sesi kedua | tidak | none |

Catatan: CR13 bisa jadi ditolak oleh fetcher sebagai `DataContractError` karena `local_as` tidak konsisten (aturan C2). Tim perlu memutuskan apakah itu dihitung "tertangkap", atau CR13 diganti skenario lain. Tidak semua IP duplikat pasti terdeteksi oleh twin. Itu sendiri bisa menjadi temuan di laporan.

### C10. Konfigurasi (environment variable)

```dotenv
# .env.example
NETBOX_URL=http://localhost:8000          # sesuaikan port netbox-docker
NETBOX_TOKEN=                             # token v2 user twin-ci
NETBOX_OPERATOR_TOKEN=                    # token v2 user operator (eksperimen saja)
CI_USERNAME=twin-ci
WEBHOOK_SECRET=                       
API_PORT=8001                             # FastAPI, jangan bentrok dengan NetBox
TWIN_SCOPE_TAG=twin
FRR_IMAGE=                               # isi sesudah tag/digest terverifikasi P1
RUNS_DIR=./runs
DEBOUNCE_S=3
CONVERGENCE_TIMEOUT_S=90
PING_COUNT=3
SAMPLER_INTERVAL_S=0.5
KEEP_LAB_ON_FAIL=false                    # hanya pertahankan FAIL/ERROR
VALIDATION_EXPECTATIONS_FILE=./fixtures/golden_expectations.json
```

Catatan: NetBox (netbox-docker) biasanya memakai port 8000 di host, jadi FastAPI memakai 8001. Kalau port diubah, URL webhook di C7 ikut diubah.

### C11. Penanganan error

```python
# src/twinci/errors.py
"""C11: components translate external exceptions into these boundary errors."""


class TwinCIError(Exception):
    """Base component failure."""


class NetBoxUnavailableError(TwinCIError):
    """NetBox cannot be reached."""


class DataContractError(TwinCIError):
    """External input violates the structural contract."""


class RenderError(TwinCIError):
    """Lab files could not be generated."""


class LabError(TwinCIError):
    """Deploy, inspect, or cleanup failed, possibly after partial deployment."""


class ProbeError(TwinCIError):
    """Probe execution or parsing failed."""


class ReportingError(TwinCIError):
    """Write-back failed; the local validation verdict remains unchanged."""


class ConfigurationError(TwinCIError):
    """A component is missing required runtime configuration."""


class BaselineError(TwinCIError):
    """P5 target/preflight/Ansible application failed; no routing verdict is implied."""
```

**Pelengkap Fase 0:** error fetch/render/deploy/probe/validasi menghasilkan report ERROR yang lengkap. Error reporter, cleanup, atau writer dicatat terpisah dan tidak mengubah verdict yang sudah tersedia. Cleanup selalu dicoba melalui finally tersendiri sesuai algoritma bagian 6 dan aturan KEEP_LAB_ON_FAIL di bagian 12.

### C12. Write-back ke NetBox

| Hasil | `twin_validation` di semua device cakupan | Journal entry |
|---|---|---|
| PASS | `verified` | kind `success`, ringkasan check |
| FAIL | `failed` | kind `danger`, daftar check yang gagal |
| ERROR | `error` | kind `warning`, isi `error` |

- Journal entry dipasang pada setiap objek yang ada di `trigger`. Untuk run manual, dipasang pada device dalam cakupan.
- `twin_last_run` diisi `run_id`.
- Semua tulisan memakai token `twin-ci`, sehingga diabaikan oleh ingress (C7).

Hasil E4 (NetBox 4.6.10 + netbox-bgp 0.19.0): journal entry dapat dipasang pada kelima object type C7, termasuk `netbox_bgp.bgpsession`. Target trigger diresolusi dengan GET lebih dulu, sehingga objek terhapus (404) masuk `skipped_targets` dan tidak ditulis ulang. Bila tidak ada trigger tersisa, journal jatuh ke device cakupan yang masih ada (12.5). Custom field `ui_editable: no` tetap dapat ditulis lewat API.

---

## 6. Desain class

```mermaid
classDiagram
    direction LR

    class Settings {
        +netbox_url: str
        +netbox_token: str
        +webhook_secret: str
        +frr_image: str
        +debounce_s: float
        +convergence_timeout_s: float
        +runs_dir: Path
    }

    class NetBoxClient {
        -api: pynetbox.Api
        +devices(tag) list
        +interfaces(device_ids) list
        +ip_addresses(interface_ids) list
        +cables(device_ids) list
        +bgp_sessions(device_ids) list
        +set_custom_field(device_id, name, value)
        +add_journal(object_type, object_id, kind, text)
    }

    class NetBoxTopologyFetcher {
        -client: NetBoxClient
        -scope_tag: str
        +fetch() Topology
        -_build_nodes() list~Node~
        -_build_links() list~Link~
        -_build_sessions() list~BgpSession~
        -_check_contract(topo)
    }

    class NetBoxReporter {
        -client: NetBoxClient
        +report(run: PipelineRun) ReportingOutcome
    }

    class WebhookIngress {
        <<FastAPI app>>
        +post_webhook(request)
        +post_run(reason)
        +get_runs(triggered_after)
        +get_run(run_id)
        +health()
        -_verify_signature(body, header) bool
    }

    class JobQueue {
        -pending: PipelineJob
        -debounce_s: float
        +submit(event, context, expectations) str
        +submit_manual(reason, context, expectations) str
        +start_worker(pipeline)
        +get(run_id) PipelineRun
        +list(after) list~PipelineRun~
    }

    class PipelineOrchestrator {
        -source: TopologySource
        -renderer: LabRenderer
        -lab: LabManager
        -probe_factory: ProbeFactory
        -validator: Validator
        -reporter: ResultReporter
        -sampler: ResourceSampler
        -metrics: MetricsWriter
        +run(job: PipelineJob) PipelineRun
        +pending_cleanup: LabHandle | LabBundle | None
        +cleanup_pending_lab()
    }

    class StageTimer {
        +stage(name) contextmanager
        +timings() list~StageTiming~
        +record(timing: StageTiming)
        +current_stage: Stage | None
    }

    class JinjaLabRenderer {
        -env: jinja2.Environment
        -frr_image: str
        -naming: InterfaceNameMapper
        +render(topo, out_dir, lab_name) LabBundle
    }

    class InterfaceNameMapper {
        +to_clab(netbox_name) str
        +validate(name)
    }

    class ContainerlabManager {
        -binary: str
        -timeout_s: float
        +deploy(bundle) LabHandle
        +destroy(target: LabHandle | LabBundle)
        +cleanup_stale(prefix) list~str~
        -_inspect(topology_file) dict
    }

    class FrrProbe {
        -handle: LabHandle
        +bgp_peers(node) list~BgpPeerState~
        +routes(node) list~RouteEntry~
        +ping(node, dst, src, count) PingResult
        -_exec(node, cmd) str
    }

    class ValidationRunner {
        -checks: list~Check~
        -poll_interval_s: float
        +wait_converged(topo, probe, timeout_s) ConvergenceResult
        +validate(topo, probe, conv, expectations) ValidationReport
    }

    class Check {
        <<Protocol>>
        +check_id: str
        +run(topo, probe, expectations) list~CheckResult~
    }
    class BgpEstablishedCheck
    class ExpectedPrefixesCheck
    class DefaultRouteCheck
    class ReachabilityCheck

    class ResourceSampler {
        -interval_s: float
        +start(run_id, timer)
        +stop() list~ResourceSample~
    }

    class MetricsWriter {
        -dir: Path
        +write_timings(run)
        +write_samples(samples)
        +write_result(run, samples)
    }

    class ScenarioRunner {
        -operator_client: NetBoxClient
        -api_url: str
        +run(scenario, repetition) dict
        -_reset()
        -_apply(changes)
        -_wait_for_run(request_ids) PipelineRun
    }

    WebhookIngress --> JobQueue
    JobQueue --> PipelineOrchestrator
    PipelineOrchestrator --> NetBoxTopologyFetcher : TopologySource
    PipelineOrchestrator --> JinjaLabRenderer : LabRenderer
    PipelineOrchestrator --> ContainerlabManager : LabManager
    PipelineOrchestrator --> FrrProbe : via ProbeFactory
    PipelineOrchestrator --> ValidationRunner : Validator
    PipelineOrchestrator --> NetBoxReporter : ResultReporter
    PipelineOrchestrator --> StageTimer
    PipelineOrchestrator --> ResourceSampler
    PipelineOrchestrator --> MetricsWriter
    ResourceSampler --> StageTimer
    NetBoxTopologyFetcher --> NetBoxClient
    NetBoxReporter --> NetBoxClient
    JinjaLabRenderer --> InterfaceNameMapper
    ValidationRunner --> Check
    Check <|.. BgpEstablishedCheck
    Check <|.. ExpectedPrefixesCheck
    Check <|.. DefaultRouteCheck
    Check <|.. ReachabilityCheck
    ScenarioRunner --> NetBoxClient
    ScenarioRunner ..> WebhookIngress : HTTP GET /runs
```

**Pelengkap Fase 0 — algoritma kontraktual `PipelineOrchestrator.run(job)` (implementasi P4 dan keputusan tambahan pada 12.11):**

1. Salin seluruh PipelineJob ke PipelineRun, status running, isi started_at; ukur queue_wait dari created_at (waktu ingress pertama). StageTimer milik ponso mengimplementasikan ActiveStageSource; snapshot current_stage thread-safe, None di antara stage. Durasi memakai monotonic clock; timestamp aware UTC.
2. Start sampler; fetch, render; simpan bundle **sebelum** mencoba deploy. Tandai deploy_attempted sebelum memanggil deploy. LabHandle baru tersedia sesudah inspect berhasil. Gunakan lab_name dari run_id penuh agar tidak berbenturan.
3. Convergence lalu validate(topo, probe, conv, job.expectations). Timeout konvergensi bukan exception; tetap jalankan checks. Error komponen menghasilkan ValidationReport.error(detail, convergence=conv jika tersedia, checks=hasil parsial). Jangan mengarang convergence sukses.
4. Di finally luar, coba reporter pada blok try/except tersendiri. Hasil report dikembalikan sebagai ReportingOutcome; exception tak terduga juga dicatat failed. Waktu validasi berhenti ketika upaya report selesai, meskipun gagal; nilai ini bukan bukti write-back sukses. Simpan report lokal sebelum write-back, dan final PipelineRun sesudah cleanup.
5. Di finally bersarang, bila deploy pernah dicoba: jika should_retain_lab(KEEP_LAB_ON_FAIL) true, tandai retained; selain itu destroy(handle jika tersedia, atau bundle). Destroy idempotent, target hanya lab run ini, dan tetap dicoba setelah deploy parsial atau reporter gagal. Jangan mengganti ini dengan cleanup_stale prefix global. Run PASS tetap dibersihkan meskipun flag true atau reporter gagal.
6. Tangkap kegagalan destroy sebagai cleanup_error/status failed. Stop sampler dan finalisasi timings dalam finally berikutnya, bahkan bila report/cleanup gagal. Coba setiap writer secara independen; simpan kegagalannya di metrics_error. Tidak boleh menutupi error utama. Finalisasi status done dan finished_at setelah semua upaya; done berarti pemrosesan selesai, bukan validasi lulus. Kegagalan startup sampler juga tidak boleh melewati finalisasi/cleanup.

Bagian ini menggantikan pseudocode awal yang dapat melewati cleanup ketika reporter gagal dan hanya bisa membersihkan LabHandle. Pengujian urutan, exception dan finally adalah tugas P4, bukan implementasi Fase 0.

---

## 7. Pembagian tugas per orang

Estimasi dalam **hari kerja per orang** dan bersifat perkiraan kasar. Kolom "Butuh" berisi ID tugas yang harus selesai dulu. Tanda `~` berarti dependensi lunak: tugas bisa dimulai memakai fixture, tetapi butuh tugas itu untuk uji dengan sistem nyata.

### Fase 0: dikerjakan bersama

| ID | Tugas | Penanggung jawab | Keluaran (Definition of Done) | Estimasi |
|---|---|---|---|---|
| T0.1 | Setup repo: `pyproject.toml`, uv, ruff, pytest, GitHub Actions, `.env.example`, branch protection | edo | CI hijau di repo kosong | 0.5 |
| T0.2 | Tulis model C2, C4, C5, C6, C7, C8 dan `interfaces.py` (C3), `errors.py` (C11) | edo menulis draf, ponso dan manu review | PR disetujui ketiga anggota | 1 |
| T0.3 | Golden topology: `golden_topology.md` dan `golden_ir.json` | manu | `Topology.model_validate_json` lolos | 0.5 |
| T0.4 | Setup lingkungan masing-masing, lalu jalankan lab 2 node FRR | masing-masing | Screenshot `containerlab inspect` dari tiap anggota | 0.5 per orang |
| T0.5 | Putuskan hal-hal di bagian 11 yang bertanda "Fase 0" | semua | Dicatat di README | - |

### edo: sisi NetBox dan ingress

| ID | Tugas | Keluaran (Definition of Done) | Butuh | Estimasi |
|---|---|---|---|---|
| E1 | NetBox stack: netbox-docker 5.0.2 + NetBox 4.6.x + netbox-bgp 0.19.0, override `extra_hosts` | NetBox bisa dibuka, menu plugin BGP muncul, langkah setup tertulis di README | T0.1 | 1 |
| E2 | `bootstrap.py` (custom field, tag, role, platform, user `twin-ci` dan `operator`), `seed_netbox.py`, `reset_netbox.py`. Rekam respons API ke `fixtures/netbox_api/`. Isi nama field BGP session di C1 | Menjalankan seed dua kali memberi hasil sama (idempotent). Reset mengembalikan golden state | E1, T0.3 | 1.5 |
| E3 | `NetBoxClient` + `NetBoxTopologyFetcher` (NetBox ke IR) dengan validasi C1 | Unit test: fixture `netbox_api/` menghasilkan objek yang sama dengan `golden_ir.json`. Uji pelanggaran kontrak melempar `DataContractError` | E2, T0.2 | 2 |
| E4 | `NetBoxReporter` (C12) | Unit test dengan client palsu. Uji manual: status dan journal muncul di UI NetBox | E2, T0.2 | 1 |
| E5 | FastAPI ingress + `JobQueue` (debounce, satu worker, anti-loop, verifikasi HMAC) sesuai C7 | Unit test dengan `TestClient` dan `fixtures/webhook_payloads/`: signature salah ditolak, event `twin-ci` diabaikan, dua event berdekatan digabung | T0.2 | 2 |
| E6 | Event Rule dan webhook dibuat otomatis lewat `bootstrap.py`. Uji ubah IP di UI lalu cek request sampai ke FastAPI | Log FastAPI menerima event dengan signature valid | E1, E5 | 0.5 |

Total sekitar 8 hari kerja, ditambah peran koordinator integrasi (I1).

### ponso: sisi lab dan orchestrator

| ID | Tugas | Keluaran (Definition of Done) | Butuh | Estimasi |
|---|---|---|---|---|
| P1 | Golden lab manual: tulis tangan `topology.clab.yml` dan `frr.conf`, `daemons`, `vtysh.conf` untuk golden topology | Lab jalan, 8 sesi BGP Established, semua loopback saling ping. Disimpan di `fixtures/golden_lab/` | T0.3 | 1.5 |
| P2 | `JinjaLabRenderer` + 4 template + `InterfaceNameMapper` (C4) | Unit test: `render(golden_ir)` sama dengan `golden_lab/`. Uji topologi 6 node juga ter-render | P1, T0.2 | 2 |
| P3 | `ContainerlabManager`: deploy, inspect (ambil nama container), destroy, `cleanup_stale` | Uji: deploy lalu destroy `golden_lab/` tanpa sisa container dan link. Error dibungkus `LabError` | T0.2, ~P1 | 1.5 |
| P4 | `PipelineOrchestrator` + `StageTimer` (alur di bagian 6) | Unit test dengan fake untuk semua Protocol: urutan stage benar, teardown tetap jalan saat ada error, verdict `ERROR` untuk `TwinCIError` | T0.2 | 2 |
| P5 | Baseline 1: NetBox ke Ansible tanpa validasi. Pakai renderer untuk membuat config lalu dorong ke lab "produksi" yang tetap menyala lewat Ansible (`community.docker`) | Playbook bisa dijalankan untuk satu skenario, waktunya tercatat di `stage_timings.csv` dengan mode `baseline_ansible` | P2, P3, M4 | 1.5 |

Total sekitar 8.5 hari kerja.

### manu: sisi validasi, metrik, dan eksperimen

| ID | Tugas | Keluaran (Definition of Done) | Butuh | Estimasi |
|---|---|---|---|---|
| M1 | `FrrProbe` + parser (C5). Rekam output nyata ke `fixtures/frr_outputs/` (termasuk kasus sesi tidak Established) | Unit test parser terhadap fixture. Uji `ping` dengan sumber loopback berhasil di lab | T0.2, ~P1 | 1.5 |
| M2 | 4 check + `ValidationRunner.validate` (C6). Wrapper pytest di `tests/twin/` untuk menjalankan check secara manual | Unit test dengan probe palsu: tiap check bisa PASS dan FAIL. Terhadap golden lab: semua PASS | M1, T0.3 | 2 |
| M3 | `ValidationRunner.wait_converged` (polling `bgp_peers` sampai semua sesi IR Established atau timeout) | Uji: golden lab konvergen dan durasinya tercatat. Lab dengan ASN salah berakhir `timed_out = true` | M1 | 0.5 |
| M4 | `ResourceSampler` (thread psutil, mencatat stage aktif) + `MetricsWriter` (C8) | Unit test format CSV. Uji manual: sampel tercatat selama 30 detik | T0.2 | 1 |
| M5 | 20 file skenario (C9) + `ScenarioRunner` + script eksekusi 20 × 5 repetisi | Satu skenario valid dan satu skenario salah berhasil dijalankan ujung ke ujung | T0.3, ~E2, ~E5 | 2 |
| M6 | Baseline 2: runbook staging lab manual + lembar pencatatan waktu | Runbook bisa diikuti orang lain, satu percobaan tercatat | P1 | 0.5 |
| M7 | Notebook analisis: waktu per stage, fault detection rate, teardown, resource, perbandingan baseline | Notebook membaca `results.csv` dan menghasilkan tabel dan grafik | M4 | 1 |

Total sekitar 8.5 hari kerja.

### Tugas bersama setelah pembangunan

| ID | Tugas | Penanggung jawab | Butuh | Estimasi |
|---|---|---|---|---|
| I1 | Integrasi: rakit semua komponen asli, smoke test sesuai dokumen sumber (ubah satu IP lalu lab menyala, tes jalan, lab terhapus) | edo koordinator, semua ikut | E3, E4, E6, P2, P3, P4, M2, M3, M4 | 1 sampai 2 |
| X1 | Eksperimen: 20 skenario × 5 repetisi untuk pipeline, ditambah baseline | manu koordinator, semua ikut | I1, M5, M6, P5 | 2 sampai 3 |
| F1 | Analisis akhir, laporan, persiapan demo | semua | X1, M7 | sesuai deadline |

---

## 8. Graf dependensi

Panah tegas berarti harus selesai dulu. Panah putus-putus berarti dependensi lunak (bisa mulai dengan fixture).

```mermaid
flowchart TB
    classDef all fill:#eeeeee,stroke:#333
    classDef edo fill:#dbeafe,stroke:#1e40af
    classDef ponso fill:#dcfce7,stroke:#166534
    classDef manu fill:#fef3c7,stroke:#92400e

    T0["T0 Kontrak, repo, golden IR<br/>(semua)"]:::all

    E1["E1 NetBox stack"]:::edo
    E2["E2 Bootstrap, seed, reset"]:::edo
    E3["E3 Fetcher NetBox ke IR"]:::edo
    E4["E4 Reporter"]:::edo
    E5["E5 FastAPI ingress + queue"]:::edo
    E6["E6 Event Rule + webhook"]:::edo

    P1["P1 Golden lab manual"]:::ponso
    P2["P2 Renderer Jinja2"]:::ponso
    P3["P3 Containerlab manager"]:::ponso
    P4["P4 Orchestrator"]:::ponso
    P5["P5 Baseline Ansible"]:::ponso

    M1["M1 FrrProbe"]:::manu
    M2["M2 Checks + validate"]:::manu
    M3["M3 Convergence wait"]:::manu
    M4["M4 Sampler + metrics"]:::manu
    M5["M5 Skenario + runner"]:::manu
    M6["M6 Baseline manual"]:::manu
    M7["M7 Notebook analisis"]:::manu

    I1["I1 Integrasi + smoke test<br/>(semua)"]:::all
    X1["X1 Eksperimen<br/>(semua)"]:::all
    F1["F1 Laporan + demo<br/>(semua)"]:::all

    T0 --> E1 --> E2 --> E3
    E2 --> E4
    T0 --> E5
    E1 --> E6
    E5 --> E6

    T0 --> P1 --> P2
    T0 --> P3
    P1 -.-> P3
    T0 --> P4
    P2 --> P5
    P3 --> P5

    T0 --> M1
    P1 -.-> M1
    M1 --> M2
    M1 --> M3
    T0 --> M4
    M4 --> P5
    T0 --> M5
    E2 -.-> M5
    E5 -.-> M5
    P1 --> M6
    M4 --> M7

    E3 --> I1
    E4 --> I1
    E6 --> I1
    P2 --> I1
    P3 --> I1
    P4 --> I1
    M2 --> I1
    M3 --> I1
    M4 --> I1

    I1 --> X1
    M5 --> X1
    M6 --> X1
    P5 --> X1
    X1 --> F1
    M7 --> F1
```

**Jalur kritis** (rantai terpanjang yang menentukan kapan proyek selesai):

```
T0 -> E1 -> E2 -> E3 -> I1 -> X1 -> F1
```

Jalur kritis ada di sisi edo. Cara menjaganya:

- E1 dan E2 dikerjakan paling awal oleh edo, sebelum E5.
- Kalau E1 tersendat (misalnya plugin gagal di-build), ponso atau manu yang sudah selesai lebih dulu membantu debugging.
- Ponso dan manu **tidak pernah menunggu edo** selama pembangunan karena memakai `golden_ir.json`.

**Bagian yang memang tidak bisa paralel:**

| Hubungan | Alasan |
|---|---|
| P1 sebelum P2 | Renderer butuh file target yang sudah terbukti jalan |
| E1 sebelum E2 sebelum E3 | Data dan rekaman API baru ada setelah NetBox terpasang dan terisi |
| M1 sebelum M2 dan M3 | Check dan convergence memakai probe |
| Semua komponen sebelum I1 | Integrasi butuh komponen asli |
| I1 sebelum X1 | Eksperimen butuh pipeline utuh |

---

## 9. Jadwal paralel per fase

Jadwal memakai **hari kerja relatif**, bukan tanggal, karena deadline resmi belum dikonfirmasi.

| Fase | Hari | edo | ponso | manu |
|---|---|---|---|---|
| 0 | 1 sampai 2 | T0.1, T0.2 (draf kontrak), T0.4 | review T0.2, T0.4 | T0.3, review T0.2, T0.4 |
| 1 | 3 sampai 6 | E1, E2, mulai E5 | P1, P3 | M4, M1 |
| 2 | 7 sampai 10 | E3, E4, selesaikan E5, E6 | P2, P4 | M2, M3, M6, mulai M5 |
| 3 | 11 sampai 12 | I1 (koordinator) | I1, mulai P5 | I1, lanjut M5 |
| 4 | 13 sampai 15 | X1 | P5 selesai, X1 | X1 (koordinator), M7 |
| 5 | 16 dst. | F1 | F1 | F1 |

Pada Fase 1 dan 2, ketiga orang bekerja penuh secara paralel. Titik sinkronisasi hanya di akhir Fase 0 (kontrak beku) dan awal Fase 3 (integrasi).

**Sinkronisasi rutin (usulan):** stand-up singkat 15 menit setiap dua hari berisi apa yang selesai, apa berikutnya, dan apa yang menghambat.

---

## 10. Aturan kerja tim

- **Branch:** satu branch per tugas, misalnya `feat/E3-fetcher`, `feat/P2-renderer`, `feat/M2-checks`.
- **Pull request:** minimal satu reviewer dari anggota lain. GitHub Actions (ruff + `tests/unit`) harus hijau.
- **Perubahan kontrak** (file di `models/`, `interfaces.py`, format CSV, format skenario) wajib disetujui ketiga anggota, dan `schema_version` dinaikkan.
- **Unit test tidak boleh butuh NetBox atau lab yang menyala.** Test yang butuh lab diletakkan di `tests/twin/` dan dijalankan manual.
- **Versi dikunci:** image FRR memakai tag tertentu, bukan `latest`. Dependency Python dikunci di `uv.lock`.
- **Mesin acuan eksperimen:** semua angka di laporan berasal dari satu mesin yang sama.
- **Secret** (token, `WEBHOOK_SECRET`) hanya di `.env`, tidak pernah di-commit.

---

## 11. Hal yang masih perlu diputuskan

| No | Keputusan | Kapan | Catatan |
|---|---|---|---|
| 1 | Deadline resmi dan bentuk pengumpulan | Secepatnya | Menentukan apakah jadwal bagian 9 perlu dipadatkan |
| 2 | `ENFORCE_GLOBAL_UNIQUE` diubah ke `False` atau tidak | Fase 0 | **Diputuskan edo (E2): `False`**, diset statis lewat environment di `deploy/netbox/docker-compose.override.yml`, agar skenario IP duplikat (CR10, CR18) sampai ke twin sesuai prinsip C2 |
| 3 | Pilihan WSL untuk ponso dan manu: distro wsl-containerlab atau Ubuntu 22.04 | Fase 0 | Untuk wsl-containerlab, pastikan file rilis diunduh dari sumber resmi srl-labs |
| 4 | Mesin acuan eksperimen | Fase 0 | Perlu RAM cukup untuk NetBox dan twin sekaligus |
| 5 | Golden topology, rencana IP, dan ASN | Fase 0 | Usulan ada di C1 |
| 6 | Pemakaian pytest saja tanpa pyATS | Fase 0 | Usulan ada di bagian 2.2 |
| 7 | Perlakuan `DataContractError` di fault detection rate (kasus CR13) | Sebelum X1 | |
| 8 | Cara implementasi kedua baseline | Sebelum X1 | Sebaiknya dikonfirmasi ke dosen atau asisten |
| 9 | Jumlah repetisi baseline manual | Sebelum X1 | 5 repetisi × 20 skenario secara manual akan sangat lama |

---

## 12. Pelengkap Fase 0 — draf untuk review

Bagian ini adalah **usulan pelengkap setup**, bukan persetujuan atau pembekuan
kontrak. Ketentuan pemilik modul, arsitektur, golden ring, daftar tugas dan
dependensi berasal dari dokumen awal dan tetap berlaku. Contoh kode C2–C7/C11
dan signature diagram bagian 6 diperbarui agar mengikuti draf ini. Tidak dibuat
architecture.md atau contracts.md terpisah. Dokumen dipindahkan dari root ke
`docs/` dengan nama tetap; README dan fixture merujuk lokasi baru.

Tidak ditemukan AGENTS.md yang berlaku, rencana lain, atau salinan spesifikasi
resmi "Network Automation Research" di repositori. Karena itu konflik dengan
spesifikasi resmi **belum dapat diverifikasi**. Catatan awal tentang pytest/pyATS,
frr.conf dan baseline perlu dikonfirmasi terhadap spesifikasi oleh tim.

### 12.1 Audit C1–C12 dan perubahan model/signature

| Kontrak | Dari dokumen awal | Pelengkap setup dan alasan |
|---|---|---|
| C1 | Ring 4 router, site/IP/ASN, delapan sesi | Nilai tetap. Nama field API plugin harus dibuktikan E2; fixture bukan rekaman NetBox. |
| C2 | IR netral, urutan deterministik, fault logis boleh lewat | Schema 1.2 (P5, bagian 12.12); base.py satu sumber konstanta dan tipe; AwareDatetime; aturan urutan lengkap di C2. Duplikat IP/remote ASN salah tetap diterima. Data struktural ditolak sebagai ValidationError dan dibungkus DataContractError di boundary fetcher/loader. |
| C3 | Protocol sinkron | Tambah ActiveStageSource, ResourceSampler, MetricsWriter, Check. `Validator.validate(..., expectations)` wajib; `ResultReporter.report(run) -> ReportingOutcome`; `LabManager.destroy(target: LabHandle | LabBundle)` untuk deploy parsial. |
| C4 | Bundle sebelum deploy, handle dari inspect | Bundle adalah target cleanup yang sah bila handle belum tersedia. Destroy harus idempotent dan dibatasi lab_name/topology_file run yang sama; nama lab memakai run_id penuh, bukan hanya 8 karakter. |
| C5 | Output probe terstruktur | RouteEntry.prefix menjadi IPv4Network karena merepresentasikan prefix route, bukan alamat interface. Batasi hitungan paket dan persentase; sent=0 memberi loss 100%. |
| C6 | PASS/FAIL/ERROR, timeout tetap jalankan check | ValidationExpectations independen; convergence wajib tetapi boleh null jika belum dijalankan; factory error(detail, convergence=None, checks=None) selalu menghasilkan report lengkap tanpa hasil konvergensi palsu. PASS/FAIL memerlukan checks nonkosong dan verdict konsisten. |
| C7 | Debounce, satu worker, anti-loop | PipelineJob dan RunContext eksplisit (12.2); jangan hilangkan metadata, event, atau ekspektasi ketika handoff/coalesce. Payload event adalah model hasil normalisasi ingress, bukan JSON webhook mentah. |
| C8 | Tiga CSV dan nama stage | StageTiming hanya didefinisikan di models/metrics.py; report mengimpor. Writer menerima PipelineRun dan samples, tidak menerima metadata paralel yang bisa berbeda. current_stage dari StageTimer, bukan global string lain. |
| C9 | Reset, perubahan, skenario | Korelasi tepat request ID kemudian poll run_id; timestamp hanya mempersempit pencarian. Detail transport ID perlu E2/E5. Run bercampur/ambigu adalah error eksperimen. |
| C10 | Environment settings | Tidak ada instance Settings global atau koneksi saat import. Secret opsional sampai komponen memanggil require_*; FRR_IMAGE kosong sebelum verifikasi. Tambah VALIDATION_EXPECTATIONS_FILE. |
| C11 | Error komponen menghasilkan ERROR | Bedakan kegagalan eksekusi dari write-back/cleanup/metrik; finally berlapis pada bagian 6. Tambah ReportingError dan ConfigurationError. |
| C12 | Status seluruh device + journal trigger | Perilaku objek terhapus dan hasil write-back terpisah dijelaskan 12.5; tidak menghidupkan ulang objek. |

Urutan dependensi model: base → ir/events/metrics/lab/probe → expectations → jobs
→ report → interfaces. Tidak ada model mengimpor implementasi atau interfaces.
StageTiming **tidak didefinisikan lagi** di report maupun pipeline/timing.py.
File pipeline/timing.py kelak berisi StageTimer saja.

### 12.2 Job, metadata dan korelasi

`models/jobs.py` mendefinisikan:

- `RunContext(correlation_id: str, scenario_id: str | None = None,
  repetition: int | None = None, mode = "pipeline",
  expected_verdict: Literal["PASS", "FAIL"] | None = None)`.
  correlation_id wajib dan nonkosong; repetisi positif. Jika scenario_id diisi,
  repetition dan expected_verdict wajib. Mode mendukung pipeline,
  baseline_ansible, baseline_manual.
- `PipelineJob(schema_version="1.2", run_id: str, created_at: AwareDatetime,
  trigger: list[NetBoxEvent], trigger_reason: str | None,
  context: RunContext, expectations: ValidationExpectations)`.
  Trigger memakai default_factory, boleh kosong untuk manual.
- `PipelineRun` mewarisi seluruh field job dan menambah status/hasil C6. Konversi
  resmi minimal `PipelineRun(**job.model_dump(), status="running", started_at=...)`;
  tidak ada pemanggilan `job.to_run()` yang belum didefinisikan.

Queue menentukan run_id saat menerima job pertama. Return run_id yang sama
untuk coalesced event; setelah mulai, job disalin sebagai snapshot, tidak boleh
dimutasi oleh event baru. Coalesce hanya job yang belum mulai dan mempunyai
scope, context eksperimen dan expectations yang sama. Event biasa mendapat
correlation_id queue; event dalam pending job mengikuti correlation_id itu.
Event dari skenario/repetisi berbeda tidak boleh digabung. Jangan deduplikasi
hanya berdasarkan request_id karena satu request dapat menyentuh banyak objek.

Sumber kebutuhan default untuk job normal adalah file konfigurasi tepercaya
VALIDATION_EXPECTATIONS_FILE yang dibaca ingress/queue saat submit, bukan hasil
fetch kandidat. Model tidak membaca file saat import. Manual submit harus
meneruskan context dan expectations. Usulan POST /runs menambah field opsional
context dan expectations pada request reason; bila tidak diberikan, ingress
menggunakan context baru dan profil konfigurasi tersebut. GET run menyertakan
seluruh metadata serta hasil terpisah. Ini kontrak E5, belum endpoint nyata.

Untuk eksperimen otomatis, runner M5 mencatat request ID seluruh perubahan,
mencocokkan set tersebut pada trigger run, lalu mencatat pemetaan
`(scenario_id, repetition, mode, expected_verdict, request_ids, run_id,
correlation_id)` di artefak eksperimen. Bila context skenario belum tersedia saat
webhook masuk, metadata run tetap kosong dan pemetaan ini di-join lewat run_id
oleh analisis; jangan menebak scenario_id dari urutan CSV. C8 membolehkan kolom
skenario/repetisi/expected kosong untuk run yang belum diberi konteks.
Job yang sudah dieksekusi tidak diubah demi menyamarkan metadata yang hilang.

**Perlu verifikasi lingkungan:** cara memperoleh request ID dari respons/change
log NetBox dan kecocokannya dengan payload webhook harus diuji E2/E5. Sampai
terbukti, eksperimen otomatis belum siap. Jika satu skenario terpecah menjadi
beberapa job karena jeda lebih panjang dari debounce, runner menolak percobaan
itu sebagai error korelasi; jangan menyebutnya hasil validasi skenario. Desain
batch hold tambahan hanya dipertimbangkan jika pengujian E5 membuktikan perlu.

created_at adalah waktu penerimaan event pertama oleh ingress, started_at waktu
worker mulai. queue_wait memakai keduanya. Time to validation memakai timestamp
event paling awal atau created_at untuk manual, sampai upaya report selesai;
jam antarhost harus tersinkronisasi, skew negatif dicatat sebagai error metrik
dan nilainya null, bukan dipaksa nol. Durasi stage memakai clock monotonic.

### 12.3 Ekspektasi independen yang minimum

`models/expectations.py`: `ValidationExpectations(schema_version="1.2",
profile_id: str, require_default_route: bool)`; boolean ini wajib eksplisit.
Profil merupakan snapshot intent sebelum perubahan, disalin ke job dan run.
Jangan menurunkannya dari keberadaan default_originate pada kandidat. Tidak ada
framework policy atau salinan golden topology sebagai seluruh ekspektasi.

- `bgp_established`: sesi dari IR kandidat; remote ASN yang dilaporkan juga
  harus sesuai sesi. Wrong remote ASN tetap melewati parsing IR untuk diuji.
- `expected_prefixes`: loopback node lain dari IR kandidat, route BGP selected.
- `reachability`: pasangan loopback lintas site dari IR kandidat.
- `default_route`: kebutuhan dari profil independen. Bila true, validasi harus
  memeriksa adanya setidaknya satu originator dan route BGP selected pada semua
  non-originator saat ini. Helper default_route_targets(topo) tidak mengembalikan
  list kosong saat CR16 menghapus seluruh originator. Bila seluruh node adalah
  originator, check keberadaan originator tetap menghasilkan check eksplisit.
  Bila kebutuhan false, keluarkan check PASS dengan detail "not required by
  profile"; jangan membuat report PASS dengan seluruh checks kosong.

Originator boleh berpindah (CR09), prefix loopback/ASN/site boleh berubah dan
node boleh ditambah: semuanya mengikuti kandidat. File golden_expectations
hanya mengunci kebutuhan layanan default, bukan daftar prefix, ASN atau node.
CR13 tetap ERROR struktural sesuai C2; dampak ke fault detection rate belum
diputuskan tim. Unit test Fase 0 menguji model/target, bukan implementasi checks M2.

### 12.4 Status, metrik dan retensi

- RunStatus queued/running/done hanya lifecycle. done bisa membawa PASS, FAIL
  atau ERROR; report null hanya sebelum hasil tersedia.
- Status PASS/FAIL/ERROR hanya verdict validasi/eksekusi sampai test_exec.
  ERROR memiliki error_detail, convergence null bila belum dijalankan, dan
  checks parsial jika ada; PipelineRun.error menyimpan error eksekusi utama.
- ReportingOutcome berisi status not_attempted/succeeded/partial/failed,
  skipped_targets dan errors. Kegagalan writer masuk metrics_error; kegagalan
  cleanup masuk cleanup_error dan CleanupStatus
  not_needed/pending/succeeded/retained/failed. Semua tidak mengganti verdict.
- KEEP_LAB_ON_FAIL=false: setiap deploy yang pernah dicoba dibersihkan.
  true: hanya pertahankan lab yang deploy-nya pernah dicoba jika verdict
  FAIL/ERROR atau error eksekusi utama ada. PASS tetap dibersihkan walau reporter
  gagal. Sebelum deploy, cleanup not_needed. Retensi bukan cleanup sukses.
- Penentuan run sukses operasional memerlukan report PASS, reporting succeeded,
  cleanup succeeded atau not_needed, dan tidak ada error metrik/eksekusi.

ResourceSampler.start(run_id, timer: ActiveStageSource), stop() -> list[ResourceSample].
Start satu kali, stop harus aman setelah start parsial; sampler men-snapshot stage
secara thread-safe. StageTimer mengembalikan Stage | None dan pemilik ponso
menyediakan sinkronisasi. Sampel host psutil (bukan CPU proses); MB = byte/2**20.
StageTiming(stage: Stage, started_at: AwareDatetime, duration_s >= 0) hanya di
metrics.py; ResourceSample berisi run_id, ts aware, stage nullable, cpu_percent,
mem_used_mb, mem_percent. Angka harus finite; persentase 0–100.

MetricsWriter.write_timings(run), write_samples(samples), write_result(run, samples)
mengambil metadata dari run.context. Format CSV awal tetap dengan penambahan
kolom results.csv: correlation_id, run_status, reporting_status, cleanup_status,
execution_error, reporting_errors, skipped_targets, cleanup_error, metrics_error.
Kolom list di-encode JSON satu sel. Nilai tidak tersedia ditulis sel kosong,
bukan nol: misalnya report belum tersedia → actual_verdict kosong; tidak ada
sampel → statistik resource kosong; tidak ada teardown → teardown_s kosong.
teardown_s berasal dari stage teardown yang benar-benar dicoba. Sampel pertama
psutil.cpu_percent memerlukan priming sebelum pencatatan (M4).

### 12.5 Write-back ketika objek dihapus

Reporter tidak mengasumsikan trigger masih ada. Resolusi target berdasarkan
object_type + object_id, bukan nama yang mungkin sudah digunakan ulang.
404/objek terhapus dicatat di skipped_targets, lanjutkan target lain; jangan
mencoba membuat ulang objek atau journal pada objek yang hilang. Untuk event
tanpa ID, catat target yang tidak bisa diresolusikan. Gunakan device cakupan
yang **masih ada** sebagai fallback journal bila semua trigger hilang/kosong;
ringkasan menyebut identitas objek terhapus dan run_id. Update field hanya pada
device yang masih ada di cakupan, dengan token twin-ci.

Tidak ada target tersisa → ReportingOutcome partial, dengan detail target
terlewat, bukan exception palsu atau succeeded. Sebagian target terlewat/gagal
→ partial; seluruh upaya gagal karena koneksi/auth/server → failed. Semua
target yang direncanakan tertulis → succeeded. Simpan PipelineRun lokal sebagai
catatan utama, termasuk bila fetch gagal sehingga cakupan belum diketahui;
jangan mengarang daftar device. 404 yang diharapkan berbeda dari 401/403/5xx
atau koneksi putus. Cleanup tetap dicoba setelah semua bentuk kegagalan reporter.

### 12.6 Verifikasi versi dan penghambat lingkungan

Diperiksa melalui sumber resmi saat setup 30 November 2026:

| Komponen | Bukti dokumentasi | Batas verifikasi |
|---|---|---|
| NetBox 4.6.0 | [pyproject rilis resmi](https://raw.githubusercontent.com/netbox-community/netbox/v4.6.0/pyproject.toml) mencantumkan Python >=3.12 | Patch produksi/image belum dipilih dan tidak dipasang. |
| netbox-docker 5.0.2 | [release resmi](https://github.com/netbox-community/netbox-docker/releases/tag/5.0.2) menyebut kompatibel NetBox >=4.6.x | Stack dan image digest belum diuji. |
| netbox-bgp 0.19.0 | [matriks upstream](https://github.com/netbox-community/netbox-bgp/blob/develop/COMPATIBILITY.md) membatasi NetBox 4.6.0–4.6.x | Field API dan build plugin menunggu E1/E2. |
| pynetbox 7.8.0 | [README upstream](https://github.com/netbox-community/pynetbox#compatibility) memasangkan NetBox 4.6 dan 7.8.0 | Belum terinstal di lingkungan setup; tidak ada uji koneksi API. |
| FRR 10.7.1 | [daftar rilis resmi](https://frrouting.org/release/) memuat rilis 10.7.1 dan pola tag Quay | Query registry untuk tag 10.7.1 tidak berhasil; ketersediaan tag/arsitektur/digest **belum terverifikasi**. Jangan menganggap rilis sumber membuktikan image tersedia. |
| Python/uv/model | [uv projects](https://docs.astral.sh/uv/guides/projects/), [Pydantic migration](https://docs.pydantic.dev/latest/migration/), [pydantic-settings](https://docs.pydantic.dev/latest/concepts/pydantic_settings/) | Lokal: Python 3.12.4, uv 0.9.10, Pydantic 2.10.4, settings 2.7.1. |

pyproject memisahkan runtime, dev (Ruff/pytest/httpx), analysis dan baseline.
Analisis/notebook tidak wajib untuk pemeriksaan dasar; ansible-core hanya
Linux/WSL dan koleksi community.docker baru pada P5. Grup opsional ikut di-resolve
oleh uv lock, tetapi tidak otomatis dipasang oleh uv sync dasar.

Percobaan awal `uv lock --cache-dir .uv-cache` gagal pada koneksi PyPI dengan
socket error 10013 (network sandbox); percobaan offline awal juga gagal karena
cache tidak lengkap. Pengguna kemudian menyediakan `uv.lock` melalui terminalnya.
Pemeriksaan lanjutan `uv lock --check --offline` lulus (124 paket di-resolve).
Dengan `.venv` proyek (pytest 8.4.2), 26 unit test dan kedua pemeriksaan Ruff
lulus. Masalah izin folder sementara/cache pytest Windows diatasi dengan
direktori unik per eksekusi; perintah ada di README. Tidak ada perubahan izin
folder lama. Instalasi bersih di mesin lain dan job CI belum diverifikasi.

### 12.7 Keputusan yang masih terbuka

Semua usulan model/signature/schema 1.1 di atas perlu review edo, ponso dan manu.
Bagian 11 tetap berlaku. Tambahan khusus setup: verifikasi registry FRR dan
smoke test P1, patch/digest NetBox, API plugin E2, transport korelasi E2/E5,
perilaku fallback journal untuk jenis objek yang didukung NetBox, serta
review lockfile dan pemeriksaan CI pada lingkungan berjaringan.
Fondasi kode/fixture dapat dipakai paralel sebagai draf; lockfile sudah tersedia
dan pemeriksaan lokal lulus, sedangkan instalasi bersih lintas mesin serta
kesiapan infrastruktur belum dibuktikan.

### 12.8 Keputusan implementasi awal T0.4 + P1

Persiapan lingkungan dan golden lab dikerjakan sebagai satu perubahan bertema
fitur dengan nama branch yang dituju `feat/golden-lab`. Nama ini tidak mengubah
pemilik modul atau ID tugas. Kontrak bersama tetap draf untuk review tiga anggota.

**Rekomendasi sementara implementasi:** Ubuntu 24.04 LTS pada WSL2 untuk distro
baru, Docker Engine native di distro, Containerlab 0.79.0 sebagai target awal,
dan kandidat FRR 10.7.1 yang harus lolos pemeriksaan registry/arsitektur/pull.
Ubuntu 24.04 melengkapi opsi Ubuntu 22.04 pada tabel awal; tidak perlu mengganti
distro lain yang sudah terbukti bekerja. Sesudah pull, pakai RepoDigest aktual
sebagai FRR_IMAGE untuk pembuktian yang dapat diulang. Tidak mengarang digest
atau menganggap tag tersedia hanya dari keberadaan rilis sumber FRR.

Fixture manual P1 berada di `fixtures/golden_lab/`, smoke dua router T0.4 di
`fixtures/smoke_lab/`. Kedua topologi memakai kind linux, FRR_IMAGE dari shell,
bind konfigurasi read-only, IPv4 forwarding aktif, serta rp_filter all/default
nonaktif di namespace router untuk mendukung jalur ring asimetris. IP tetap
diterapkan zebra dari frr.conf. File daemon mengikuti mekanisme startup image
upstream; mgmtd/zebra/staticd termasuk daemon inti pada sumber FRR 10.7.1,
dan bgpd diaktifkan eksplisit. Tidak menjalankan write memory pada bind read-only.

Preflight hanya membaca lingkungan. Collector P1 hanya menyimpan output CLI
dan ping dari container yang ditemukan lewat label fixture/node; tidak
mengimplementasikan RouterProbe, Validator, ConvergenceWaiter atau LabManager.
Collector tidak memberi verdict PASS, dan exit nol tidak membuktikan delapan
peer Established. Raw evidence berada di runs/, bukan rekaman API/FRR fiktif.

**Status verifikasi implementasi ini:** unit test memeriksa konsistensi wiring,
interface/IP, ASN, neighbor, network loopback, default originate, bind, serta
daemon terhadap golden IR. Akses WSL ditolak dengan
`Wsl/EnumerateDistros/Service/E_ACCESSDENIED`; koneksi daemon Docker juga ditolak.
Karena itu instalasi lingkungan, smoke, deploy, konvergensi, ping, cleanup dan
pengulangan **belum dibuktikan**. P1 belum selesai menurut Definition of Done;
file ini belum boleh diperlakukan sebagai target P2 yang terbukti benar.

Panduan operasional dan checklist bukti ada di
[golden lab README](../fixtures/golden_lab/README.md). Setelah lab nyata lulus,
catat versi/digest dan hasil sebenarnya pada PR; manu tetap pemilik perekaman
fixture parser FRR M1. Rujukan keputusan: [Docker Ubuntu](https://docs.docker.com/engine/install/ubuntu/),
[Containerlab 0.79](https://containerlab.dev/rn/0.79/),
[startup FRR 10.7.1](https://github.com/FRRouting/frr/blob/frr-10.7.1/docker/alpine/docker-start),
[daemon FRR 10.7.1](https://github.com/FRRouting/frr/blob/frr-10.7.1/tools/etc/frr/daemons).

### 12.9 Implementasi P3 — manager lifecycle

Perubahan berikutnya setelah persiapan/P1 adalah P3 dengan branch yang dituju
`feat/lab-manager`. Implementasi di `src/twinci/lab/containerlab.py` mengikuti
Protocol LabManager yang sudah ada; tidak mengubah model atau signature bersama.

Ketentuan dari desain tetap: deploy menghasilkan LabHandle dengan timestamp
aware, nama container aktual dari inspect, destroy menerima handle atau bundle,
serta error komponen dibungkus LabError. Retensi dan cleanup di finally milik
P4; deploy P3 tidak melakukan rollback otomatis yang dapat mengabaikan flag
KEEP_LAB_ON_FAIL.

**Keputusan pelengkap implementasi:**

- Subprocess memakai argv, tanpa shell, stdin noninteraktif, timeout positif
  finite per perintah (default 120 detik), dan error exit/timeout/OSError
  diteruskan sebagai LabError dengan diagnostic terbatas. Tidak ada auto-sudo
  atau proses yang dijalankan saat import/inisialisasi.
- Runtime Docker dipilih eksplisit. Variabel CLAB_* dihapus dari environment
  anak supaya flag all, node-filter, topo, atau labdir tidak mengubah target.
  FRR_IMAGE serta konfigurasi koneksi Docker milik caller tetap diteruskan.
- Topologi harus file lokal di root bundle, dengan nama tepat sesuai target
  dan daftar node nonkosong. Deploy menolak benturan nama lab yang sudah ada,
  tanpa reconfigure. Sesudah deploy, manager memerlukan semua node running.
- Inspect ringkas dibaca sebagai JSON object per lab. Pemetaan node dilengkapi
  Docker inspect memakai label resmi containerlab, clab-node-name dan
  clab-topo-file. Nama serta ID container dicocokkan dengan inspect ringkas;
  tidak memecah atau menebak nama container berdasarkan prefix.
- Destroy memvalidasi nama/path target, tetap mencoba perintah destroy untuk
  deploy parsial tanpa container/handle, lalu memeriksa sisa container dan
  direktori clab-<name>. Source konfigurasi dan bukti tidak dihapus manager.
  Topologi yang hilang/berganti nama menghasilkan LabError; simpan file sampai
  teardown berhasil. Tidak ada fallback penghapusan global.
- cleanup_stale adalah operasi pemeliharaan eksplisit ketika worker berhenti.
  Hanya prefix literal twin- atau lebih sempit, dan path topologi di bawah
  runs_dir yang dapat ditarget. Golden fixture di luar runs_dir tidak termasuk.
  Tidak menganggap umur/status running sebagai bukti "stale". Operator/caller
  menentukan waktu pemanggilannya; termasuk lab debug yang sengaja ditinggalkan.
  Upaya dilakukan per lab; bila ada kegagalan, error mencantumkan daftar sukses
  dan error, bukan mengembalikan list yang menyembunyikan kegagalan parsial.

**Verifikasi:** respons CLI pada unit test dibuat sintetis dan diberi label
demikian, bukan rekaman Containerlab nyata. Tersedia test Linux opt-in di
tests/twin/test_lab_manager.py yang tetap di luar CI dasar dan default pytest.
Pada Windows test nyata dilewati; itu bukan hasil lulus lifecycle.
Pembuktian tidak adanya veth/network sisa tetap membutuhkan host Linux.

[Dokumentasi inspect](https://containerlab.dev/cmd/inspect/) dan
[destroy](https://containerlab.dev/cmd/destroy/) resmi dipakai untuk perilaku CLI;
[label resmi](https://github.com/srl-labs/containerlab/blob/main/constants/labels.go)
dipakai untuk identitas node. Sumber/dokumentasi saat ini mendukung pilihan
adapter tersebut; sumber tag 0.79.0 tidak berhasil diambil dalam sesi ini.
Kecocokan format dan operasi nyata pada target 0.79.0 **belum diverifikasi**.
Catat output/versi aktual pada pengujian Linux; format tak dikenal ditolak,
bukan dianggap deploy/cleanup sukses. P3 belum memenuhi DoD runtime sebelum
deploy–destroy golden lab dan pemeriksaan sisa resource benar-benar dibuktikan.

### 12.10 Implementasi P2 — renderer Jinja2 dan pemetaan interface

Branch yang dituju `feat/renderer`. JinjaLabRenderer(frr_image, naming=None)
mengimplementasikan render(topo, out_dir, lab_name) -> LabBundle tanpa mengubah
signature/model bersama. Tidak mengimplementasikan P4/P5 atau modul edo/manu.

**Keputusan pelengkap untuk review:**

- Template dimuat dari paket twinci.synth/templates dengan Jinja2 PackageLoader,
  StrictUndefined dan output UTF-8/LF. Tidak ada nilai waktu acak dalam output.
  Render memakai snapshot IR yang direvalidasi dan diurutkan C2; objek caller
  tidak dimutasi. FRR menulis lo terlebih dahulu, lalu interface data berurutan
  leksikografis; urutan penyimpanan IR sendiri tetap sesuai C2.
- InterfaceNameMapper.validate menerima lo/ethN sesuai C1, dengan batas panjang
  nama Linux 15 karakter. to_clab hanya menerima ethN, memakai pemetaan identitas,
  dan menolak lo/eth0/alias vendor. Tidak mengganti nama diam-diam.
- Image harus eksplisit dengan tag non-latest atau digest sha256. Karakter
  interpolasi/sisipan YAML ditolak dan image ditulis sebagai scalar terkutip.
  Ini validasi input, bukan bukti image ada atau mendukung arsitektur host.
- Local IP pada BgpSession diterapkan melalui neighbor update-source, supaya
  konfigurasi tidak mengabaikan sumber sesi yang salah. Golden/smoke manual
  dilengkapi baris ini secara eksplisit tanpa mengubah IP/ASN/sesi. Perubahan
  kandidat referensi ini memerlukan review dan pembuktian ulang P1; bukan
  pembekuan kontrak atau pembuatan bukti FRR dari template.
- Originator, ASN, loopback, interface, link dan sesi mengikuti IR kandidat,
  termasuk enam node, perubahan valid dan fault logis. Renderer tidak memakai
  ValidationExpectations untuk menyisipkan default route yang hilang (CR16).
- File lab dihasilkan pada direktori run baru. Seluruh template dirender ke
  memori terlebih dahulu; output eksisting, termasuk yang kosong/symlink,
  ditolak. Error model/template/filesystem menghasilkan RenderError. Kegagalan
  I/O meninggalkan berkas parsial untuk diagnosis dan tidak mengembalikan
  LabBundle. Caller harus memakai run directory baru saat mengulang, dan hanya
  meneruskan bundle yang berhasil dikembalikan ke manager.
- Label fixture golden dipertahankan hanya pada referensi manual. Hasil render
  memakai twinci.source=rendered dan twinci.node per node agar pengumpulan bukti
  manual golden tidak keliru memilih lab hasil pipeline. Label Containerlab
  resmi untuk manager P3 tetap dibuat oleh runtime.

Unit test membandingkan FRR/daemon/vtysh byte per byte dengan kandidat manual,
serta seluruh YAML setelah tiga normalisasi terbatas pada C4. Tersedia test
startup hasil render Linux opt-in di tests/twin/test_renderer.py. Startup FRR,
konvergensi dan routing nyata **belum diverifikasi**; P1 belum mempunyai bukti
runtime, sehingga P2 belum dinyatakan memenuhi DoD integrasi lab.

Build distribusi offline dicoba tetapi tidak dapat me-resolve hatchling karena
cache belum berisi build backend. Paket wheel/template perlu diverifikasi
dengan uv build pada lingkungan berjaringan; jangan mengklaim build lulus.
Rujukan: [Jinja API](https://jinja.palletsprojects.com/en/stable/api/) dan
[environment topologi Containerlab](https://containerlab.dev/manual/topo-def-file/#environment-variables).

### 12.11 Implementasi P4 — orchestrator dan StageTimer

Branch yang dituju `feat/pipeline-orchestrator`. File timing.py dan
orchestrator.py mengimplementasikan algoritma bagian 6 melalui Protocol C3 yang
sudah ada, tanpa menduplikasi StageTiming, mengubah model, atau mengambil alih
fetcher/reporter/queue/probe/validator/sampler/writer milik edo/manu.

**Ketentuan dari desain yang diterapkan:** metadata PipelineJob disalin utuh;
queue_wait memakai waktu ingress; seluruh stage utama berurutan; timeout
konvergensi tetap diteruskan ke validate dengan expectations independen; laporan
ERROR mempertahankan convergence yang sudah diukur tanpa mengarang hasil.
ProbeFactory berada di sela deploy dan convergence (current_stage=None), bukan
ditambahkan ke waktu deploy. Reporter dijalankan setelah report lokal tersedia
jika disk mengizinkan, dan cleanup/finalisasi memakai finally bersarang.

**Pelengkap implementasi untuk review tim:**

- StageTimer memakai monotonic duration dan timestamp UTC, record untuk interval
  queue yang sudah lewat, lock untuk pembacaan stage aktif/timings, serta menolak
  stage bertumpuk. Snapshot timings tidak dapat memutasi data internal timer.
- Semua dependency wajib diberikan secara eksplisit; tidak ada implementasi
  default yang melaporkan sukses. Sebuah instance menserialkan pemanggilan run;
  C7 tetap mengharuskan satu worker/instance layanan pada host. P4 menolak mode
  baseline sebelum fetch/deploy; P5/M6 memakai runner tersendiri.
- Lab retained atau cleanup gagal menjadi pending_cleanup pada instance;
  pemanggilan run berikutnya menghasilkan ERROR sebelum fetch/deploy agar tidak
  memulai twin kedua. Snapshot target dapat dibaca, tetapi hanya
  cleanup_pending_lab() yang berhasil menjalankan destroy target tersebut yang
  membuka penahan. Operasi pemulihan tidak otomatis dan kegagalan mempertahankan
  target. Riwayat hasil run lama tidak ditulis ulang. Ini penahan dalam memori,
  bukan registry lintas proses/restart; I1 harus memeriksa resource host sebelum
  menghidupkan worker baru. Metode ini melengkapi class P4, bukan mengubah
  Protocol LabManager atau menambah platform antrean/database.
- Settings disalin saat konstruksi, tanpa membuka koneksi atau membuat folder.
  Setiap run membuat folder secara eksklusif. ID lowercase kanonik dipakai
  langsung, selain yang berawalan encoded-. ID lain/berawalan reserved tersebut
  di-encode penuh sebagai encoded-<UTF8-hex> untuk path dan nama lab. Tidak ada
  pemotongan ID; run_id pada model serta korelasi tetap asli. Penolakan folder
  yang sudah ada menghasilkan ERROR tanpa menimpa artefak atau deploy ulang.
- report.json berisi ValidationReport; run.json awal/final berisi PipelineRun
  lengkap. Penulisan memakai temporary file dalam direktori yang sama, flush,
  fsync dan os.replace. File sumber lab/evidence lain tidak dihapus. Snapshot
  final ditulis sesudah upaya cleanup/sampler/writer; jika gagal, error terlihat
  pada return/API/log dan snapshot lama mungkin masih running. Jangan menyatakan
  persistensi final berhasil hanya karena file snapshot awal masih tersedia.
- Reporter menerima snapshot running dengan verdict yang sudah tersedia,
  sebelum hasil reporting/cleanup diketahui. Keluaran ReportingOutcome divalidasi;
  not_attempted/None dari pemanggilan report dianggap kegagalan pelaporan.
  Partial/skipped_targets diteruskan tanpa diubah menjadi verdict ERROR.
  Tidak ada write-back kedua hanya untuk mengubah status cleanup di NetBox.
- Writer menerima snapshot done dan timings/samples yang sudah terkumpul.
  Timestamp finished_at otoritatif ditetapkan setelah upaya writer, sebelum
  simpan final. Urutan writer: samples, timings, result; exception biasa pada satu
  writer tidak melewati writer berikutnya. Snapshot/deep copy mencegah komponen
  mengubah hasil/korelasi otoritatif. Hasil run.json/return menjadi acuan final,
  termasuk error yang terjadi ketika write_result atau persistensi gagal.
- Error sampling dan penyimpanan lokal dicatat pada metrics_error bersama error
  writer, dengan label sumber seperti persistence.run.json. Ini usulan penggunaan
  field diagnostik yang sudah ada; tidak menambah field kontrak. Kegagalan start
  sampler tidak membatalkan validasi, tetapi stop tetap dicoba untuk start parsial.
  Sampel run lain ditolak/discard seluruh batch; statistik kosong ditangani M4.
- Clock skew negatif tidak dipaksa menjadi angka nol: queue_wait dihilangkan
  dan/atau time_to_validation_s null, dengan metrics_error. Verdict routing tidak
  diubah oleh kegagalan pengukuran. Time to validation berhenti setelah upaya
  report, termasuk report gagal; tidak mencakup teardown.
- Exception biasa fase fetch sampai validate menghasilkan ERROR; reporter,
  cleanup, metrik, dan persistensi mempunyai kanal error masing-masing. Jika
  validator mengembalikan ERROR dengan checks parsial, hasil itu dipertahankan.
  Jika validator melempar sebelum hasil tersedia, checks kosong (tidak dibuat
  hasil parsial fiktif). Report harus memakai convergence yang benar-benar
  diukur. Interrupt/SystemExit tidak ditelan; cleanup/finalisasi tetap diupayakan
  melalui finally sebelum kontrol diteruskan ke caller.

P4 diuji tanpa NetBox/Docker lewat fake yang hanya berada di tests/unit.
Pengujian tambahan memakai renderer P2 dan JobQueue E5 asli dengan komponen lain
palsu untuk memeriksa kompatibilitas, bukan membuktikan pipeline nyata. Sumber
implementasi timing/persistensi: [monotonic](https://docs.python.org/3.12/library/time.html#time.monotonic),
[Lock](https://docs.python.org/3.12/library/threading.html#lock-objects), dan
[os.replace](https://docs.python.org/3.12/library/os.html#os.replace).
Integrasi I1 masih membutuhkan E4 dan M1–M4 serta pembuktian lingkungan P1/P2/P3.
Tidak ada klaim kontrak sudah disetujui atau pipeline end-to-end sudah lulus.

## Referensi

- Dokumen sumber: "Network Automation Research" (OJSDN topik 1), Topic 23: NetBox-to-Containerlab CI
- NetBox release notes: https://netboxlabs.com/docs/netbox/release-notes/
- NetBox webhook dan Event Rule: https://netboxlabs.com/docs/netbox/integrations/webhooks/ dan https://netboxlabs.com/docs/netbox/models/extras/webhook
- NetBox REST API (token v2): https://netboxlabs.com/docs/netbox/integrations/rest-api/
- NetBox `ENFORCE_GLOBAL_UNIQUE`: https://netboxlabs.com/docs/netbox/configuration/miscellaneous
- netbox-docker releases: https://github.com/netbox-community/netbox-docker/releases
- netbox-docker plugin: https://github.com/netbox-community/netbox-docker/wiki/Using-Netbox-Plugins
- netbox-bgp kompatibilitas: https://github.com/netbox-community/netbox-bgp/blob/develop/COMPATIBILITY.md
- pynetbox: https://github.com/netbox-community/pynetbox dan https://netboxlabs.com/docs/sdks/pynetbox/release-notes
- Containerlab release notes: https://containerlab.dev/rn/0.79/
- wsl-containerlab: https://github.com/srl-labs/wsl-containerlab
- FRRouting releases: https://frrouting.org/release/


### 12.12 Implementasi P5: baseline Ansible pada target persisten (draf review)

**Ketentuan dari dokumen awal:** P5 milik ponso, bergantung P2/P3/M4. Baseline
mengambil NetBox melalui E3, merender konfigurasi P2, lalu mendorongnya melalui
Ansible community.docker ke lab produksi simulasi yang tetap menyala. Tidak ada
validasi routing atau write-back. DoD tetap satu skenario nyata dengan timing
stage_timings.csv bermode baseline_ansible; unit test tidak menggantikan DoD itu.

**Pelengkap yang diimplementasikan, belum disetujui/dibekukan tim:**

- Lokasi kode: src/twinci/baselines/{ansible,runner}.py dan
  experiments/baselines/ansible/{apply.yml,ansible.cfg,requirements.yml,control.py}.
  Tidak menambah implementasi sampler/writer M4, probe atau validator manu.
- Model baru BaselineTarget(schema_version=SCHEMA_VERSION, handle: LabHandle,
  initial_topology: Topology, initial_bundle: LabBundle), dengan identitas lab,
  path topologi, nama node/container dan direktori konfigurasi yang konsisten.
  check_candidate(candidate: Topology) menolak perubahan fisik nodes/links,
  menerima konfigurasi loopback/ASN/IP/default originate pada target yang sama.
  Ini pembatasan baseline P5, bukan pembatasan IR atau ekspektasi C12. Pipeline
  tetap mendukung skenario valid menambah node; dukungan baseline struktural
  belum diklaim. Ekspektasi tidak dipatok ulang ke golden.
- prepare_target(topo, renderer, lab, applier, out_dir, lab_name) -> BaselineTarget
  membuat output privat P2, menandai twinci.baseline=ansible, menghapus hanya bind
  frr.conf sehingga file tersebut berada di writable container layer, deploy dan
  bootstrap Ansible. daemons/vtysh.conf tetap read-only. Tidak menulis konfigurasi
  manual P1. Identitas dan konfigurasi awal disimpan pada target.json.
  Exception bootstrap termasuk deploy parsial sebelum handle selalu mencoba
  destroy(handle atau bundle); kegagalan cleanup ditambahkan sebagai exception
  note. Setelah sukses, ownership target berpindah ke pengendali eksperimen.
- AnsibleConfigApplier(playbook: Path, *, binary="ansible-playbook",
  timeout_s=300, runner=None).apply(bundle: LabBundle, target: BaselineTarget,
  work_dir: Path) -> None. Workdir eksklusif berisi inventory, vars, stdout/stderr.
  Subprocess tanpa shell, timeout finite dan inventory lokal eksplisit; inherited
  ANSIBLE_* serta token NetBox/webhook disaring. Playbook memeriksa semua identitas
  container, official labels, marker baseline, state running, mount dan tool
  sebelum menyalin candidate ke /etc/frr/frr.conf. Reload memakai frr-reload.py
  --reload --stdout /etc/frr/frr.conf untuk menghapus perintah lama juga.
  frr.conf hasil renderer biasa read-only sehingga sengaja tidak dipakai sebagai
  mount target baseline. Reload bukan restart/deploy, tidak mempunyai rollback
  otomatis, dan rc=0 tidak menyatakan routing benar. BaselineError memisahkan
  kegagalan operasional ini dari verdict validasi.
- AnsibleBaselineRunner(*, source: TopologySource, renderer: LabRenderer,
  target: BaselineTarget, applier: AnsibleConfigApplier, sampler: ResourceSampler,
  metrics: MetricsWriter, settings: Settings, clock=monotonic, now=utc_now).
  run(job: PipelineJob) -> PipelineRun. Metadata job disalin; hanya mode
  baseline_ansible diterima. Satu instance menserialkan run. PipelineOrchestrator
  P4 tetap menolak mode baseline. Bootstrap/reset/teardown dijalankan terpisah
  di luar pengukuran. Stage aktif berasal dari StageTimer yang sama dengan P4;
  StageTiming tetap hanya di models/metrics.py. Helpers artefak atomik P4/P5
  disatukan pada pipeline/artifacts.py tanpa mengubah Protocol.
- C8: Stage.CONFIG_APPLY="config_apply" ditambahkan khusus baseline. Stage baseline
  adalah api_fetch, render, config_apply; delapan stage pipeline tidak berubah.
  Sampler.start(run_id,timer) sebelum fetch; stop sesudah apply/gagal. Timings
  stage gagal tetap dicatat. Writer write_samples, write_timings, write_result
  dicoba terpisah; batch sampel asing ditolak. Tidak ada queue_wait baseline
  karena controller pengukuran memanggil runner langsung, bukan queue E5.
- C6/C8: PipelineRun.status running -> done tetap status lifecycle. run.error
  menandai kegagalan fetch/render/apply; report selalu null, actual_verdict pada
  CSV harus kosong/null bahkan jika apply gagal. expected_verdict tetap metadata
  skenario. time_to_validation_s=null; durasi apply berasal dari config_apply,
  bukan durasi validasi palsu. ReportingOutcome not_attempted dan cleanup_status
  not_needed karena tidak ada teardown per run. Error sampler/writer/persistensi
  ada pada metrics_error. Writer M4 harus menangani baseline tanpa report; jangan
  mengakses run.report.status tanpa guard. Run JSON/return/log acuan final setelah
  seluruh upaya writer/persistensi, seperti P4.
- KEEP_LAB_ON_FAIL khusus pipeline P4; baseline selalu mempertahankan target di
  setiap run sukses/gagal. Controller harus menghentikan repetisi setelah apply
  gagal, menyimpan log dan mereset target secara eksplisit sebelum melanjutkan.
  Reset lab tidak mereset NetBox. M5 mengoordinasikan reset E2, reset lab, mutasi
  operator dan satu run dengan correlation_id/scenario/repetition yang tepat.
  Jangan gunakan target baseline bersamaan atau ukur pipeline dan baseline pada
  host yang sama secara paralel. Tidak ada lock lintas proses atau database baru.
- Penambahan enum stage adalah perubahan kontrak bersama: SCHEMA_VERSION dan
  SchemaVersion naik 1.1 -> 1.2 (satu konstanta/tipenya di models/base.py).
  Topology, PipelineJob, ValidationExpectations dan fixture sumber memakai 1.2;
  PipelineRun mewarisi envelope job. Versi 1.1 tidak diterima loader 1.2. Simpan
  artefak eksperimen lama dengan versi kodenya; regenerasi IR/ekspektasi masukan,
  jangan sekadar melabel ulang hasil lama. Review edo, ponso, manu wajib sebelum
  merge; kenaikan versi ini belum dianggap persetujuan tim.

**Verifikasi dan dependensi yang tersisa:** requirements.yml mengunci
community.docker 4.8.2; metadata upstream requires_ansible >=2.15 cocok dengan
ansible-core 2.18 pada grup baseline di lockfile. Koleksi tidak dipasang pada
unit CI Windows dan tidak masuk uv.lock (bukan paket Python). FRR 10.7.1 source
menunjukkan reload membandingkan running/candidate dan menghapus perintah lama;
path kandidat tepat /etc/frr/frr.conf menghindari write-back implisit ke file
startup lain. Ini bukti API/sumber, belum bukti image berisi tool dan dapat
menjalankannya. Image/tag/digest tetap perlu pembuktian P1.

Test unit memakai fake berlabel sintetis. Test Linux opt-in
 tests/twin/test_ansible_baseline_live.py memeriksa penggantian loopback, penghapusan
 default originate, container tetap sama/hidup, reset dan cleanup; tidak memakai
 validator atau mengklaim BGP benar. Linux/Ansible/FRR dan CSV M4 belum terbukti;
 DoD P5 belum terpenuhi. Panduan operasional di
 experiments/baselines/ansible/README.md. control.py apply-unmeasured hanya alat
 pemeriksaan penerapan, tidak menghasilkan dataset eksperimen.

**Keputusan untuk review tim:** stage config_apply/schema 1.2 dan null verdict
baseline; versi koleksi; lingkungan pembuktian; perlakuan skenario tambah/hapus
node/link dan kesetaraan target fisik antar metode; batas waktu reset/measurement
serta jumlah repetisi baseline. Rekomendasi awal: gunakan konfigurasi pada target
fisik tetap sampai protokol perubahan fisik disepakati, laporkan skenario yang
belum didukung secara eksplisit, jangan melakukan redeploy tersembunyi.

Rujukan resmi:
- https://github.com/ansible-collections/community.docker/blob/4.8.2/meta/runtime.yml
- https://docs.ansible.com/ansible/latest/collections/community/docker/docker_container_copy_into_module.html
- https://docs.ansible.com/ansible/latest/collections/community/docker/docker_container_exec_module.html
- https://github.com/FRRouting/frr/blob/frr-10.7.1/tools/frr-reload.py


### 12.13 Komposisi runtime ponso dan komponen edo yang tersedia

Ketentuan awal P4/I1 menghubungkan komponen melalui Protocol C3 dan satu worker
C7. Implementasi tambahan di pipeline/composition.py menyambungkan komponen
E3/E4/E5/P2/P3/P4 yang tersedia tanpa mengambil alih M1-M4 milik manu. Semua
keputusan berikut adalah pelengkap implementasi untuk review tim, bukan kontrak
baru yang sudah disetujui. Tidak mengubah signature Protocol/model/CSV/schema 1.2.

- build_pipeline(settings, *, probe_factory: ProbeFactory, validator: Validator,
  sampler: ResourceSampler, metrics: MetricsWriter) -> PipelineOrchestrator.
  Menyalin Settings, memvalidasi kebutuhan NetBox/image dan merakit satu
  NetBoxClient yang digunakan fetcher E3 dan reporter E4. Renderer dan manager
  nyata dibuat dengan image/runs_dir yang sama, bukan fake fallback.
- create_pipeline_app(settings, *, probe_factory, validator, sampler, metrics)
  -> FastAPI. Memvalidasi webhook secret lalu merakit pipeline dan memasang
  orchestrator.run ke lifespan worker create_app E5. app.state.orchestrator
  menyimpan instance yang sama untuk pemulihan lokal pending cleanup P4.
  Tidak membuat endpoint cleanup baru. create_default_app E5 tetap ingress-only;
  bukan entrypoint pipeline lengkap. Satu worker Uvicorn, tanpa reload untuk lab.
- build_ansible_baseline(settings, *, target: BaselineTarget, playbook: Path,
  sampler: ResourceSampler, metrics: MetricsWriter) -> AnsibleBaselineRunner.
  Merakit source E3, renderer P2 dan applier/runner P5 pada target siap pakai.
  Tidak deploy/bootstrap atau reporter/validator. Controller M5 memanggil run(job)
  langsung, dengan mode baseline_ansible; tidak menggunakan antrean pipeline.
- Konstruksi objek tidak menghubungi NetBox, deploy/destroy, sampling, membuat
  direktori run atau memulai worker. Worker hanya mulai saat lifespan app aktif.
  Komponen manu wajib dipasok eksplisit; None/missing tidak diganti hasil sukses.
  Pengendali runtime M1-M4/I1 memasok instance asli setelah implementasinya tersedia.
- Komposisi diuji dengan worker/API E5, fetcher E3 membaca rekaman API, reporter
  E4 menulis melalui transport fake, renderer/P4 asli dan lab/M1-M4 fake berlabel
  sintetis. Termasuk write-back gagal tetapi teardown tetap dijalankan. Ini
  verifikasi wiring, bukan bukti HTTP NetBox/FRR/Docker atau pengukuran nyata.

Sisa implementasi integrasi penuh: pasok M1-M4 asli pada factory oleh pemiliknya
saat I1. Tidak ada implementasi baru M1-M4 di pekerjaan ponso ini. Keputusan
baseline struktural bagian 12.12 tetap terbuka; komposisi tidak mengklaim semua
skenario node/link didukung. Pengujian runtime dan dataset tetap terpisah.

### 12.14 Route default di twin

Container Containerlab mendapat default kernel lewat `eth0` manajemen. Kernel
route memiliki distance 0, sehingga zebra tidak pernah memilih default dari BGP
walaupun `twin_default_originate` bekerja. Akibatnya trafik default di twin
keluar lewat jaringan manajemen, dan twin tidak membuktikan perilaku jaringan
produksi. Kriteria P1 juga mewajibkan route BGP `0.0.0.0/0` yang `selected`.

Keputusan I1:

- Template P2 dan golden lab P1 menjalankan `ip route del default` lewat `exec`
  Containerlab pada setiap node. `docker exec` (probe M1) dan akses manajemen
  on-link tidak memerlukan default route.
- Check `default_route` (M2) mewajibkan default BGP yang `selected` pada setiap
  target. Default BGP yang kalah dari protokol lain, termasuk kernel, adalah FAIL.
- Rekaman `fixtures/frr_outputs/` direkam ulang dari golden lab Containerlab
  dengan perubahan ini.

Verifikasi Containerlab 0.79.0: r2, r3, r4 memasang default `proto bgp` di
kernel; validasi live 5/5; smoke I1 34 check PASS; CR16 tetap FAIL.

### 12.15 Hasil integrasi I1

Smoke test sesuai dokumen sumber lulus di host Linux native (8 Desember 2026):
`operator` mengubah satu IP, webhook E6 masuk ke ingress E5, orchestrator P4
menjalankan fetch E3, render P2, deploy P3, konvergensi M3, empat check M2,
write-back E4, lalu teardown P3 tanpa sisa. Runner M5 memberi CR01 PASS, CR07
FAIL dan CR16 FAIL. Rincian, waktu stage, dan temuan ada di bagian Integrasi I1
README.

Perbaikan dari I1: adapter inspect P3 (`inspect --all` sebagai pengganti
`inspect --name` yang keluar 1 untuk lab yang belum ada) dan keputusan 12.14.
Bentrok subnet manajemen `172.20.20.0/24` dengan network Docker lain adalah
masalah host, bukan kode, dan diselesaikan dengan menghentikan proyek lain
selama uji. Sisa untuk X1: mesin acuan, 20 skenario × 5 repetisi, dan baseline.

