# Diagram UML — PyTestOracle (`pytest-oracle`)

Keempat diagram UML berikut diturunkan langsung dari arsitektur dan implementasi aktual pada `src/pytest_oracle/` (mengacu pada Bab II Subbab 2.8.2 dan Bab III Subbab 3.2.2).

---

## 1. Use Case Diagram

```mermaid
flowchart LR
    Dev["Pengembang Lokal"]
    Agent["AI Coding Agent (Terminal)"]
    Hook["Git pre-commit Hook"]
    CI["GitHub Actions (CI/PR)"]

    subgraph PyTestOracle ["Sistem PyTestOracle (pytest-oracle)"]
        UC1["UC-01: Jalankan Analisis Tanpa Argumen (Zero-Arg CLI)"]
        UC2["UC-02: Ekstrak Changed-Tests & Diff-Paired Targets"]
        UC3["UC-03: Analisis Aturan AST (W01-W07) & Skor OWI"]
        UC4["UC-04: Evaluasi Kriteria Penerimaan Suite (W08 Spec-Driven)"]
        UC5["UC-05: Ekspor Laporan (Rich / JSON / Markdown / SARIF v2.1.0)"]
        UC6["UC-06: Tegakkan Quality Gate (Exit Code 0 / 1 / 2)"]
    end

    Dev --> UC1
    Dev --> UC5
    Agent --> UC1
    Agent --> UC5
    Agent --> UC6
    Hook --> UC1
    Hook --> UC6
    CI --> UC1
    CI --> UC5
    CI --> UC6

    UC1 -. "<<include>>" .-> UC2
    UC2 -. "<<include>>" .-> UC3
    UC3 -. "<<include>>" .-> UC6
    UC4 -. "<<extend>> (jika criteria.yaml ada)" .-> UC3
```

---

## 2. Activity Diagram (Alur Pemrosesan Utama)

```mermaid
flowchart TD
    Start(["Mulai: pytest-oracle [opsional flags]"]) --> ParseArgs["Parse argumen CLI (argparse)"]
    ParseArgs --> CheckGit{"Mode --all atau --paths?"}
    CheckGit -- "Tidak" --> FindRoot["Cari Git Root & Resolve merge-base"]
    FindRoot --> GitOK{"Repositori Git valid?"}
    GitOK -- "Tidak" --> Exit2["Cetak galat ke stderr & Exit Code 2"]
    GitOK -- "Ya" --> LoadCfg["Muat [tool.pytest_oracle] dari pyproject.toml"]
    CheckGit -- "Ya" --> LoadCfg

    LoadCfg --> CheckCriteria{"criteria.yaml tersedia?"}
    CheckCriteria -- "Ya" --> ModeSpec["Lazy-import PyYAML + Pydantic v2 -> Mode Spec-Driven"]
    CheckCriteria -- "Tidak" --> ModeZero["Aktifkan Mode Zero-Config (W08 skipped)"]

    ModeSpec --> CollectDiff["Kumpulkan berkas uji berubah (diff + untracked / --cached / --all)"]
    ModeZero --> CollectDiff

    CollectDiff --> ParseAST["Parse AST berkas produksi berubah & berkas uji (Zero-Execution)"]
    ParseAST --> SyntaxOK{"Parse AST sukses?"}
    SyntaxOK -- "Tidak (SyntaxError)" --> Exit2
    SyntaxOK -- "Ya" --> RunRules["Jalankan Aturan W01-W07 & Deduplikasi (W07 > W02 > W06 > W05 > W03)"]

    RunRules --> CalcOWI["Hitung rentang [OWI_min, OWI_max] per fungsi uji"]
    CalcOWI --> EvalW08{"Mode Spec-Driven?"}
    EvalW08 -- "Ya" --> SuiteW08["Evaluasi W08 tingkat suite (covered/partial/uncovered/unknown)"]
    EvalW08 -- "Tidak" --> FormatOut["Render keluaran (Rich / SARIF v2.1.0 / Markdown / JSON)"]
    SuiteW08 --> FormatOut

    FormatOut --> Gate{"OWI_min >= threshold ATAU W08 boundary/negative uncovered?"}
    Gate -- "Ya" --> Exit1(["Selesai: Exit Code 1 (Policy Gate Fail)"])
    Gate -- "Tidak" --> Exit0(["Selesai: Exit Code 0 (Pass / Warning Unknown)"])
```

---

## 3. Sequence Diagram (Alur Analisis End-to-End)

```mermaid
sequenceDiagram
    actor User as Pengguna / CI / Hook
    participant CLI as cli.py
    participant Cfg as config.py
    participant Git as git_diff.py
    participant Ext as extractor.py
    participant Rules as rules.py
    participant Score as scorer.py
    participant Crit as criteria.py
    participant Fmt as formatters.py

    User->>CLI: main(argv)
    CLI->>Git: find_git_root(cwd)
    Git-->>CLI: repo_root
    CLI->>Cfg: load_config(repo_root)
    Cfg-->>CLI: OracleConfig
    opt criteria.yaml ditemukan
        CLI->>Cfg: load_criteria(criteria_path)
        Cfg-->>CLI: CriteriaSpec (lazy PyYAML + Pydantic v2)
    end
    CLI->>Git: collect_changed_lines(repo_root, base_ref, cached)
    Git-->>CLI: (base_label, changed_lines_map)
    CLI->>Ext: extract_production_targets(repo_root, prod_lines_map)
    Ext-->>CLI: list[ProductionTarget]
    CLI->>Ext: extract_test_functions(repo_root, test_files, changed_lines_map, prod_targets)
    Ext-->>CLI: list[ExtractedTestFunction]

    loop Untuk setiap fungsi uji berubah
        CLI->>Rules: evaluate_rules(fn, prod_targets, allow_type_or_presence)
        Rules-->>CLI: (oracles, raw_findings)
        CLI->>Score: score_function(fn, oracles, raw_findings)
        Score-->>CLI: FunctionReport ([OWI_min, OWI_max])
    end

    alt Mode Spec-Driven
        CLI->>Crit: evaluate_criteria(criteria_spec, suite_tests, prod_targets)
        Crit-->>CLI: list[CriteriaResult]
    else Mode Zero-Config
        CLI->>Crit: zero_config_criteria_results()
        Crit-->>CLI: [CriteriaResult(W08, skipped)]
    end

    CLI->>Fmt: format_report(report, fmt, criteria_uri, use_color)
    Fmt-->>CLI: rendered_text (Rich / SARIF / MD / JSON)
    CLI-->>User: stdout / --output file + exit_code (0 / 1 / 2)
```

---

## 4. Class Diagram (Struktur Data & Modul Inti)

```mermaid
classDiagram
    class Finding {
        +str rule_id
        +str file
        +str func_name
        +int lineno
        +int end_lineno
        +int col_offset
        +float confidence_q
        +FindingStatus status
        +str reason
        +str node_key
    }

    class FunctionReport {
        +str file
        +str func_name
        +int lineno
        +list~str~ paired_targets
        +list~Finding~ findings
        +float owi_min
        +float owi_max
        +bool has_unknown
    }

    class CriteriaResult {
        +str id
        +CriteriaKind kind
        +CriteriaStatus status
        +list~str~ linked_tests
        +str reason
    }

    class Report {
        +ReportMode mode
        +str base_ref
        +float threshold
        +list~FunctionReport~ functions
        +list~CriteriaResult~ criteria_results
        +ExitCode exit_code
    }

    class OracleConfig {
        +str|None base_branch
        +float threshold
        +tuple~str~ test_patterns
        +str criteria_file
        +OutputFormat format
    }

    class CriteriaSpec {
        +int version
        +tuple~CriterionSpec~ criteria
    }

    class CriterionSpec {
        +str id
        +CriteriaKind kind
        +str description
        +OracleKind oracle_kind
        +tuple~str~ tests
    }

    class ProductionTarget {
        +str file
        +tuple~str~ module_candidates
        +str name
        +str|None class_name
        +str qualname
        +int lineno
        +int end_lineno
        +bool is_non_void
    }

    class PairedTarget {
        +ProductionTarget target
        +tuple~ast.Call~ call_nodes
        +bool ambiguous
    }

    class ExtractedTestFunction {
        +str file
        +str func_name
        +str qualname
        +str|None class_name
        +int lineno
        +int end_lineno
        +FuncNode node
        +ImportBindings imports
        +tuple~FuncNode~ local_helpers
        +tuple~PairedTarget~ paired_targets
        +tuple~str~ criteria_marks
        +bool is_unittest_case
        +bool is_hypothesis
    }

    Report "1" *-- "0..*" FunctionReport : functions
    Report "1" *-- "0..*" CriteriaResult : criteria_results
    FunctionReport "1" *-- "0..*" Finding : findings
    CriteriaSpec "1" *-- "1..*" CriterionSpec : criteria
    ExtractedTestFunction "1" *-- "0..*" PairedTarget : paired_targets
    PairedTarget "1" --> "1" ProductionTarget : target
```
