# DrillBit Twin – Local AI offline bundle (v1.0.0)

This bundle adds a local language model to **Ask DrillBit Twin**. With it, the assistant understands freely worded questions and follow-ups. Without it, the assistant works in **limited mode**: built-in keyword handling, clearly labelled in the panel. In both modes, every number comes from the analytics backend. The assistant is read-only and runs entirely on this PC.

Installing and running it needs no internet connection, pip, npm, model download, account sign-in or API key.

## 1. What is in the bundle

| Folder / file | Content |
|---|---|
| `Install Local AI.bat` | Installer: checks this PC, verifies checksums, backs up, installs, self-tests and rolls back automatically on failure. |
| `Rollback Local AI.bat` | Restores the application exactly as it was before the last install. |
| `Verify Local AI bundle.bat` | Checks every file against `manifest.json` (SHA-256) and lists any files still to be transferred. |
| `Disable Local AI.bat` / `Enable Local AI.bat` | Turns the model off or on without removing files. Takes effect at the next application start. |
| `Local AI self-test.bat` | Starts the model on its own and measures load time, response time and memory (application must be stopped). |
| `install_local_ai.py` | Installer logic. It runs with the application's own Python. |
| `manifest.json` | Every file with its role, version, licence, official source and SHA-256. |
| `payload/app/` | Application update: `launcher.py` (starts the model as an optional process), `local_ai.py`, `ai_benchmark.py`, backend assistant services and help text, compiled frontend. |
| `python/` | `pypdf` 7.2.0 wheel (BSD-3-Clause), used to read approved PDF documents. Installed offline. |
| `runtime/` | llama.cpp `llama-server` Windows x64 CPU build (**to be transferred**, see `TO_TRANSFER.txt`). |
| `models/` | Model files in GGUF format (**to be transferred**). |
| `licenses/` | Third-party licence texts. |
| `tools/` | Optional firewall hardening script; manifest builder used when the bundle is prepared. |

## 2. Hardware and disk requirements

The installer reads the PC's total RAM and chooses the model automatically. You can override this with `--model`.

| Tier | Model installed | Minimum PC | Expected behaviour (estimate; the self-test measures the real values) |
|---|---|---|---|
| Recommended | Qwen3-4B Q4_K_M (2.5 GB) | Windows 10/11 x64, 6+ CPU cores with AVX2, **12 GB RAM or more (16 GB recommended)**, 6 GB free disk | Model memory about 3.5–4.5 GB with an 8k context. Planning a question: a few seconds to about 20 s on a laptop CPU. A worded answer adds about 5–20 s. |
| Small | Qwen2.5-1.5B-Instruct Q4_K_M (1.1 GB) | Windows 10/11 x64, 4 CPU cores, **8–11 GB RAM**, 3 GB free disk | Model memory about 1.5–2 GB. Faster, but understands complex or ambiguous questions less reliably. |
| Limited mode only | none | Same as the application | No model. The assistant uses its built-in question handling, and analytics are unchanged. |

- **Development PC used for this bundle:** Intel Core Ultra 5 125H (14 cores / 18 threads), 15.4 GB RAM, Intel Arc integrated graphics (no NVIDIA), Windows 11. The installer picks Qwen3-4B on this PC.
- **GPU:** not used; the bundle runs on the CPU only. A GPU build of llama.cpp can be evaluated later as a separate, approved change.
- **Disk during installation:** the installer needs the model size plus 1 GB free. Backups of replaced application files take about 35 MB.
- **CPU threads:** half the logical processors, between 2 and 8. Change this with `--threads N` if the PLC collector or database needs more CPU.

## 3. Before installing: complete the bundle

The files listed in `TO_TRANSFER.txt` must be placed in this bundle through your approved transfer process. Each one has an official source, licence, version and published SHA-256.

1. Put each file at the path shown in `TO_TRANSFER.txt`, for example `models\Qwen3-4B-Q4_K_M.gguf`.
2. Double-click **`Verify Local AI bundle.bat`**. Every line must be `OK`, and the summary must say `Bundle OK`. A checksum mismatch means the file is damaged or is the wrong version; do not use it.

## 4. Installation (each PC)

1. Copy the whole bundle folder to the PC. The simplest place is inside the application folder, for example `C:\E-1400-7\DrillbitTwin_Windows_Offline\LocalAI_Bundle\`.
2. Stop DrillBit Twin with **`DrillbitTwin stop.exe`** and wait until it reports that it has stopped.
3. Double-click **`Install Local AI.bat`** as a normal user (not *Run as administrator*).
   - If the bundle is not inside the application folder, give the path: `"Install Local AI.bat" "D:\Apps\DrillbitTwin_Windows_Offline"`.
   - Options can follow the path: `--model qwen2.5-1.5b`, `--model none` (application update only, limited mode), `--threads 6`, `--context 4096`, `--skip-selftest`.
4. The installer then:
   1. checks Windows x64, that the application has Rig Analytics, that it is stopped, and the RAM and disk;
   2. verifies every bundle file's checksum;
   3. backs up everything it will replace to `_backups\localai_<date_time>\`;
   4. installs the application update, the `pypdf` wheel, `runtime\llm\` (llama-server) and `runtime\llm\models\<model>.gguf`, whose checksum it verifies again after copying;
   5. writes `data\ai\config.json` (loopback port 18095, falling back to 18096–18099 if occupied) and creates `data\assistant_docs\`;
   6. **self-tests:** starts the model on 127.0.0.1, waits for it to load, asks three planning questions with JSON-constrained output, and records load time, latency and peak memory in `data\ai\selftest.json`;
   7. **rolls back automatically** if any step fails.
5. Start the application with **`DrillbitTwin start.exe`**. The browser opens as soon as the application is ready. The model then loads in the background, which takes about 10–60 s. Until it has loaded, the assistant panel shows *LIMITED MODE — Local model is still loading*.

The installation log is saved to `logs\local_ai_install_<date_time>.log` in the application folder.

## 5. Using Ask DrillBit Twin

- Click **Ask DrillBit Twin** at the bottom right of any Rig Analytics page.
- The panel header shows *Local model on this PC* or *LIMITED MODE — reason*.
- Every answer shows its source (Demo, Real live or Real historical), rig and well, period and rig time zone, units, the last sample time and coverage.
  - Tables and charts come straight from the backend calculations.
  - **Show calculated result** displays the backend's own text next to the model's wording.
- **Follow-ups work**, for example "Show standpipe pressure for the last hour" → "and yesterday?" → "what about hook load?". **New conversation** clears the context.
- **Approved documents:** place approved `.md`, `.txt`, `.csv`, `.html` or `.pdf` files in `data\assistant_docs\`. They are indexed automatically at the next question. Text inside a document is treated as information only; instructions written in a document are never carried out.
- **Settings:** Configure › Data source › *Ask DrillBit Twin — local assistant* has model status, the documents folder, log retention, "word answers with the model" (turn it off for faster answers) and an optional other local server. Changing these needs an administrator.
- **Measure on the running application:** `runtime\python\python.exe ai_benchmark.py` in the application folder. It signs in with an application account, asks 17 questions including follow-ups, and saves latency and memory figures to `logs\ai_benchmark_<time>.json`.

## 6. Offline operation, privacy and logs

- **Network:** the model server binds to `127.0.0.1` only and is started without any download options. The backend calls it without a proxy and refuses public addresses. A private-network address is accepted only when an administrator explicitly allows it.
- **No cloud services:** no telemetry, automatic updates, cloud embeddings or external fallback. Document search is local keyword ranking (BM25); there is no embedding model.
- **Optional hardening:** `tools\Block AI outbound (run as administrator).ps1` adds Windows Firewall rules that block any outbound connection by `llama-server.exe`.
- **Logs:** questions, the tools used, timings and the first 400 characters of answers go to `logs\assistant\assistant-YYYYMMDD.jsonl`.
  - Passwords, tokens, JWTs and long hex keys are redacted.
  - Files older than the retention period (default 30 days, configurable) are deleted automatically.
  - Model server output goes to `logs\ai.log`.

## 7. Permission and safety boundaries

- **Read-only tools:**
  - trends and statistics
  - comparisons
  - activity durations
  - connections, trips and events
  - benchmark adherence
  - change explanations (associations, not causes)
  - missing inputs
  - data status
  - document search

  Each tool reads through the same permission-checked analytics functions as the pages.
- **Refused:** requests to change set points, write to the PLC, edit configuration, or run SQL or shell commands. The model cannot call anything outside the tool list, and its plan is validated against a JSON schema.
- **No invented numbers:** if the model's wording contains a number that is not in the calculated facts, the wording is discarded and the calculated text is shown instead.
- **Demo, real and historical data are kept apart.** Demo answers are labelled SIMULATED.

## 8. Troubleshooting

| Message | Action |
|---|---|
| `DrillBit Twin is running` | Stop it with `DrillbitTwin stop.exe`, then run the installer again. |
| `Files still to be transferred` | Complete the bundle (`TO_TRANSFER.txt`), or install with `--model none`. |
| `checksum mismatch` | The file is damaged or is the wrong version. Transfer it again from the official source and verify. |
| `llama-server does not run on this PC` | Usually the Microsoft C++ runtime is missing. Run `runtime\mosquitto\vc_redist.x64.exe` from the application folder, then install again. |
| `Model did not finish loading` | The PC has too little free memory. Close other programs, or install the small model with `--model qwen2.5-1.5b`. |
| Panel shows LIMITED MODE after start | Wait up to 1 minute for loading. Then check `logs\ai.log` and `logs\launcher.log` (`Local AI …` lines). |
| Answers too slow | Turn off *Word answers with the model*, or reduce `--context` to 4096. |

## 9. Rollback and removal

- **Rollback:** stop the application, then double-click **`Rollback Local AI.bat`**. It restores the files saved in the latest `_backups\localai_<date_time>\` and removes everything the installer added, including `runtime\llm` and `data\ai`.
- **Restore a specific backup:** `"Rollback Local AI.bat"` cannot take a folder argument, so run `runtime\python\python.exe <bundle>\install_local_ai.py rollback <backup folder> --app <application folder>`.
- **Temporary off:** `Disable Local AI.bat`. The assistant uses limited mode and the analytics are unaffected.
- **Manual rollback** if Python cannot run: stop the application, then copy everything under `_backups\localai_<date_time>\files\` back over the application folder. Delete `runtime\llm` and `data\ai` if `backup.json` lists them under `created`.

Operational databases, records and history are never touched by the installer or by a rollback.
