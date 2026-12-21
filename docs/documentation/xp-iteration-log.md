# Log Implementasi & Pengujian Extreme Programming (XP) — PyTestOracle

Dokumen ini merangkum catatan faktual pengembangan **PyTestOracle (`pytest-oracle`)** lintas **Fase 0 (Audit Desain)** dan **6 Iterasi XP (`US-01` s.d. `US-06`)** berdasarkan riwayat komit Git, kode sumber, hasil *Test-Driven Development* (TDD), audit kode tiap iterasi, serta verifikasi Kebutuhan Non-Fungsional (NFR).

- **Repositori Lokal:** `/home/zaaammm/Documents/PyTestOracle`
- **Lingkungan Uji:** Linux, Python `3.12.3`, `pytest 9.2.0`, `coverage 7.18.0`, `pydantic 2.14.4`, `PyYAML 6.0.5`, `rich 15.0.0`, `jsonschema 4.26.0`
- **Baseline Spesifikasi:** `docs/PRD.md` v1.1 (Kontrak Audit Terkunci)
- **Komit Merge Akhir (`main`):** `17928c4` (`Merge pull request from zaaammmmm/development`)

---

## Ringkasan Progres 6 Iterasi XP

| Fase / Iterasi | User Story | Komit Git | Modul Utama | Jumlah Test Lulus | Temuan Audit & Perbaikan (Refactor) |
| --- | --- | --- | --- | --- | --- |
| **Fase 0** | Audit Desain | `6fd31ad` | `docs/PRD.md`, `.gitignore` | — | Sinkronisasi W05, rumus OWI per-simpul, prioritas `W07 > W02 > W06 > W05 > W03`, `untracked` diff, `W06c` non-void, `W08` suite-level, `col_offset`, `--cached`, lazy-import. |
| **Iterasi 1** | `US-01` | `6fd31ad` | `pyproject.toml`, `models.py`, `config.py`, `git_diff.py`, `cli.py` | 16 -> **18** | Tambah `README.md` untuk build; ganti `PurePosixPath.match` dengan regex glob terjangkar `^...$`; tangani `ValueError` & `SKIP_DIRS` pada `--paths <dir>`; tambah uji `load_criteria` nyata (`PyYAML` + `Pydantic v2`). |
| **Iterasi 2** | `US-02` | `e39efa2` | `extractor.py`, `cli.py` | 25 -> **26** | Tambah `_dotted_name()` untuk `import src.pricing; src.pricing.discount()`; gabungkan import lokal di dalam `test_*`; tandai `yield`/`yield from` sebagai `is_non_void=True`. |
| **Iterasi 3** | `US-03` | `c939ae6` | `rules.py` (W01–W05), `tests/corpus/sample_w01_w05.py` | 29 -> **31** | TDD tangkap W04 pada helper lokal & `if` guard `pytest.fail` + `unittest.TestCase` short-circuit; audit tangkap argumen `@pytest.mark.parametrize` (bukan custom fixture) & panggilan target langsung di argumen helper lokal. |
| **Iterasi 4** | `US-04` | `5b4285d` | `rules.py` (W06–W07), `scorer.py`, `tests/corpus/sample_w06_w07.py` | 36 -> **37** | Tambah guard `if targets:` pada W06b agar tidak memunculkan noise `unknown` saat tidak ada target produksi berubah; hapus duplikasi `evaluate_rules_w01_w05` (`-20` baris). |
| **Iterasi 5** | `US-05` | `5f5a04d` | `criteria.py`, `cli.py` | **41** | Normalisasi `::` menjadi `.` pada `_matches_test_selector()` agar format pytest nodeid metode kelas (`tests/test_a.py::TestClass::test_x`) cocok langsung. |
| **Iterasi 6** | `US-06` | `375ae35`, `3aed5ba` | `formatters.py`, `.pre-commit-hooks.yaml`, `.github/workflows/pytest-oracle.yml`, `README.md` | 48 -> **49** | Teruskan `criteria_uri` aktual ke SARIF W08 (tidak hardcode `criteria.yaml`); aktifkan warna Rich otomatis di TTY (`use_color`); escape `|` pada tabel Markdown; tambah uji E2E `pre-commit --cached`. |

---

## Rincian Aktivitas per Iterasi

### Fase 0 — Audit Spesifikasi & Penguncian Kontrak (`PRD.md` v1.0 -> v1.1)
Sebelum menulis baris kode pertama, dilakukan audit menyeluruh antara `docs/PRD.md` dan dokumen proposal Tugas Akhir (`23106050017_AhmadZamroniTrikarta_PyTestOracle.pdf`) untuk mencegah perubahan besar di tengah iterasi:
1. **Sinkronisasi W05:** Mengunci W05 pada kesamaan AST (`ast.dump(left) == ast.dump(right)`) sesuai PRD tanpa membandingkan salinan rumus `BinOp` guna mencegah *false positive* (catatan sinkronisasi BAB III/IV).
2. **Rumus OWI & Deduplikasi:** Menetapkan himpunan eksplisit `N_oracle`, menambahkan `W07` pada hierarki prioritas deduplikasi (`W07 > W02 > W06 > W05 > W03`), memisahkan subaturan biner `W06a/b/c` (`50/50/30`, batas keluarga `C_W06 = 50`), dan menyempurnakan rumus proporsional menjadi per-simpul `(W_r / N_oracle) * Σ Q_i` agar valid untuk campuran temuan `certain` dan `unknown`.
3. **Cakupan Git Diff & Suite W08:** Memasukkan berkas uji *untracked* (`git ls-files --others --exclude-standard`) agar fungsi uji baru buatan AI coding agent tidak lolos, menambahkan flag `--cached` untuk `pre-commit`, menetapkan `fetch-depth: 0` untuk GitHub Actions, serta memisahkan cakupan W08 (*suite-level*) dari OWI (*changed-tests*).
4. **Efisiensi Runtime (NFR-02 & NFR-03):** Menggunakan `@dataclass(frozen=True, slots=True)` stdlib untuk `models.py`, `argparse` stdlib untuk `cli.py`, serta *lazy-import* untuk `PyYAML` + `Pydantic v2` (hanya saat `criteria.yaml` tersedia) dan `rich` (hanya saat `--format rich`).

---

### Iterasi 1 (`US-01`) — Zero-Argument Smart CLI, Konfigurasi, & Pembaca Git Diff
- **Komit:** `6fd31ad` — `feat: initialize PyTestOracle static analyzer with CLI, AST rules, and multi-format reporting (US-01)`
- **Implementasi:**
  - `pyproject.toml`: konfigurasi paket Python 3.11+ dan *entry point* `pytest-oracle`.
  - `src/pytest_oracle/models.py`: model data kanonik (`Finding` termasuk `col_offset`, `FunctionReport`, `CriteriaResult`, `Report`).
  - `src/pytest_oracle/config.py`: loader `[tool.pytest_oracle]` berbasis `tomllib` stdlib dan validator `criteria.yaml` berbasis *lazy-import* `PyYAML` + `Pydantic v2`.
  - `src/pytest_oracle/git_diff.py`: deteksi Git root, `merge-base` + fallback cabang utama, parser *unified diff* (`-c core.quotepath=false`), berkas `.py` *untracked*, dan mode `--cached`.
  - `src/pytest_oracle/cli.py`: Zero-Argument Smart CLI berbasis `argparse` stdlib dengan kode keluar `0`/`2`.
- **Audit & Perbaikan (TDD Red-Green-Refactor):**
  - Verifikasi di Python 3.12 menemukan `PurePosixPath("tests/a/b/test_x.py").match("tests/**/test_*.py")` mengembalikan `False` dan bersifat *right-anchored*. Diganti dengan konverter glob-ke-regex terjangkar `^...$` (`_compile_glob`).
  - Memperbaiki potensi `ValueError` dan pemindaian `SKIP_DIRS` pada `--paths <dir>` di luar akar repositori.
  - Menyiapkan `.venv` Python 3.12.3, menambahkan `README.md` minimal agar build editable sukses, dan membuktikan *lazy-import* (`pydantic`/`yaml` tidak diimpor pada mode *zero-config*) melalui subprocess terpisah.
- **Hasil Uji:** `18/18` tes lulus (`tests/test_iter1_cli_config_git.py`).

---

### Iterasi 2 (`US-02`) — Ekstraktor AST `changed-tests`, Target Produksi, & Helper Lokal 1 Lapis
- **Komit:** `e39efa2` — `feat: add zero-execution AST extractor for tests, production targets, and helpers (US-02)`
- **Implementasi:**
  - `src/pytest_oracle/extractor.py`:
    - `extract_production_targets()`: parse AST berkas produksi berubah tanpa eksekusi dan deteksi status `is_non_void` (berhenti pada batas *nested scope*).
    - `extract_test_functions()`: ekstraksi fungsi/metode `test_*` (`def` & `async def`, termasuk rentang baris dekorator), pembedaan kelas pytest `Test*` vs `unittest.TestCase`, ekstraksi `@pytest.mark.criteria(...)` dan `@given` (Hypothesis), serta resolusi helper lokal 1 lapis (tingkat modul & `self._helper`).
    - *Diff-paired target resolution*: mencocokkan `import`, `from ... import ... as ...`, alias modul, `import *`, serta metode kelas `obj.method()` (dengan penanda `ambiguous=True` untuk nama metode generik tanpa import kelas eksplisit).
    - `ParseError`: penanganan terkendali atas `SyntaxError` (-> CLI `exit 2`).
- **Audit & Perbaikan:**
  - Menambahkan `_dotted_name()` agar panggilan modul bertitik (`import src.pricing; src.pricing.discount()`) terpasang.
  - Menambahkan `_collect_imports_from_stmts()` untuk membaca import lokal di dalam badan `test_*`.
  - Memperbaiki `_has_non_void_return()` agar fungsi generator (`yield` / `yield from`) terdeteksi `is_non_void = True`.
- **Hasil Uji:** `26/26` tes lulus (`tests/test_iter2_extractor.py`).

---

### Iterasi 3 (`US-03`) — Mesin Aturan AST Dasar (W01–W05) & Korpus Sintetis
- **Komit:** `c939ae6` — `feat: add rules engine and CLI reporting for W01-W05 test oracle validation (US-03)`
- **Implementasi:**
  - `src/pytest_oracle/rules.py`: `collect_oracle_nodes()` (`ast.Assert`, `pytest.raises`/`warns` bentuk *context manager* maupun fungsional, `*.assert_*()`, dan `pytest.fail()` bersyarat) serta aturan **W01–W05** beserta kondisi `unknown` dan gradasi `Q` pada W03 (`1.0` / `0.6` / `0.3`).
  - `tests/corpus/prod_sample.py` dan `tests/corpus/sample_w01_w05.py`: korpus sintetis berlabel (positif, negatif, `unknown`) untuk W01–W05.
- **Audit & Perbaikan:**
  - Eksekusi TDD pertama menangkap 3 celah nyata: variabel yang diteruskan ke helper lokal 1 lapis ber-oracle, variabel pada kondisi `if` penjaga `pytest.fail()`, serta *short-circuit* untuk `unittest.TestCase`/Hypothesis agar tidak memicu W04 palsu.
  - Audit pasca-iterasi menemukan parameter `@pytest.mark.parametrize` salah dikira *custom fixture* pada W01 dan panggilan target langsung di argumen helper lokal (`_helper(discount(100), 90)`) kena *false positive* W04; keduanya diperbaiki dengan `_parametrized_arg_names()` dan `_collect_local_helper_verified_data()`.
- **Hasil Uji:** `31/31` tes lulus; F1 korpus sintetis W01–W05 = `1,00` (`>= 0,85`).

---

### Iterasi 4 (`US-04`) — Aturan Lanjutan (W06–W07), Deduplikasi, Kalkulator OWI, & Quality Gate
- **Komit:** `5b4285d` — `feat: add scorer module and rule W06/W07 evaluations for test quality metrics (US-04)`
- **Implementasi:**
  - `src/pytest_oracle/rules.py`: menambahkan **W06** (`W06a=50` atribut `assert_called*` tanpa `()`, `W06b=50` `patch`/`monkeypatch.setattr` menimpa target produksi berubah + `unknown` untuk string dinamis, `W06c=30` *mock-only* pada target `non-void`) dan **W07** (`[65, 65]` proporsional pada `try`/`TryStar`/`contextlib.suppress` yang menelan oracle).
  - `src/pytest_oracle/scorer.py`: deduplikasi (`W07 > W01`, `W01` menolkan `W04`, prioritas per-simpul `W07 > W02 > W06 > W05 > W03`), batas keluarga `C_W06 = 50`, serta kalkulator `[OWI_min, OWI_max]`.
  - `src/pytest_oracle/cli.py`: kebijakan *quality gate* `exit_code = 1` jika `OWI_min >= threshold` (`unknown` tetap `exit 0`).
  - `tests/corpus/sample_w06_w07.py` & `tests/test_iter4_w06_w07_scorer.py`: verifikasi persis contoh hitung manual OWI PRD (`[45.0, 45.0]`, `[65.0, 65.0]`, `[0.0, 70.0]`).
- **Audit & Perbaikan:**
  - Menambahkan guard `if targets:` pada W06b agar string `patch` dinamis tidak memicu noise `W06b(unknown)` saat tidak ada target produksi berubah.
  - Menghapus duplikasi fungsi `evaluate_rules_w01_w05` (`-20` baris).
- **Hasil Uji:** `37/37` tes lulus; F1 korpus sintetis W01–W07 = `1,00` (`>= 0,85`).

---

### Iterasi 5 (`US-05`) — Mode Zero-Config vs Spec-Driven & Evaluator Suite W08
- **Komit:** `5f5a04d` — `feat: implement W08 acceptance criteria evaluation and reporting (US-05)`
- **Implementasi:**
  - `src/pytest_oracle/criteria.py`: `zero_config_criteria_results()` (`skipped`), `find_linked_tests()` (YAML `tests[]` + `@pytest.mark.criteria`), `tests_allowing_type_or_presence()` (W03 -> `unknown`), `evaluate_criteria()` (*suite-level*, status `covered`/`partial`/`uncovered`/`unknown`, syarat `raises`/`warns`/`conditional_fail` untuk `negative`/`exception`), dan `has_w08_gate_failure()` (`exit 1` hanya untuk `boundary`/`negative` `uncovered`).
  - `src/pytest_oracle/cli.py`: memisahkan pemindaian *suite-level* W08 dari filter `changed-tests` OWI.
- **Audit & Perbaikan:**
  - Menormalisasi `::` menjadi `.` pada `_matches_test_selector()` agar format nodeid pytest metode kelas (`tests/test_suite.py::TestPricing::test_valid_discount`) cocok langsung.
- **Hasil Uji:** `41/41` tes lulus (`tests/test_iter5_criteria_w08.py`).

---

### Iterasi 6 (`US-06`) — Formatter Multi-Format, Integrasi Pre-commit/CI, Keamanan, & Verifikasi NFR
- **Komit:** `375ae35` (`US-06`) dan `3aed5ba` (`README` + E2E `pre-commit`) -> di-merge ke `main` pada `17928c4`.
- **Implementasi:**
  - `src/pytest_oracle/formatters.py`: 4 fungsi murni (`render_json`, `render_sarif` OASIS SARIF v2.1.0, `render_markdown`, dan `render_rich` *lazy-import*).
  - `.pre-commit-hooks.yaml`: hook `pytest-oracle --cached` (`pass_filenames: false`).
  - `.github/workflows/pytest-oracle.yml`: alur kerja CI dengan `fetch-depth: 0`, ekspor SARIF v2.1.0, unggah ke GitHub Code Scanning, dan penegakan *quality gate*.
  - `tests/corpus/trap_zero_exec.py` & `tests/test_iter6_formatters_security_nfr.py`: korpus jebakan *zero-execution* (`sys.exit(99)`, tulis berkas, soket jaringan, loop tak hingga), validasi JSON Schema SARIF v2.1.0 (`jsonschema`), uji determinisme SHA-256 10x, benchmark NFR-01 & NFR-02, serta uji E2E `pre-commit --cached`.
- **Audit & Perbaikan:**
  - Meneruskan `criteria_uri` aktual dari `cli.py` ke `render_sarif()` agar anotasi W08 tidak hardcoded `"criteria.yaml"`.
  - Mengaktifkan pewarnaan tabel Rich otomatis saat berjalan di terminal interaktif (TTY) sambil menjaga keluaran bebas ANSI saat pipe/`--output`.
  - Menambahkan *escape* karakter `|` dan newline pada sel tabel Markdown (`_md_cell`).
- **Hasil Uji:** `49/49` tes lulus; cakupan kode internal (`coverage.py`) **92%**.

---

## Rekap Pengujian Black-Box CLI & Keamanan (Skenario 3.3.1–3.3.3)

| ID | Skenario Uji | Masukan / Kondisi | Keluaran Diharapkan | Keluaran Aktual | Status |
| --- | --- | --- | --- | --- | --- |
| `BB-01` | Zero-Arg CLI di repo Git | `pytest-oracle` pada cabang fitur dengan berkas uji berubah + *untracked* | Deteksi `merge-base`, ekstrak `changed-tests`, `exit 0` jika `OWI_min < 50` | Terdeteksi `base=main`, berkas berubah & *untracked* tercatat, `exit 0` | **LULUS** |
| `BB-02` | Direktori non-Git tanpa `--all` | `pytest-oracle` di direktori sementara non-Git | Pesan galat ke `stderr` + `exit 2` | `pytest-oracle error: Git repository not found...`, `exit 2` | **LULUS** |
| `BB-03` | Direktori non-Git dengan `--all` | `pytest-oracle --all --format json` | Pindai semua berkas uji cocok `test_patterns`, `exit 0/1` | `base_ref="all"`, fungsi uji dianalisis penuh, `exit 0` | **LULUS** |
| `BB-04` | Quality Gate `OWI_min >= threshold` | Fungsi uji dengan `assert (1 == 1, 'msg')` (`W02`, `OWI=65`) | `exit 1`, status `FAIL` | `exit 1`, `owi_min=65.0` | **LULUS** |
| `BB-05` | Temuan `unknown` saja | Fungsi uji memanggil `verify_ok(1)` (`OWI=[0.0, 70.0]`) | Peringatan tanpa menggagalkan gate (`exit 0`) | `exit 0`, `owi_min=0.0`, `owi_max=70.0`, `has_unknown=True` | **LULUS** |
| `BB-06` | Ketahanan `SyntaxError` | Berkas uji dengan sintaksis rusak (`def test_bad(:`) | Berhenti terkendali dengan `ParseError` + `exit 2` | Pesan `SyntaxError` di `stderr`, `exit 2` | **LULUS** |
| `BB-07` | Validasi `criteria.yaml` rusak / hilang | `--criteria missing.yaml` atau ID duplikat / kolom ekstra | `ConfigError` + `exit 2` | Pesan galat validasi Pydantic/YAML, `exit 2` | **LULUS** |
| `BB-08` | Mode Spec-Driven & W08 | `criteria.yaml` valid (6 kriteria: `normal`, `boundary`, `negative`, `type_or_presence`) | Evaluasi *suite-level* semua status (`covered`/`partial`/`uncovered`/`unknown`), `exit 1` jika `boundary`/`negative` `uncovered` | Semua 6 status tepat, `AC-06 (negative)` `uncovered` memicu `exit 1` | **LULUS** |
| `BB-09` | Ekspor 4 Format + Validasi SARIF | `--format rich\|json\|sarif\|md` + `--criteria specs/ac.yaml` | Valid terhadap skema JSON OASIS SARIF v2.1.0, URI relatif POSIX, tanpa impor `rich` pada `json`/`sarif` | Lolos `jsonschema.validate`, URI `specs/ac.yaml`, `rich` tidak diimpor | **LULUS** |
| `BB-10` | E2E `pre-commit` (`--cached`) | Stage berkas uji lemah (`W02`), lalu perbaiki dan stage ulang | Komit lemah diblokir (`exit 1`), komit kuat lulus (`exit 0`) | Stage lemah `exit 1`; setelah diperbaiki `exit 0` | **LULUS** |
| `BB-11` | Keamanan *Zero-Execution* | `tests/corpus/trap_zero_exec.py` (`sys.exit(99)`, tulis berkas, soket, loop tak hingga) | `0` eksekusi kode target, deteksi `W02` normal | Berkas jebakan tidak tertulis, tidak keluar `99`, tidak hang, `W02` terdeteksi | **LULUS** |

---

## Rekap Ketepatan Deteksi Per Aturan W01–W08 (Korpus Sintetis Berlabel — 55 Fungsi Uji + Suite W08)

Unit evaluasi adalah pasangan `(fungsi_uji, aturan)` setelah deduplikasi `scorer.py`, dengan kasus `unknown` dilaporkan terpisah sesuai Subbab 3.3.4:

| Kode Aturan | TP (`certain`) | FP | FN | Precision | Recall | F1-score | Kasus `unknown` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **W01** (No Oracle) | 4 | 0 | 0 | 1,00 | 1,00 | 1,00 | 4 |
| **W02** (Constant / Tuple Assert) | 6 | 0 | 0 | 1,00 | 1,00 | 1,00 | 1 |
| **W03** (Shallow Check) | 7 | 0 | 0 | 1,00 | 1,00 | 1,00 | 0 *(+1 uji `type_or_presence`)* |
| **W04** (Unverified Target) | 5 | 0 | 0 | 1,00 | 1,00 | 1,00 | 2 |
| **W05** (Tautology Indicator) | 3 | 0 | 0 | 1,00 | 1,00 | 1,00 | 0 |
| **W06** (Broken Mock / Over-Mocking) | 5 | 0 | 0 | 1,00 | 1,00 | 1,00 | 1 |
| **W07** (Swallowed Oracle) | 5 | 0 | 0 | 1,00 | 1,00 | 1,00 | 0 |
| **W08** (Suite Criteria — 6 kriteria) | 6 | 0 | 0 | 1,00 | 1,00 | 1,00 | 1 *(+1 `skipped` Zero-Config)* |
| **Total Korpus Sintetis** | **41** | **0** | **0** | **1,00** | **1,00** | **1,00** | **9** |

---

## Rekap Verifikasi Kebutuhan Non-Fungsional (NFR) Aktual

| ID | Kebutuhan | Target Awal | Hasil Ukur Aktual (Statistik Lengkap) | Status |
| --- | --- | --- | --- | --- |
| **NFR-01** | Waktu analisis berkas tunggal (`<= 300` baris) | `<= 200 ms` (P95) | Berkas 399 baris (100 fungsi, 20x jalan): **mean `88,66 ms`**, **P95 `120,58 ms`**, **max `146,79 ms`** | **LULUS** |
| **NFR-02** | Waktu eksekusi CLI pada *diff* PR tipikal (`<= 20` berkas) | `<= 2,0 detik` | 20 berkas (200 fungsi, SARIF, 10x jalan): **mean `184,99 ms`**, **P95 `212,34 ms`**, **max `217,19 ms`** (`0,22 dtk`); wall clock proses penuh `/usr/bin/time -v`: **`0,48 dtk`** | **LULUS** |
| **NFR-03** | Konsumsi memori puncak | OS RSS `<= 100 MB` | OS RSS (`/usr/bin/time -v`): **`21,4 MB`** (`21.876 KB`); Python heap (`tracemalloc`): **`2,8 MB`** (`2.875,1 KB`) | **LULUS** |
| **NFR-04** | *Zero-Execution Safety* | `0` eksekusi kode target | `0` eksekusi pada `tests/corpus/trap_zero_exec.py` | **LULUS** |
| **NFR-05** | Determinisme keluaran (10x eksekusi) | `100%` identik | 1 hash unik dari 10x eksekusi — JSON: `9cb667c50e5c330381c73aff74fafa5f5eecd969c9717053486942e6da3eb21f`; SARIF v2.1.0: `b3cfdf863f34ebad502a08f479dfc55d303d909c1208cd183d83013cac3d1866` | **LULUS** |
| **NFR-06** | Ketepatan aturan (`Precision`, `Recall`, `F1`) | `F1 >= 0,85` (sintetis), `F1 >= 0,75` (AIDev) | Korpus sintetis W01–W08: **`F1 = 1,00`**; sampel nyata `hao-li/AIDev` (28 berkas, 232 fungsi): **`F1 = 1,00`** *(interpretasi ketat smoke warning-as-error sebagai FP: `P=0,83, R=1,00, F1=0,91`)* | **LULUS** |

### Cakupan Pengujian Internal (`coverage.py`)
- `models.py`: `100%` | `scorer.py`: `100%` | `cli.py`: `96%` | `criteria.py`: `95%` | `extractor.py`: `93%` | `formatters.py`: `92%` | `config.py`: `88%` | `rules.py`: `84%` | `git_diff.py`: `80%` | **Total: `92%`** (`49/49` test lulus).

---

## Cuplikan Luaran Aktual (Rich CLI & OASIS SARIF v2.1.0)

### Contoh Luaran Terminal Rich CLI
```text
pytest-oracle | status=FAIL | mode=zero-config | base=paths | threshold=50
                                              Analyzed Test Functions (17)
┏━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━┓
┃ Location                           ┃ Function            ┃            OWI ┃ Findings           ┃ Suggestion          ┃
┡━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━┩
│ tests/corpus/sample_w06_w07.py:14  │ test_w06a_pos_unca… │ [100.0, 100.0] │ W01(certain)@14,   │ Add a specific      │
│                                    │                     │                │ W06a(certain)@17   │ `assert` or `with   │
│                                    │                     │                │                    │ pytest.raises(...)` │
│ tests/corpus/sample_w06_w07.py:20  │ test_w06a_neg_call… │     [0.0, 0.0] │ clean              │ -                   │
```

### Contoh Struktur Luaran OASIS SARIF v2.1.0
```json
{
  "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
  "version": "2.1.0",
  "runs": [
    {
      "tool": {
        "driver": {
          "name": "PyTestOracle",
          "version": "0.1.0",
          "rules": [
            {
              "id": "W02",
              "name": "ConstantOrTupleAssert",
              "shortDescription": {
                "text": "Assertion evaluates a truthy constant, non-empty tuple, or identical literals"
              }
            }
          ]
        }
      },
      "results": [
        {
          "ruleId": "W02",
          "level": "error",
          "locations": [
            {
              "physicalLocation": {
                "artifactLocation": { "uri": "tests/test_demo.py" },
                "region": { "startLine": 2, "endLine": 2, "startColumn": 5 }
              }
            }
          ]
        }
      ]
    }
  ]
}
```

---

### Evaluasi Sampel PR Nyata Dataset `hao-li/AIDev` (NFR-06 — 28 Berkas, 232 Fungsi Uji)

- **Sumber & Kriteria Inklusi/Eksklusi:** Repositori Python dari `hao-li/AIDev` (`repository` config Hugging Face -> GitHub REST API PR agen AI dengan sinyal `codex`, `claude`, `openai`, `copilot`, `cursor`, `devin`). Inklusi: berkas `status == "added"`, nama `test_*.py`/`*_test.py`, lolos `ast.parse()` Python 3.11+, memuat `>= 1` fungsi `test_*`. Total dua gelombang penarikan (`--repo-offset 0` dan `8`): 36 repositori dipindai, 504 PR diperiksa, 80 PR agen ditemukan, 453 berkas non-`added` dan 128 berkas non-test disaring -> **28 berkas, 232 fungsi uji** (`187` fungsi murni `pytest` + `45` metode `unittest.TestCase`).
- **Hasil Evaluasi (`scripts/eval_corpus.py eval/aidev_labels.json`):**

| Aturan | TP (`certain`) | FP | FN | Precision | Recall | F1-score | Unknown (Pred / Exp) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **W01** | 1 | 0 | 0 | 1,00 | 1,00 | 1,00 | 46 / 46 *(45 `unittest.TestCase` + 1 smoke fixture)* |
| **W02** | 0 | 0 | 0 | 1,00 | 1,00 | 1,00 | 0 / 0 |
| **W03** | 5 | 0 | 0 | 1,00 | 1,00 | 1,00 | 0 / 0 |
| **W04** | 0 | 0 | 0 | 1,00 | 1,00 | 1,00 | 3 / 3 *(dinamis `getattr()`)* |
| **W05–W07** | 0 | 0 | 0 | 1,00 | 1,00 | 1,00 | 0 / 0 |
| **Total (Micro)** | **6** | **0** | **0** | **1,00** | **1,00** | **1,00** | **49 / 49** |

- **Analisis Kualitatif:**
  1. Seluruh `45` metode `unittest.TestCase` otomatis ditandai `W01 (unknown)` (`OWI=[0.0, 70.0]`, peringatan tanpa menggagalkan CI).
  2. Pada `187` fungsi murni `pytest`, proporsi `unknown` hanya `2,1%` (`4/187`: 1 smoke test ber-fixture kustom `test_riemann_plots_run_on_current_matplotlib` dan 3 pemanggilan `getattr()`).
  3. Kelima temuan `W03` (`isinstance`/`is not None`) memperoleh `OWI_min` rendah (`3,0` s.d. `12,5`, jauh di bawah ambang `50`) karena didampingi asersi spesifik lain — **0 kegagalan CI palsu** pada 231 fungsi uji nyata.
  4. Satu temuan `W01` (`test_package_compiles_without_syntax_warnings`, `OWI=70,0`) adalah *smoke test* kompilasi yang mengandalkan `warnings.simplefilter("error")` tanpa pernyataan `assert`. Bahkan jika dihitung secara ketat sebagai 1 *false positive* (`TP=5, FP=1, FN=0`), nilai **Precision = `0,83`, Recall = `1,00`, F1 = `0,91`** — tetap melampaui target NFR-06 (`F1 >= 0,75`).

---

## Bukti E2E GitHub Actions & OASIS SARIF v2.1.0 (Skenario 3.3.2 — Terverifikasi)

Uji coba PR #3 (`demo/sarif-check -> main`) dengan berkas uji lemah `tests/test_sarif_demo.py` (`W02` pada baris 2 dan `W01` pada baris 4–5) menghasilkan kegagalan *quality gate* (`exit 1` dalam `19s`) serta 2 alert SARIF v2.1.0 (`Error`) dari `PyTestOracle`:

- `docs/result/Screenshot from 2026-12-20 01-52-00.png`: Anotasi inline `github-advanced-security[bot]` pada tab *Files changed* PR #3 (`W02` baris 2 `OWI=[65.0, 65.0]` dan `W01` baris 4–5 `OWI=[70.0, 70.0]`).
- `docs/result/Screenshot from 2026-12-20 01-54-07.png`: Daftar 2 alert terbuka pada *Security -> Code scanning* (`is:open pr:3`) terdeteksi oleh `PyTestOracle`.
- `docs/result/Screenshot from 2026-12-20 01-54-50.png`: Detail Alert `#36` (`Rule ID: W01`, `Severity: Error`, sorotan baris 4–5 + saran perbaikan).
- `docs/result/Screenshot from 2026-12-20 01-55-00.png`: Detail Alert `#35` (`Rule ID: W02`, `Severity: Error`, sorotan baris 2 + saran perbaikan).

---

## Pekerjaan Tersisa untuk Finalisasi Naskah Skripsi
1. **Sinkronisasi minor redaksi BAB III** (W05 tanpa salinan rumus `BinOp`, rumus OWI 3 bentuk, dan prioritas deduplikasi `W07 > W02 > W06 > W05 > W03`).
2. **Render 4 Diagram UML** dari `docs/documentation/uml-diagrams.md` (Use Case, Activity, Sequence, Class) ke gambar PNG/SVG untuk ditempel pada naskah.
