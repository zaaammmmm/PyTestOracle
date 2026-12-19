# Product Requirements Document (PRD): PyTestOracle (`pytest-oracle`)

- **Versi:** 1.1 (Baseline Implementasi — Kontrak Audit Terkunci)
- **Status:** Disetujui untuk Implementasi (XP 6 Iterasi)
- **Bahasa & Target Lingkungan:** Python 3.11+, `pytest`, Git, Linux/macOS/Windows
- **Acuan Tugas Akhir:** _Rancang Bangun Static Analyzer Test Oracle pada Unit Test Python Hasil AI Coding Agent_ (Jalur 2 — Perekayasa Perangkat Lunak, UIN Sunan Kalijaga Yogyakarta)

---

## 1. Ringkasan Produk, Goals, dan Non-Goals

### 1.1 Masalah yang Diselesaikan

_AI coding agent_ (Codex, Copilot Coding Agent, Cursor, Claude Code, Devin) sering menulis kode produksi sekaligus _unit test_ pendukungnya dalam satu _pull request_ (PR). Hilangnya independensi antara penulis kode dan penguji memicu _specification gaming_ (_test theater_): pengujian `pytest` berstatus lulus (_green build_) dan memiliki _code coverage_ tinggi, tetapi asersi (_test oracle_) di dalamnya kosong, dangkal, atau mengandung pola _silent pass_ khas Python.

### 1.2 Goals (Tujuan Produk)

1. Menyediakan penganalisis statis berbasis modul standar `ast` Python tanpa mengimpor atau mengeksekusi kode repositori target (_zero-execution safety_) dan tanpa memanggil LLM.
2. Memfokuskan pemeriksaan pada fungsi uji baru atau berubah (`changed-tests`) berdasarkan `git diff`, lalu menautkannya dengan fungsi/metode produksi yang ikut berubah (_diff-paired target resolution_).
3. Mengidentifikasi 8 indikator kelemahan _test oracle_ (**W01–W08**) secara deterministik, menghasilkan rentang skor **`[OWI_min, OWI_max]`** per fungsi uji, serta melaporkan keterbatasan analisis statis secara eksplisit melalui status **`unknown`**.
4. Menyediakan satu antarmuka utama **Zero-Argument Smart CLI (`pytest-oracle`)** dengan dua mode operasi (_Zero-Config_ dan _Spec-Driven_ berbasis `criteria.yaml`) yang menghasilkan laporan **Rich CLI**, **OASIS SARIF v2.1.0**, **Markdown**, dan **JSON**, siap dipasang pada `pre-commit` hook dan GitHub Actions.

### 1.3 Non-Goals (Batas Tegas di Luar Cakupan)

- **Tidak membangun peladen LSP atau ekstensi IDE** (VS Code/Cursor) — ditempatkan sebagai pengembangan lanjutan.
- **Tidak mengeksekusi `pytest`, tidak mengimpor modul pengguna, dan tidak menggunakan LLM** saat analisis berlangsung.
- **Bukan _test generator_ dan tidak memodifikasi berkas pengguna** (_read-only static analyzer_).
- **Tidak membangun _cross-file call graph_ atau _type checker_ penuh:** penelusuran _helper_ dibatasi maksimal 1 lapis fungsi lokal di berkas uji yang sama; pola dinamis (`getattr`), dekorator berlapis, atau _helper_ lintas modul langsung dilaporkan sebagai `unknown`.
- **Tidak mendukung gaya `unittest.TestCase` (`self.assert*`) atau `Hypothesis`:** jika ditemukan, ditandai `unknown`.
- **Tidak menjalankan _mutation testing_ dinamis (`mutmut`/`Cosmic Ray`)** dalam alur produk maupun evaluasi inti.

---

## 2. Alur Pengguna dan Integrasi

| Aktor / Saluran                | Cara Pemanggilan                                               | Luaran yang Diharapkan                                                                                        |
| ------------------------------ | -------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------- |
| **Pengembang Lokal**           | Menjalankan `pytest-oracle` di akar proyek                     | Tabel `Rich` berwarna berkoordinat baris + rentang `[OWI_min, OWI_max]` + saran perbaikan singkat             |
| **AI Coding Agent (Terminal)** | Menjalankan `pytest-oracle --format json` atau `pytest-oracle` | Keluaran terstruktur + _exit code_ deterministik (`0`/`1`/`2`) sebagai umpan balik perbaikan                  |
| **Git `pre-commit` Hook**      | Otomatis berjalan saat `git commit` pada berkas uji berubah    | Memblokir komit (`exit code 1`) bila `OWI_min >= threshold` atau W08 `uncovered`                              |
| **GitHub Actions (CI/PR)**     | `pytest-oracle --format sarif --output results.sarif`          | Gagal pipa CI sesuai kebijakan + anotasi peringatan langsung di baris _Pull Request_ via GitHub Code Scanning |

---

## 3. Kebutuhan Fungsional (`FR-01` s.d. `FR-06`)

Pemetaan 1-ke-1 terhadap 6 _User Stories_ dan 6 iterasi rilis _Extreme Programming_ (XP):

- **FR-01 (`US-01` / Iterasi 1) — Zero-Argument Smart CLI & Konfigurasi:**
  - Menjalankan `pytest-oracle` tanpa argumen wajib akan mendeteksi akar repositori Git, mencari `merge-base` terhadap cabang utama (`main`/`master`, dengan _fallback_ perubahan _working tree_ / `HEAD~1` saat berada di cabang utama), membaca perubahan _working tree_ (_staged_ + _unstaged_ + berkas uji _untracked_ via `git ls-files --others --exclude-standard`), dan memuat `[tool.pytest_oracle]` dari `pyproject.toml` bila tersedia.
  - Menyediakan _flag override_ minimal berbasis `argparse` stdlib: `--base <ref>`, `--paths <path...>`, `--cached`, `--criteria <file>`, `--format <rich|json|sarif|md>`, `--output <file>`, `--threshold <0-100>`, dan `--all` (pindai penuh tanpa filter `git diff` untuk uji korpus). Pada alur `pre-commit`, dukungan `--paths` atau `--cached` memastikan perubahan _unstaged_ tidak memblokir komit bersih.
- **FR-02 (`US-02` / Iterasi 2) — Ekstraktor `changed-tests` & _Diff-Paired Target Resolution_:**
  - Membaca `git diff` via `subprocess.run(["git", ...], shell=False, timeout=10)` dan memilih fungsi/metode `test_*` (`ast.FunctionDef` dan `ast.AsyncFunctionDef`, termasuk metode pada kelas pytest `Test*` non-`unittest.TestCase`) yang rentang baris AST-nya beririsan dengan baris tambah/ubah (atau seluruh baris `1..EOF` untuk berkas uji _untracked_). Penelusuran AST berhenti pada batas nested `FunctionDef`/`AsyncFunctionDef`/`ClassDef` kecuali _helper_ lokal 1 lapis yang benar-benar dipanggil.
  - Mengekstrak simbol fungsi/metode produksi yang berubah pada `diff` yang sama (termasuk mem-parse AST berkas produksi berubah untuk mendeteksi target _non-void_), lalu mencocokkannya ke pemanggilan di dalam fungsi uji melalui `import` langsung, alias modul, pemanggilan langsung, pemanggilan metode `obj.method()` bila kelas/modul target diimpor, dan _helper_ lokal 1 lapis di berkas yang sama.
- **FR-03 (`US-03` / Iterasi 3) — Mesin Aturan AST Dasar (W01–W05):**
  - Mendeteksi W01 (_No Oracle_), W02 (_Constant/Tuple Assert_), W03 (_Shallow Check_), W04 (_Unverified Target_), dan W05 (_Tautology Indicator_) beserta status `unknown` dan koordinat baris/kolom AST.
- **FR-04 (`US-04` / Iterasi 4) — Mesin Aturan Lanjutan (W06–W07), Deduplikasi, & Kalkulator OWI:**
  - Mendeteksi W06 (_Broken Mock / Over-Mocking_) dan W07 (_Swallowed Oracle_).
  - Menerapkan deduplikasi penalti berbasis simpul AST dan menghitung rentang `[OWI_min, OWI_max]` per fungsi uji.
- **FR-05 (`US-05` / Iterasi 5) — Operasi Dua Tingkat & Evaluator Suite W08:**
  - **Mode _Zero-Config_:** Aktif otomatis bila `criteria.yaml` tidak ditemukan; W08 berstatus `skipped`.
  - **Mode _Spec-Driven_:** Aktif saat `criteria.yaml` tersedia dan valid; memetakan kriteria melalui daftar `tests: [...]` pada YAML **dan/atau** dekorator `@pytest.mark.criteria("AC-XX")` di fungsi uji, lalu mengevaluasi W08 secara sadar-_oracle_. Evaluasi W08 bersifat _suite-level_ sehingga memindai seluruh berkas uji sesuai `test_patterns` (terlepas dari filter `git diff`) agar pengujian lama yang tidak berubah pada PR tidak salah berstatus `uncovered`, sementara laporan OWI per fungsi tetap terfokus pada `changed-tests`.
- **FR-06 (`US-06` / Iterasi 6) — Pelaporan Multi-Format, _Quality Gate_, & Integrasi:**
  - Menghasilkan keluaran **Rich CLI**, **OASIS SARIF v2.1.0** (tervalidasi skema resmi OASIS, URI relatif POSIX), **Markdown**, dan **JSON** (tanpa _timestamp_ waktu jalan bawaan, dengan pengurutan deterministik pada berkas, fungsi, temuan, dan kriteria).
  - Menyediakan berkas `.pre-commit-hooks.yaml` dan contoh alur kerja `.github/workflows/pytest-oracle.yml` (dengan `actions/checkout` `fetch-depth: 0`).

---

## 4. Kontrak Teknis Inti

### 4.1 Skema Konfigurasi Minimal

**`pyproject.toml` (semua kolom opsional):**

```toml
[tool.pytest_oracle]
base_branch = "main"          # auto-detect main/master bila kosong
threshold = 50                # exit code 1 bila OWI_min >= threshold
test_patterns = ["tests/**/test_*.py", "tests/**/*_test.py"]
criteria_file = "criteria.yaml"
format = "rich"               # rich | json | sarif | md
```

**`criteria.yaml` (opsional, memicu Mode _Spec-Driven_, divalidasi dengan Pydantic v2):**

```yaml
version: 1
criteria:
  - id: AC-01
    kind: normal # normal | boundary | negative
    description: "Diskon 10% untuk harga valid"
    oracle_kind: value # value | exception | type_or_presence
    tests: ["test_discount_valid"] # opsional; bisa digabung dengan @pytest.mark.criteria("AC-01")
  - id: AC-02
    kind: negative
    description: "Harga negatif melempar ValueError"
    oracle_kind: exception
```

### 4.2 Skema Data Kanonik (`models.py`)

Seluruh _formatter_ (`Rich`, `SARIF 2.1.0`, `Markdown`, `JSON`) membaca satu struktur data kanonik:

- `Finding`: `rule_id: str`, `file: str`, `func_name: str`, `lineno: int`, `end_lineno: int`, `col_offset: int`, `confidence_q: float` (`1.0 | 0.6 | 0.3`), `status: Literal["certain", "unknown"]`, `reason: str`, `node_key: str`
- `FunctionReport`: `file: str`, `func_name: str`, `lineno: int`, `paired_targets: list[str]`, `findings: list[Finding]`, `owi_min: float`, `owi_max: float`, `has_unknown: bool`
- `CriteriaResult`: `id: str`, `kind: Literal["normal", "boundary", "negative"]`, `status: Literal["covered", "partial", "uncovered", "unknown", "skipped"]`, `linked_tests: list[str]`, `reason: str`
- `Report`: `mode: Literal["zero-config", "spec-driven"]`, `base_ref: str`, `threshold: float`, `functions: list[FunctionReport]`, `criteria_results: list[CriteriaResult]`, `exit_code: Literal[0, 1, 2]`

### 4.3 Spesifikasi Operasional Aturan AST (W01–W08)

| Kode    | Bobot `[W_r, C_r]` & Tipe         | Pemicu Statis AST                                                                                                                                                                                                                                                        | Contoh Positif (Kena)                                                              | Contoh Negatif (Aman)                                                              | Kondisi `unknown`                                                                       |
| ------- | --------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------- |
| **W01** | `[70, 70]` Biner                  | Tubuh `test_*` (dan _helper_ lokal 1 lapis) tidak memuat `ast.Assert`, `pytest.raises`, `pytest.warns`, `ast.Call` ke `*.assert_*()`, atau `pytest.fail()` di dalam blok `ast.If`/`ast.Try`.                                                                             | `def test_a(): calc(10)` atau `def test_b(): pytest.fail("TODO")`                  | `assert calc(10) == 20` atau `with pytest.raises(ValueError): calc(-1)`            | Memanggil _helper_ lintas modul, _fixture_ kustom, atau `unittest.TestCase`.            |
| **W02** | `[65, 65]` Proporsional           | Pada `ast.Assert`: `isinstance(node.test, ast.Tuple)` non-kosong, `ast.Constant` bernilai _truthy_ (`assert True`), atau `ast.Compare` antar-literal identik (`assert 1 == 1`).                                                                                          | `assert (calc(10) == 20, "salah")` atau `assert True`                              | `assert (a, b) == (1, 2)` (`ast.Compare`) atau `assert calc(10) == 20, "salah"`    | Ekspresi dinamis tak terevaluasi (`assert eval(expr)`).                                 |
| **W03** | `[25, 30]` Proporsional           | `ast.Assert` hanya mengecek `is not None`/`!= None` (`Q=1.0`), `pytest.raises(Exception)`/`BaseException` tanpa `match=` (`Q=1.0`), `isinstance(...)` atau `len(x) > 0` (`Q=0.6`), atau variabel mentah `assert res` (`Q=0.3`).                                         | `assert res is not None` atau `with pytest.raises(Exception): parse("")`           | `assert res == 90` atau `with pytest.raises(ValueError, match="neg"): parse("-1")` | Kriteria di `criteria.yaml` menetapkan `oracle_kind: type_or_presence`.                 |
| **W04** | `[40, 40]` Biner                  | Simbol target produksi yang berubah pada `git diff` dipanggil di `test_*` (fungsi via `import`/alias atau metode kelas `obj.method()` saat kelas/modul diimpor; nama metode generik ambigu -> `Q=0.6` atau `unknown`), tetapi nilai baliknya dibuang (`ast.Expr(Call)`) atau variabel penampungnya tidak dipakai di simpul _oracle_ mana pun (pelacakan lokal 1 tingkat). | `res = discount(100); assert 1 + 1 == 2`                                           | `res = discount(100); assert res == 90`                                            | Target dipanggil via `getattr`/_fixture_, atau `res` dikirim ke _helper_ eksternal.     |
| **W05** | `[35, 35]` Proporsional           | Pada `ast.Assert` (`==`/`is`): `ast.dump(left) == ast.dump(right)` (`assert x == x`, `assert calc(1) == calc(1)`). _(Kontrak baku PRD; sengaja tidak membandingkan salinan rumus `BinOp` return target agar bebas false positive — disinkronkan pada naskah BAB III/IV)._ | `assert calc(10) == calc(10)` atau `assert res == res`                             | `assert discount(100) == 90`                                                       | Sisi ekspektasi berasal dari variabel antara hasil transformasi kompleks.               |
| **W06** | `[50/30, 50]` Biner per subaturan | **(a) `W06a` (`W=50`):** `ast.Expr(Attribute("assert_called*"))` tanpa `()`; **(b) `W06b` (`W=50`):** `patch`/`monkeypatch.setattr` menggantikan target produksi berubah di _diff_; **(c) `W06c` (`W=30`):** hanya memeriksa _mock_ padahal target _non-void_ (terbukti dari AST berkas produksi memiliki `ast.Return` bernilai selain `None` atau anotasi return non-`None`; bila tidak teresolusi -> `unknown`). Total penalti keluarga W06 dibatasi `C_W06 = 50`. | `mock_db.save.assert_called_once` atau `monkeypatch.setattr(mod, "discount", ...)` | `mock_mailer.send.assert_called_once_with("a@b.com")` (dependensi eksternal)       | Target string `patch(f"{pkg}.{name}")` dirakit secara dinamis.                          |
| **W07** | `[65, 65]` Proporsional           | `ast.Assert` atau `pytest.raises` berada di dalam `ast.Try.body`, sementara `except:` / `Exception` / `BaseException` / `AssertionError` tidak memuat `ast.Raise`.                                                                                                       | `try: assert calc(10) == 20` diikuti `except Exception: pass`                      | `except AssertionError: log(); raise`                                              | Penangkapan eksepsi dibungkus dekorator atau _context manager_ eksternal.               |
| **W08** | Non-OWI (Tingkat Suite)           | Aktif di Mode _Spec-Driven_ untuk seluruh kriteria (`normal`, `boundary`, `negative`) dengan pencocokan `tests: [...]` mendukung format `test_x`, `Class.test_x`, atau `path/file.py::test_x`: `covered` (tertaut fungsi bebas W01/W07; khusus `negative` wajib memuat `raises`/`warns`/`fail` bersyarat), `partial` (tertaut tapi `OWI_min > 0`), `uncovered` (tak tertaut atau kena W01/W07). Hanya `boundary`/`negative` berstatus `uncovered` yang memicu `exit code 1`. | Kriteria `AC-02 (negative)` tanpa fungsi uji atau tertaut fungsi tanpa `assert`    | Kriteria `AC-02` tertaut `test_neg` dengan `with pytest.raises(ValueError)`        | Pemetaan kriteria atau fungsi uji berstatus `unknown`. (Mode _Zero-Config_: `skipped`). |

### 4.4 Rumus OWI, Deduplikasi, dan Kebijakan _Quality Gate_

Untuk setiap fungsi uji `t`:

```text
OWI_t = min(100, Σ P_{t,r})
Biner (W01, W04):               P_{t,r} = min(C_r, W_r × Q_{t,r})
Subaturan Biner (W06):          P_{t,W06} = min(50, Σ W_sub × Q_sub)  # W06a=50, W06b=50, W06c=30
Proporsional (W02,W03,W05,W07): P_{t,r} = min(C_r, (W_r / N_oracle) × Σ Q_i)
```

- `N_oracle` (`total_simpul_oracle`) adalah himpunan eksplisit simpul _oracle_ pada fungsi uji `t` (dan _helper_ lokal 1 lapis yang dipanggil): `ast.Assert`, `with pytest.raises(...)`/`pytest.warns(...)`, pemanggilan `*.assert_*()`, dan `pytest.fail()` di dalam blok `ast.If`/`ast.Try`. Ketika seluruh temuan pada aturan `r` memiliki `Q_i` seragam, rumus proporsional di atas ekuivalen dengan `W_r × (k / N_oracle) × Q`, namun tetap terdefinisi untuk campuran temuan `certain` dan `unknown`.
- `Q_i` = `1.0` (bukti tinggi), `0.6` (sedang), `0.3` (rendah).
- Untuk temuan `status == "unknown"`, kontribusi `Q_i = 0.0` pada `OWI_min` dan `Q_i = 1.0` pada `OWI_max`.
- **Aturan Deduplikasi:**
  1. Kehadiran **W01** menolkan penalti **W04** pada fungsi yang sama.
  2. Satu simpul _oracle_ yang sama (`node_key`) hanya menerima satu penalti tertinggi berdasarkan prioritas: **`W07 > W02 > W06 > W05 > W03`**.
  3. Fungsi uji yang seluruh _oracle_-nya tertelan eksepsi dikenai **W07** tanpa memicu **W01**.
- **Contoh Hitung Manual:**
  - _Kasus 1 (Certain):_ 2 `assert` — baris 1 kena W02 (`E=0.5, Q=1.0 -> P=32.5`), baris 2 kena W03 (`E=0.5, Q=1.0 -> P=12.5`) => **`OWI = [45.0, 45.0]`** (`< 50` -> Warning, `exit 0`). Jika hanya ada baris 1 (`E=1.0`), `OWI = [65.0, 65.0]` (`>= 50` -> Fail, `exit 1`).
  - _Kasus 2 (Unknown):_ Memanggil `external_helper.verify(res)` (W01 `unknown`) => **`OWI = [0.0, 70.0]`** -> Warning (`exit 0`).
- **Kebijakan _Quality Gate_ (`exit_code`):**
  - `0`: Seluruh fungsi uji memiliki `OWI_min < threshold` dan tidak ada W08 `uncovered`.
  - `1`: Minimal satu fungsi uji memiliki `OWI_min >= threshold` **atau** minimal satu kriteria `boundary`/`negative` pada Mode _Spec-Driven_ berstatus `uncovered`. Temuan `unknown` (`OWI_max >= threshold` tetapi `OWI_min < threshold`) hanya menghasilkan peringatan dan **tidak** memicu `exit code 1`.
  - `2`: Galat eksekusi/penggunaan (bukan repositori Git saat tanpa `--all`, `SyntaxError` fatal, atau `criteria.yaml`/`pyproject.toml` tidak valid).

---

## 5. Arsitektur Modul Python (`Documents/PyTestOracle/`)

```text
PyTestOracle/
├── docs/
│   ├── PRD.md                      # Dokumen acuan spesifikasi teknis ini
│   └── 23106050017_AhmadZam...     # PDF requirements specification
├── pyproject.toml                  # Paket Python 3.11+ & entry point `pytest-oracle`
├── .pre-commit-hooks.yaml          # Hook siap pakai untuk pre-commit
├── src/pytest_oracle/
│   ├── __init__.py
│   ├── models.py                   # Stdlib @dataclass(frozen=True, slots=True): Finding, FunctionReport, CriteriaResult, Report
│   ├── config.py                   # Loader [tool.pytest_oracle] (tomllib) & lazy-import criteria.yaml (PyYAML + Pydantic v2)
│   ├── git_diff.py                 # subprocess.run(["git", ...], shell=False, timeout=10) + parser unified diff + untracked files
│   ├── extractor.py                # AST changed-tests (sync/async/class), produksi non-void, diff-paired target, & helper lokal 1 lapis
│   ├── rules.py                    # Mesin aturan murni W01–W07 + deteksi status unknown
│   ├── scorer.py                   # Kalkulator [OWI_min, OWI_max] per-simpul + deduplikasi (W07 > W02 > W06 > W05 > W03)
│   ├── criteria.py                 # Evaluator suite-level W08 (YAML tests[] + @pytest.mark.criteria)
│   ├── formatters.py               # Fungsi murni: Rich CLI (lazy-import), OASIS SARIF v2.1.0, Markdown, JSON (deterministik)
│   └── cli.py                      # Entry point Zero-Arg Smart CLI (stdlib argparse) + kebijakan exit code 0/1/2
└── tests/
    ├── corpus/                     # Fixture sintetis W01–W08 (positif/negatif/unknown) & berkas jebakan zero-exec
    └── test_*.py                   # Unit TDD, Black-Box CLI, Zero-Exec Security, & SHA-256 Determinism
```

---

## 6. Kebutuhan Non-Fungsional dan Rencana Verifikasi

| ID         | Kebutuhan                                                     | Target Awal                                           | Cara Verifikasi                                                                   |
| ---------- | ------------------------------------------------------------- | ----------------------------------------------------- | --------------------------------------------------------------------------------- |
| **NFR-01** | Waktu analisis berkas tunggal (`≤ 300` baris)                 | `≤ 200 ms` (P95)                                      | Benchmark `time.perf_counter`                                                     |
| **NFR-02** | Waktu eksekusi CLI pada _diff_ PR tipikal (`≤ 20` berkas uji) | `≤ 2,0 detik`                                         | Pengukuran durasi CLI berulang                                                    |
| **NFR-03** | Konsumsi memori puncak                                        | RSS OS `≤ 100 MB`                                     | `/usr/bin/time -v` (RSS) & `tracemalloc` (_heap_ Python), dilaporkan terpisah     |
| **NFR-04** | _Zero-Execution Safety_                                       | `0` eksekusi kode target                              | Uji korpus jebakan (`sys.exit(1)`, tulis berkas, soket jaringan di tingkat modul) |
| **NFR-05** | Determinisme keluaran                                         | `100%` identik (10x jalan)                            | Perbandingan hash SHA-256 keluaran JSON & SARIF v2.1.0                            |
| **NFR-06** | Ketepatan aturan (unit: pasangan `(fungsi_uji, aturan)`)      | `F1 ≥ 0,85` (sintetis), `F1 ≥ 0,75` (sampel PR AIDev) | Perhitungan `Precision`, `Recall`, `F1-score`, & proporsi `unknown` terpisah      |

---

## 7. Peta Rilis 6 Iterasi XP dan _Definition of Done_

Setiap iterasi mengikuti siklus TDD (_red-green-refactor_) dan harus menghasilkan perintah CLI yang tetap berjalan (_runnable_):

1. **Iterasi 1 (`US-01`):** Kerangka proyek `pyproject.toml`, `models.py`, `config.py`, `git_diff.py`, dan `cli.py` dasar. _Done:_ `pytest-oracle` mendeteksi Git root, `merge-base`, dan mendaftar berkas uji berubah.
2. **Iterasi 2 (`US-02`):** `extractor.py` untuk ekstraksi `changed-tests`, _diff-paired target resolution_, dan _helper_ lokal 1 lapis. _Done:_ unit test ekstraksi & resolusi target lulus.
3. **Iterasi 3 (`US-03`):** `rules.py` untuk **W01–W05** + korpus fixture sintetis positif/negatif/unknown. _Done:_ seluruh test case W01–W05 lulus.
4. **Iterasi 4 (`US-04`):** `rules.py` untuk **W06–W07** + `scorer.py` (`[OWI_min, OWI_max]` & deduplikasi). _Done:_ contoh hitung manual OWI & korpus W01–W07 lulus (`F1 ≥ 0,85`).
5. **Iterasi 5 (`US-05`):** `criteria.py` untuk Mode _Zero-Config_ vs _Spec-Driven_ (`criteria.yaml` + `@pytest.mark.criteria`) dan evaluasi **W08**. _Done:_ uji kedua mode & status `covered/partial/uncovered/unknown/skipped` lulus.
6. **Iterasi 6 (`US-06`):** `formatters.py` (Rich, SARIF v2.1.0, Markdown, JSON), `.pre-commit-hooks.yaml`, contoh GitHub Actions, uji _zero-execution safety_, uji determinisme SHA-256, serta verifikasi NFR-01 s.d. NFR-06. _Done:_ seluruh gate fungsional, keamanan, dan NFR terverifikasi.
