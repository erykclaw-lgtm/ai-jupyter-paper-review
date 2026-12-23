# AI Jupyter Paper Review

A JupyterLab extension that uses Claude (plus optionally GPT via Codex and Gemini via the Antigravity CLI) as an AI backend for producing deep, pedagogical reviews of academic papers. Claude reads papers, derives equations step-by-step, writes annotated code demonstrations, and outputs everything as executable Jupyter notebooks.

## What It Does

Give Claude a paper URL (arXiv, DOI, PDF) and it produces a comprehensive tutorial-length review notebook that includes:

- **Step-by-step mathematical derivations** with every intermediate step shown and annotated
- **Executable code demonstrations** (PyTorch, NumPy, JAX) illustrating key mechanisms
- **Pedagogical explanations** written in the voice of a seminar instructor
- **Background prerequisites** section covering any advanced concepts used
- **Related work synthesis** via web search for blog posts, follow-up papers, and errata
- **At a Glance** summary first: the problem, the core method and the results
- **Exercises with answers**, where the prompt asks for them

The extension runs as a sidebar panel in JupyterLab with a chat interface, session management, a prompt bank for common actions, and a notebook browser.

## Architecture

```
JupyterLab (browser)
  └─ Paper Review sidebar panel (React)
       ├─ Chat panel (SSE streaming)
       ├─ Session manager
       ├─ Prompt bank
       └─ Notebook browser

Jupyter Server (Python)
  └─ jupyter_paper_review extension
       ├─ Tornado API handlers (REST + SSE)
       ├─ Claude Bridge (claude-agent-sdk)
       │    └─ Long-lived ClaudeSDKClient per session
       ├─ Codex Bridge (openai-codex SDK) — GPT models
       ├─ Antigravity Bridge (`agy` CLI, headless) — Gemini models
       │    └─ One `agy -p --output-format stream-json` run per message,
       │       resumed with `--conversation <id>`
       └─ Session persistence (JSON files)

Claude Code (subprocess)
  └─ Managed by claude-agent-sdk
       ├─ Tools: Read, Write, Edit, Bash, WebSearch, WebFetch, Grep, Glob
       ├─ Works in reviews/ directory
       └─ Context preserved across messages (no restart per message)
```

The Claude Agent SDK maintains a persistent Claude Code process per session, so conversation context is preserved across messages without restarting.

## Requirements

- **Python 3.10+** and **Node.js 18+**
- **Claude Code CLI**, installed and signed in: `npm install -g @anthropic-ai/claude-code`, then run `claude` once
- **pandoc** and **tectonic** for PDF export (`brew install pandoc tectonic`)

Optional:

- A ChatGPT account for GPT models: `npm install -g @openai/codex`, then `codex login`
- A Google account for Gemini models: `setup.sh` installs the Antigravity CLI; run `agy` once to sign in
- macOS 26 with Xcode for the Voice button, which transcribes on your Mac
- tmux, so `start.sh` can run JupyterLab in the background

The extension works on macOS and Linux. The Voice button and `service.sh` are macOS only.

## Setup

```bash
git clone https://github.com/erykclaw-lgtm/ai-jupyter-paper-review.git
cd ai-jupyter-paper-review

./setup.sh      # once, and again after updating
./start.sh      # open JupyterLab
```

`setup.sh` can be run again safely. It:

1. Creates a Python environment for the server in `.venv-server` and installs JupyterLab and the extension there. To use a Python you already have, such as conda, set `PAPER_REVIEW_PYTHON=/path/to/python3` for both scripts.
2. Installs the optional **openai-codex** SDK for GPT models.
3. Installs or updates the optional **Antigravity CLI** (`agy`), with Google's official installer, for Gemini models.
4. Builds the frontend.
5. Creates the **paper-review** kernel in `.venv`, where review notebooks run (NumPy, SciPy, Matplotlib, Pandas, scikit-learn, Seaborn, SymPy, and where available JAX, transformers and PyTorch).

The Paper Review panel opens in the right sidebar.

### Keep it running, and use it from other devices (optional, macOS)

```bash
./service.sh                # run in the background, now and at every login
./service.sh --tailscale    # also open it to your own Tailscale devices
./service.sh --stop         # undo
```

It makes a sign-in token in `remote/.remote-token`, which git ignores. `PAPER_REVIEW_PORT` changes the port (default 8888). Never expose this server to the internet: anyone who can sign in can run code on your computer.

### Durable Claude auth (recommended for an always-on server)

By default the server borrows the Claude CLI's interactive login, which lives
in the macOS keychain and can occasionally get cleared, after which every
Claude call fails until you run `/login` again. To avoid that, store a
long-lived token from `claude setup-token`:

```bash
./set-claude-token.sh
```

If you already have a token (or can't type into the terminal you're using),
copy it and run `./set-claude-token.sh --clipboard` instead. It saves the token to `~/.config/paper-review/claude-oauth-token` (mode 600,
outside the repo). The server picks it up on the next message, with no restart.
`./set-claude-token.sh --remove` switches back to the normal CLI login. The
`CLAUDE_CODE_OAUTH_TOKEN` environment variable, if set, takes precedence.

## Usage

1. **Create a session** using the "+ New" button in the Sessions area
2. **Send a paper URL** in the chat or use the **Prompts** menu for common actions:
   - *Guided Walkthrough* — step-by-step review of one paper with math derivations, intuition, and code demos
   - *Multi-Paper Survey* — synthesize several papers into one unified survey/review notebook
3. **Watch Claude work** — the chat shows streaming text, tool usage indicators, and progress
4. **View notebooks** in the Notebooks tab — click to open in JupyterLab's main area
5. **Rename sessions** by double-clicking the session title
6. **Notebooks auto-refresh** when Claude edits them (file watcher detects changes)

## Project Structure

```
ai-jupyter-paper-review/
├── src/                          # Frontend (TypeScript/React)
│   ├── index.ts                  # JupyterLab plugin entry point
│   ├── panel.tsx                 # Main panel component
│   ├── services/api.ts           # API client (SSE streaming)
│   └── widgets/
│       ├── ChatPanel.tsx          # Chat interface with streaming
│       ├── SessionList.tsx        # Session management (CRUD, rename)
│       ├── PromptBank.tsx         # Quick-action prompt templates
│       ├── NotebookList.tsx       # Notebook browser
│       ├── ModelSelector.tsx      # Model selection dropdown
│       └── MarkdownRenderer.tsx   # Markdown + LaTeX + code rendering
├── jupyter_paper_review/         # Backend (Python)
│   ├── __init__.py               # Extension registration
│   ├── handlers.py               # Tornado API handlers
│   ├── claude_bridge.py          # Claude Agent SDK integration
│   ├── codex_bridge.py           # GPT models
│   ├── antigravity_bridge.py     # Gemini models
│   ├── paper_fetcher.py          # Fetches papers from arXiv, DOI and PDF links
│   ├── transcribe.py             # Voice button (macOS)
│   ├── updater.py                # Keeps the CLIs and SDKs current
│   └── session_manager.py        # Session CRUD wrapper
├── data/                         # Runtime data (gitignored)
│   ├── reviews/                  # Generated review notebooks
│   └── sessions/                 # Session state files
├── style/index.css               # Styles (JupyterLab theme vars)
├── jupyter-config/               # Jupyter server config
├── setup.sh                      # One-shot environment setup
├── create_kernel.sh              # Kernel setup script (called by setup.sh)
├── start.sh                      # Starts JupyterLab (in tmux if installed)
├── service.sh                    # Optional: run in the background on macOS
├── server-python.sh              # Picks the server's Python; used by the scripts above
├── package.json                  # JS dependencies
├── pyproject.toml                # Python package config
└── tsconfig.json                 # TypeScript config
```

## Development

For active development with hot-reload:

```bash
# Terminal 1: Watch TypeScript and rebuild on changes
jlpm watch

# Terminal 2: Start JupyterLab
jupyter lab
```

The `jlpm watch` command runs both `tsc -w` (TypeScript compiler) and `jupyter labextension watch .` (webpack rebuild) in parallel.

### Rebuilding after changes

- **Frontend (TypeScript/CSS):** `jlpm build` then reload JupyterLab in browser
- **Backend (Python):** Restart JupyterLab server (Python changes need server restart)
- **Both:** `jlpm build && jupyter lab`

## Configuration

### Models

Models are discovered dynamically and selectable from the sidebar dropdown — no
hardcoded list to maintain:

- **Claude** models come from the Anthropic models API (authenticated via the
  Claude CLI's stored OAuth credentials), filtered to the latest release per
  family (e.g. Opus, Sonnet, Fable, Haiku).
- **GPT/Codex** models come from the openai-codex SDK, likewise filtered to the
  latest per variant family (base, mini, codex, ...). The SDK bundles its own
  model catalog, so new GPT releases arrive with SDK upgrades (handled by the
  auto-updater below).
- **Gemini** models come from `agy models` (Neon, Carbon, Hydrogen and the
  Orchestrators), filtered to the latest version per family, with each model's
  reasoning levels, so new Gemini releases appear without a code change. agy's own Claude models are not listed, since Claude
  has its native backend.

New releases appear in the dropdown automatically (the backend caches discovery
for 30 minutes and the panel refreshes every 15 minutes, or on tab return). If
live discovery is unavailable (offline, expired credentials), a static fallback
list is shown instead.

### Automatic updates

The server keeps every backend current so new models show up on their own
(`jupyter_paper_review/updater.py`):

- **CLIs** (`claude`, `codex`, `agy`): their own `update` command runs at
  startup and every 6 hours. Safe at any time, since they're launched per chat.
- **Python SDKs** (`openai-codex`, `claude-agent-sdk`): checked on PyPI every 6
  hours. A new release is applied only when nothing is streaming and either no
  notebook kernels are running or it's 3-5am. It is then smoke-tested in a fresh
  interpreter (imports the bridges, lists GPT models live, one tiny Claude round
  trip, `pip check`). A pass restarts the server (under `service.sh`, launchd brings it back); a
  failure rolls back and that release is skipped until a newer one ships.

`GET /api/paper-review/updates` shows the last check. Set
`PAPER_REVIEW_AUTO_UPDATE=0` to turn it off. Outside launchd the server won't
restart itself; run `python -m jupyter_paper_review.updater` and restart by hand.

### System Prompt

The review instructions are defined in `jupyter_paper_review/claude_bridge.py` in the `PAPER_REVIEW_SYSTEM_PROMPT` variable. This controls the depth, style, and format of reviews.

### Claude Code Permissions

Claude Code runs in `bypassPermissions` mode so it can work without stopping to ask. It starts in the `reviews/` directory but isn't confined to it: it can read, write and run commands as you. Only open papers you trust, and keep the server private. The allowed tools are: WebSearch, WebFetch, Bash, Read, Edit, Write, Grep, Glob.

The Antigravity CLI gets the equivalent trust (`--dangerously-skip-permissions`), run from the `reviews/` directory. agy has no system-prompt flag, so the review instructions are sent at the start of each new Gemini conversation, and pasted images are passed as file paths for the agent to open.

## Data Storage

All runtime data is stored in `data/` and is gitignored:

- **Sessions:** `data/sessions/*.json` — chat history and session metadata
- **Notebooks:** `data/reviews/*.ipynb` — generated review notebooks
- **Exercise answers:** `data/reviews/*.answers` — companion answer files

## License

MIT
