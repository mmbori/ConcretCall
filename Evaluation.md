# Evaluation Benchmark Suite

This package contains the benchmark scripts, configurations, and results for evaluating the performance overhead of the context concretization transformation on the twenty real-world applications used in the paper.

## Environment

- **OS**: Ubuntu 22.04.5 LTS (64-bit)
- **CPU**: Intel(R) Core(TM) i7-14700H @ 2.10 GHz
- **RAM**: 16 GB
- **Toolchain**: GCC (Ubuntu 22.04 default), Python 3.10.12, Coccinelle 1.3.0, Intel Pin 3.31

## Benchmark Overview

All programs are benchmarked under a single, uniform driver and grouped only by program category. Service and library programs use end-to-end throughput workloads; batch-oriented programs use fixed task-completion (latency) workloads.

| Category | Application | Metric | Methodology |
|----------|-------------|--------|-------------|
| Web Server | Nginx | MB/s | HTTP GET of a static file via `wget` |
| Web Server | Lighttpd | MB/s | HTTP GET via `wrk` |
| In-Memory Storage | Redis | req/s | SET/GET via `redis-benchmark` |
| In-Memory Storage | Memcached | kOps/s | SET/GET via the socket protocol |
| Database | SQLite3 | kRows/s | Bulk INSERT into a `:memory:` database |
| FTP Server | ProFTPD | MB/s | Upload/download via `ftplib` |
| Multimedia | Libsndfile | MB/s | Audio format conversion via `sndfile-convert` |
| Multimedia | Libtiff | MB/s | TIFF copy/conversion via `tiffcp` |
| Multimedia | Libjpeg-turbo | MPix/s | JPEG encoding via `cjpeg` |
| Packet Processing | Tcpdump | kPkt/s | PCAP parsing via `tcpdump -r` |
| XML Processing | tinyxml2 | MB/s | Parse + serialize `utf8test.xml`, 120,000 iterations |
| Build System | Ninja | ms | No-op (null) build on an up-to-date graph |
| Key-Value Store | LevelDB | µs/op | `db_bench` sequential fill (`fillseq`, 1M entries) |
| Executable Packer | UPX | MB/s | Packing a fixed ELF at a fixed compression level |
| PDF Processing | Poppler | ms | Text extraction via `pdftotext` on a fixed PDF |
| Logging Library | spdlog | ms | 1M records emitted to `null_sink_mt` |
| GUI Toolkit | fltk (fluid) | ms | Headless `fluid -c` compile of a fixed `.fl` file |
| LP Solver | SoPlex | ms | Solving a fixed LP instance via `soplex -q` |
| Network Library | muduo | MB/s | Echo ping-pong over loopback via a custom driver |
| Text Editor | featherpad | ms | Process start-up latency (headless via `xvfb`) |

### Common Parameters
- **Warm-up**: 5 iterations (excluded from results)
- **Measurement**: 20 iterations; mean and standard deviation (σ) reported
- **Connection**: localhost (127.0.0.1) to eliminate network latency
- **Batch tools** (Ninja, Poppler, spdlog, fltk, SoPlex, featherpad) report wall-clock task-completion time; LevelDB reports µs/op; muduo reports steady-state echo throughput.

---

## Results Summary

Values are taken directly from the paper's performance evaluation (Table 5).

| ID | Program | Original | σ | Transformed | σ | Δ% |
|:---|:--------|:---------|:--|:------------|:--|:---|
| 1 | Nginx | 1,712.26 MB/s | 28.38 | 1,718.42 MB/s | 34.06 | **+0.36%** |
| 2 | Lighttpd | 28.94 MB/s | 0.10 | 29.38 MB/s | 0.09 | **+1.50%** |
| 3 | Redis (SET) | 18,301.31 req/s | 1,055.25 | 18,125.28 req/s | 1,093.76 | **-0.96%** |
|   | Redis (GET) | 22,566.16 req/s | 466.65 | 22,394.29 req/s | 528.61 | **-0.76%** |
| 4 | Memcached | 71.23 kOps/s | 2.67 | 69.28 kOps/s | 4.08 | **-2.74%** |
| 5 | SQLite3 | 222.47 kRows/s | 2.29 | 234.45 kRows/s | 2.88 | **+5.38%** |
| 6 | ProFTPD (Download) | 1,693.85 MB/s | 31.84 | 1,655.85 MB/s | 26.15 | **-2.24%** |
|   | ProFTPD (Upload) | 280.25 MB/s | 9.08 | 284.02 MB/s | 4.77 | **+1.35%** |
| 7 | Libsndfile | 482.50 MB/s | 4.02 | 505.53 MB/s | 4.15 | **+4.77%** |
| 8 | Libtiff | 1,210.50 MB/s | 9.40 | 1,209.83 MB/s | 11.01 | **-0.06%** |
| 9 | Libjpeg-turbo | 95.95 MPix/s | 1.06 | 99.05 MPix/s | 0.55 | **+3.23%** |
| 10 | Tcpdump | 2,010.74 kPkt/s | 39.50 | 1,974.18 kPkt/s | 7.59 | **-1.82%** |
| 11 | tinyxml2 | 100.00 MB/s | 0.54 | 100.11 MB/s | 0.53 | **+0.11%** |
| 12 | Ninja (no-op build) | 7.23 ms | 0.41 | 7.30 ms | 0.22 | **+0.97%** |
| 13 | LevelDB (fillseq) | 2.671 µs/op | 0.083 | 2.644 µs/op | 0.052 | **-1.01%** |
| 14 | UPX (packing) | 1.218 MB/s | 0.041 | 1.206 MB/s | 0.22 | **-0.99%** |
| 15 | Poppler (pdftotext) | 31.7 ms | 2.1 | 31.2 ms | 5.6 | **-1.58%** |
| 16 | spdlog (null sink) | 184.7 ms | 4.3 | 185.2 ms | 1.7 | **+0.27%** |
| 17 | fltk (fluid) | 89.1 ms | 1.8 | 90.0 ms | 1.1 | **+1.01%** |
| 18 | SoPlex | 423.1 ms | 12.7 | 414.6 ms | 23.0 | **-2.01%** |
| 19 | muduo | 485.07 MB/s | 13.22 | 493.11 MB/s | 11.79 | **+1.66%** |
| 20 | featherpad | 12.3 ms | 0.8 | 12.1 ms | 0.4 | **-1.63%** |

> **σ**: Standard deviation across 20 measurement iterations
> **Δ%**: Difference between transformed and original, i.e. `(transformed − original) / original × 100`.
> For throughput metrics (MB/s, req/s, kOps/s, kRows/s, MPix/s, kPkt/s) higher is better, so a **positive Δ% means faster**. For latency metrics (ms, µs/op — Ninja, LevelDB, Poppler, spdlog, fltk, SoPlex, featherpad) lower is better, so a **negative Δ% means faster**.

---

## Folder Structure

```
evaluation_package/
├── README.md                       # This file
├── benchmark_final.py              # Optional unified driver
│
├── nginx/
│   ├── scripts/
│   │   ├── run_origin.sh
│   │   └── run_transformed.sh
│   ├── assets/web/                 # Static web content
│   └── nginx_bench.conf            # Server configuration (anonymized)
├── lighttpd/
│   ├── scripts/
│   │   ├── run_origin.sh
│   │   ├── run_transformed.sh
│   │   └── generate_test_data.sh   # Test file generator
│   └── config/lighttpd.conf.template
├── redis/
│   ├── scripts/
│   │   ├── run_origin.sh
│   │   └── run_transformed.sh
│   └── config/redis.conf
├── memcached/
│   ├── scripts/
│   │   ├── run_origin.sh
│   │   └── run_transformed.sh
│   └── assets/                     # Test payloads
├── sqlite3/
│   ├── scripts/
│   │   ├── run_origin.sh
│   │   └── run_transformed.sh
│   └── assets/                     # SQL workload files
├── proftpd/
│   ├── scripts/
│   │   ├── run_origin.sh
│   │   └── run_transformed.sh
│   └── config/proftpd.conf.template
├── libsndfile/
│   ├── scripts/
│   │   ├── run_origin.sh
│   │   └── run_transformed.sh
│   └── assets/                     # Audio files (WAV)
├── libtiff/
│   ├── scripts/
│   │   ├── run_origin.sh
│   │   └── run_transformed.sh
│   └── assets/                     # TIFF images
├── libjpeg-turbo/
│   ├── scripts/
│   │   ├── run_origin.sh
│   │   └── run_transformed.sh
│   └── assets/                     # Test images (PPM, BMP)
├── tcpdump/
│   ├── scripts/
│   │   ├── run_origin.sh
│   │   └── run_transformed.sh
│   └── assets/                     # PCAP capture files
├── tinyxml2/
│   ├── scripts/
│   │   ├── run_origin.sh
│   │   └── run_transformed.sh
│   ├── src/tinyxml2_bench.cpp      # Parse + serialize benchmark
│   └── assets/utf8test.xml         # Fixed XML input (120,000 iterations)
├── ninja/
│   ├── scripts/
│   │   ├── run_origin.sh
│   │   └── run_transformed.sh
│   └── README.md                   # Builds Ninja from source; no-op build
├── leveldb/
│   ├── scripts/
│   │   ├── run_origin.sh
│   │   └── run_transformed.sh
│   └── README.md                   # db_bench (fillseq) methodology
├── upx/
│   ├── scripts/
│   │   ├── run_origin.sh
│   │   └── run_transformed.sh
│   └── assets/                     # Fixed ELF used as packing target
├── poppler/
│   ├── scripts/
│   │   ├── run_origin.sh
│   │   └── run_transformed.sh
│   └── assets/                     # Test PDF (generated at runtime)
├── spdlog/
│   ├── scripts/
│   │   ├── run_origin.sh
│   │   └── run_transformed.sh
│   └── src/                        # Null-sink micro-benchmark (synthetic)
├── fltk/
│   ├── scripts/
│   │   ├── run_origin.sh
│   │   └── run_transformed.sh
│   └── assets/                     # Fixed .fl interface-definition file
├── soplex/
│   ├── scripts/
│   │   ├── run_origin.sh
│   │   └── run_transformed.sh
│   └── assets/                     # LP instance (generated at runtime)
├── muduo/
│   ├── scripts/
│   │   ├── run_origin.sh
│   │   └── run_transformed.sh
│   └── README.md                   # Self-contained echo ping-pong driver
├── featherpad/
│   ├── scripts/
│   │   ├── run_origin.sh
│   │   └── run_transformed.sh
│   └── README.md                   # Start-up latency (headless via xvfb)
└── results/
    ├── raw.csv                     # Per-iteration measurements
    └── summary.csv                 # Per-program mean ± σ
```

---

## How to Run

### Prerequisites
1. Build the **original** and **transformed** versions of each target application.
2. Install dependencies:
   - ProFTPD: Python 3 with `ftplib` (standard library)
   - Redis: `redis-benchmark` (bundled with Redis)
   - Lighttpd: `wrk` (HTTP benchmarking tool)
   - tinyxml2: GCC (builds `tinyxml2_bench.cpp` against tinyxml2)
   - Ninja / LevelDB: CMake, Git, GCC (GoogleTest fetched during build)
   - UPX: a built `upx` binary and a fixed ELF target
   - Poppler: `pdftotext` (poppler-utils), Python 3 (PDF generation)
   - spdlog: spdlog headers/source, GCC with C++14
   - fltk: `fluid` (FLTK), `xvfb` for headless runs
   - SoPlex: a built `soplex` binary
   - muduo: muduo source + `libmuduo_net`/`libmuduo_base`, GCC with C++14
   - featherpad: a built `featherpad` binary, `xvfb`
   - Other programs: Python 3.6+, `wget`

### Configuration
For files with the `.template` extension:
1. Copy to the actual config filename (remove `.template`).
2. Replace `$PROJECT_ROOT` with your actual project path.
3. Replace `$USER` with your username.

### Running a Single Program
Every program directory follows the same pattern. Run the original first, then the transformed binary:

```bash
cd <program>/scripts
./run_origin.sh        # benchmarks the original binary
./run_transformed.sh   # benchmarks the transformed binary
```

Each script writes per-iteration values to `results/raw.csv` and a mean ± σ summary to `results/summary.csv`.

### Program-Specific Inputs
Most scripts accept the binary location and workload parameters via environment variables, for example:

```bash
# Redis
REDIS_SERVER_BIN=/path/to/redis-server \
REDIS_BENCH_BIN=/path/to/redis-benchmark \
./run_origin.sh

# tinyxml2 (parse + serialize utf8test.xml, 120,000 iterations)
TINYXML2_BIN=/path/to/tinyxml2_bench \
XML_INPUT=../assets/utf8test.xml \
ITERATIONS=120000 \
./run_origin.sh

# UPX
UPX_BIN=/path/to/upx  TARGET_ELF=../assets/target.elf  LEVEL=9 \
./run_origin.sh

# muduo
MUDUO_SRC=/path/to/muduo  MUDUO_BUILD=/path/to/muduo-build \
./run_origin.sh

# fltk / featherpad (headless)
xvfb-run ./run_origin.sh
```

---

## Notes

- All benchmarks were run on localhost to isolate application performance from network effects.
- Results may vary based on hardware and system load.
- Binary executables are not included; build from source for reproducibility.
- I/O-intensive tests use `/dev/shm` (RAM disk) to reduce variance.
- The environment and the Results Summary above are aligned with the final paper (Intel i7-14700H, 16 GB, Ubuntu 22.04.5; values from Table 5). If your artifact machine differs, update the Environment section accordingly.
- 
