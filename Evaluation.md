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

| ID | Program | Original | σ | Transformed | σ | Overhead% |
|:---|:--------|:---------|:--|:------------|:--|:---|
| 1 | Nginx | 1,712.26 MB/s | 28.38 | 1,718.42 MB/s | 34.06 | **−0.36** |
| 2 | Lighttpd | 28.94 MB/s | 0.10 | 29.38 MB/s | 0.09 | **−1.52** |
| 3 | Redis (SET) | 18,301.31 req/s | 1,055.25 | 18,125.28 req/s | 1,093.76 | **0.96** |
|   | Redis (GET) | 22,566.16 req/s | 466.65 | 22,394.29 req/s | 528.61 | **0.76** |
| 4 | Memcached | 71.23 kOps/s | 2.67 | 69.28 kOps/s | 4.08 | **2.74** |
| 5 | SQLite3 | 222.47 kRows/s | 2.29 | 234.45 kRows/s | 2.88 | **−5.38** |
| 6 | ProFTPD (Down) | 1,693.85 MB/s | 31.84 | 1,655.85 MB/s | 26.15 | **2.24** |
|   | ProFTPD (Up) | 280.25 MB/s | 9.08 | 284.02 MB/s | 4.77 | **−1.35** |
| 7 | libsndfile | 482.50 MB/s | 4.02 | 505.53 MB/s | 4.15 | **−4.77** |
| 8 | libtiff | 1,210.50 MB/s | 9.40 | 1,209.83 MB/s | 11.01 | **0.06** |
| 9 | libjpeg-turbo | 95.95 MPix/s | 1.06 | 99.05 MPix/s | 0.55 | **−3.23** |
| 10 | tcpdump | 2,010.74 kPkt/s | 39.50 | 1,974.18 kPkt/s | 7.59 | **1.82** |
| 11 | tinyxml2 | 100.00 MB/s | 0.54 | 100.11 MB/s | 0.53 | **−0.11** |
| 12 | ninja (No-op build) | 7.23 ms | 0.41 | 7.30 ms | 0.22 | **0.97** |
| 13 | leveldb (fillseq) | 2.671 µs/op | 0.083 | 2.644 µs/op | 0.052 | **−1.01** |
| 14 | UPX (packing) | 1.218 MB/s | 0.041 | 1.206 MB/s | 0.029 | **0.99** |
| 15 | Poppler (pdftotext) | 31.7 ms | 2.1 | 31.2 ms | 5.6 | **−1.58** |
| 16 | spdlog (null sink) | 184.7 ms | 4.3 | 185.2 ms | 1.7 | **0.27** |
| 17 | fltk (fluid) | 89.1 ms | 1.8 | 90.0 ms | 1.1 | **1.01** |
| 18 | SoPlex | 423.1 ms | 12.7 | 414.6 ms | 23.0 | **−2.01** |
| 19 | muduo | 485.07 MB/s | 13.22 | 493.11 MB/s | 11.79 | **−1.66** |
| 20 | featherpad | 12.3 ms | 0.8 | 12.1 ms | 0.4 | **−1.63** |

> **σ**: Standard deviation across 20 measurement iterations.
> **Overhead%**: Positive values indicate slowdown, negative values indicate speed-up. For throughput metrics (MB/s, req/s, kOps/s, kRows/s, MPix/s, kPkt/s) it is `(Original − Transformed) / Original × 100`; for time metrics (ms, µs/op — ninja, leveldb, Poppler, spdlog, fltk, SoPlex, featherpad) it is `(Transformed − Original) / Original × 100`.

