# Third-party components

| Component | Version | Licence | Official source | In bundle |
|---|---|---|---|---|
| llama.cpp (`llama-server` and ggml DLLs), Windows x64 CPU build | b11669 | MIT (LICENSE inside the zip) | https://github.com/ggml-org/llama.cpp | to transfer |
| Qwen3-4B, GGUF Q4_K_M | Qwen/Qwen3-4B-GGUF | Apache-2.0 | https://huggingface.co/Qwen/Qwen3-4B-GGUF | to transfer |
| Qwen2.5-1.5B-Instruct, GGUF Q4_K_M (optional small tier) | Qwen/Qwen2.5-1.5B-Instruct-GGUF | Apache-2.0 | https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF | to transfer |
| pypdf | 7.2.0 | BSD-3-Clause (LICENSE inside the wheel) | https://pypi.org/project/pypdf/7.2.0/ | included (`python/`) |

Why these were chosen
- llama.cpp: single portable server executable, CPU-only operation, OpenAI-compatible API, JSON-schema-constrained output (reliable tool plans), no telemetry, no installer, no Python dependencies; binds to 127.0.0.1.
- Qwen3-4B: permissive Apache-2.0 licence, strong instruction following and structured-output behaviour at 4 B parameters, fits 16 GB RAM next to the application at Q4_K_M. Thinking mode is switched off per request.
- Qwen2.5-1.5B-Instruct: Apache-2.0 fallback for PCs with 8-11 GB RAM. (Qwen2.5-3B was not chosen: its licence is not Apache-2.0.)
- No embedding model: approved documents are searched with a local keyword ranker (BM25), which needs no extra model or library.
