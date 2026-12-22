# Go and Rust parts

Two small, optional programs next to the Python backend. Both only read. If either is missing or fails, the backend does
the same job itself, more slowly, and nothing else changes.

| Part | Language | Job | Without it |
|---|---|---|---|
| `history/` → `drillbit_history.dll` | Rust, no dependencies | Turns recorded samples into chart buckets (averages, or lowest / highest / last) | The SQL in `backend/services/timescale.py` |
| `gateway/` → `drillbit_gateway.exe` | Go, one vendored library | Gives every screen its own live connection, so a stalled one cannot delay the rest | nginx sends screens to the backend |

They were chosen by measurement (24 h of 500 ms samples, development machine): a 24 h all-tag history query took 10.8 s in
SQL and 0.8 s with the Rust engine. The drilling analytics themselves took 0.1 s for three days, so they stay in Python.

**Build for the rig PC** (Docker, from the project folder). The files go to `runtime/native/`, where the launcher finds them:

    docker build -f native/Dockerfile --output runtime/native native

**Test**

    cd native/history && cargo test
    cd native/gateway && go test -race ./...
    cd backend && DRILLBIT_TEST_POSTGRES=postgresql://... pytest tests/test_native_history.py     # Rust against SQL

**Check on the rig**: `/api/health` shows `"history_engine": "rust"` or why SQL is used; `http://127.0.0.1:18005/health`
shows the gateway's screens and backend connection. `DRILLBIT_NATIVE_HISTORY=0` in `config.env` switches the Rust engine off.
