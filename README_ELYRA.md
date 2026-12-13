# ELYRA — AI Marketing Decision Intelligence

**Clarity in every decision. Intelligence in every investment.**

ELYRA is an evidence-driven marketing budget optimization application built for the HackerRank Orchestrate December 2026 challenge. It combines a React + TypeScript web interface with a FastAPI/Python decision engine.

For each marketing request, ELYRA retrieves the campaign brief and available delivery evidence, evaluates what was knowable by the request's `as_of` cutoff, applies eligibility and budget constraints, checks secondary KPI limits, recommends allocations, records supporting evidence, and produces the competition `output.csv`.

> **Important:** The competition dataset is not bundled in this website ZIP. You must point ELYRA to the folder containing `marketing_requests.csv` and the supplied SQLite database files before launching the live application.

## 1. Requirements

- Windows 10/11 (the included launcher is a PowerShell script)
- Python 3.10 or newer, available as `py` or `python`
- Node.js and npm (used by the launcher to build the React frontend)
- The challenge dataset folder, including `marketing_requests.csv` and the supplied `.sqlite` files
- Internet access for the first dependency installation (`pip` and `npm`)

Optional creative-analysis utilities:
- `ffmpeg` / `ffprobe` for video probing and frame extraction
- Tesseract OCR for extracting text from creative frames

The core decision pipeline does not require an LLM API key. Optional model configuration is available, but the default pipeline is deterministic.

## 2. Quick start — Windows

1. Extract `ELYRA_WEBSITE_READY.zip` to a folder, for example `D:\ELYRA_WEBSITE`.
2. Open that extracted folder in File Explorer.
3. Click the File Explorer address bar, type `powershell`, and press Enter.
4. Run:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\START_ELYRA.ps1
   ```

5. If prompted, enter the full path to your challenge dataset folder. Example:

   ```text
   D:\hackerrank-orchestrate-december26-main\dataset
   ```

   This must be the folder that directly contains `marketing_requests.csv` and the SQLite files—not the parent folder.

6. Wait while the launcher creates the Python virtual environment, installs backend dependencies, installs frontend dependencies if needed, builds the frontend, and starts the API server.
7. Open **http://127.0.0.1:8000** in your browser.

Keep the PowerShell window open while using ELYRA. To stop the server, press `Ctrl+C` in that window.

### If PowerShell blocks the script

Run this in the PowerShell window opened inside the extracted `ELYRA_WEBSITE` folder:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\START_ELYRA.ps1
```

### If you need to change the dataset path

The launcher first checks the default path configured in `START_ELYRA.ps1`. If it cannot find `marketing_requests.csv`, it asks you for the dataset folder. You can also set the path manually before starting the backend:

```powershell
$env:ELYRA_DATASET_DIR = 'D:\path\to\dataset'
```

## 3. Run the backend manually

Open PowerShell in the project folder, then:

```powershell
$env:ELYRA_DATASET_DIR = 'D:\path\to\dataset'
cd backend
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python main.py --serve
```

The API and built website are served at `http://127.0.0.1:8000` when the frontend build is present.

To generate the competition output and evaluation reports instead of starting the website:

```powershell
python main.py
```

The generated output path defaults to the project root's `output.csv`. It can be overridden with `ELYRA_OUTPUT_PATH`.

## 4. Frontend development mode

For frontend hot reload, keep the backend running on port `8000`. Open a second PowerShell window:

```powershell
cd frontend
npm install
npm run dev
```

Open **http://127.0.0.1:5173**. The Vite development server proxies `/api` requests to the backend at `http://127.0.0.1:8000`.

To create a production frontend build:

```powershell
cd frontend
npm run build
```

## 5. Main application areas

The interface includes the following workspaces:

- **Dashboard** — high-level campaign and planning overview.
- **Clients** — campaign/request-oriented exploration.
- **Explorer** — inspect individual requests and their context.
- **Performance** — review delivery and outcome evidence.
- **Creative** — inspect creative assets and supporting observations.
- **Decision** — review recommendations and decision rationale.
- **Budget** — inspect allocation and unallocated budget.
- **Evidence** — inspect the evidence supporting a decision.
- **Evaluation** — review validation and sample-regression information.
- **Settings** — inspect runtime configuration and optional model settings.

The exact data visible in the application depends on the dataset supplied at launch and on the evidence available for each request.

## 6. Decision and evidence principles

The implementation is designed around these rules:

- Evidence reported after a request's `as_of` cutoff is not used for that request.
- Pending or unsettled reports are not treated as confirmed outcomes or as zero.
- Placeholder/provisional reports are not treated as authoritative evidence.
- Eligibility, scope caps, ad caps, and shared caps constrain allocations.
- Secondary KPI limits are checked before an option is funded.
- Unsupported budget remains unallocated rather than being forced into an option.
- Completed A/B test interpretation uses the ad catalog to identify what actually changed.
- Evidence references are included with generated recommendations and output records.

The allocation engine is rule-based and deterministic by default. Optional language-model configuration is not required to run the core planning pipeline.

## 7. Project structure

```text
ELYRA_WEBSITE/
├── backend/
│   ├── main.py                 # CLI entry point and API server launcher
│   ├── requirements.txt        # Python dependencies
│   └── elyra/
│       ├── api.py              # FastAPI application and endpoints
│       ├── config.py           # Dataset and runtime configuration
│       ├── data.py             # CSV/SQLite data access
│       ├── metrics.py          # Cutoff-aware performance metrics
│       ├── constraints.py      # Request and campaign constraints
│       ├── budget.py           # Budget allocation logic
│       ├── creative.py         # Creative asset inspection
│       ├── recommend.py        # Recommendations and comparisons
│       ├── pipeline.py         # Per-request planning pipeline
│       ├── evaluation.py       # Validation and evaluation
│       ├── output.py           # Competition CSV serialization
│       └── reports.py          # Trace and report generation
├── frontend/
│   ├── App.tsx
│   ├── pages/                  # Dashboard and application workspaces
│   ├── api.ts                  # Frontend API client
│   ├── styles.css
│   └── package.json
├── START_ELYRA.ps1             # Windows quick-start launcher
├── output.csv                  # Generated competition output snapshot
├── evaluation.md               # Evaluation report snapshot
├── usage_report.md             # Model usage report snapshot
├── agent_trace.jsonl           # Agent trace snapshot
├── ARCHITECTURE.md
├── PROJECT_PLAN.md
└── PROGRESS.md
```

## 8. Evaluation and current implementation notes

The included project progress report records the following checks from the development run:

- 500 of 500 requests planned.
- 500 of 500 cases passed the project's evaluator.
- Allocation and unallocated amounts matched all 37 worked sample answers.
- 12 automated tests passed.
- The generated `output.csv` was checked against the required output structure.

These are project-reported development checks, not a guarantee of the competition's hidden-grader score. The hidden grader may assess narrative fields differently.

### Known limitations

- Rationale wording, creative suggestions, and proposed-test hypotheses are partly template-driven; some recommendations may be generic where deeper creative judgment is required.
- The included evaluation checks are the project's own interpretation of the rules. Passing them does not prove that every hidden-grader interpretation is satisfied.
- Optional creative inspection depends on local utilities such as `ffmpeg`/`ffprobe` and Tesseract when those are installed.
- The challenge-required `log.txt` and `agent-trace.zip` must be exported from the relevant coding-session environment if required by the submission instructions; the included `agent_trace.jsonl` is a project trace file and should not be assumed to replace those deliverables.

## 9. Troubleshooting

**The launcher says it cannot find `marketing_requests.csv`.**  
Enter the full path to the dataset directory itself. Check that `marketing_requests.csv` is directly inside that folder.

**`py` is not recognized.**  
Install Python and enable the option to add Python to PATH, then reopen PowerShell. You can use `python` instead if that is the command available on your system; update the launcher if necessary.

**`npm` is not recognized.**  
Install Node.js (which includes npm), reopen PowerShell, and run the launcher again.

**Port 8000 is already in use.**  
Stop the other process using that port, or run the backend with a different port using `python main.py --serve --port 8001`. If using a different port, the frontend's API proxy configuration may also need to be updated for development mode.

**The browser cannot connect.**  
Make sure the PowerShell window still shows the server running, then open `http://127.0.0.1:8000` rather than searching for ELYRA on the internet. This launcher starts a local website; it does not publish ELYRA to a public URL.

## 10. Competition submission reminder

Before submitting, compare the contents and required filenames against the official challenge instructions. In particular, verify the required code directory layout, final `output.csv`, and any separately required logs or trace archives. Do not assume the included development reports replace official submission artifacts.

---

**ELYRA — AI Marketing Decision Intelligence**
