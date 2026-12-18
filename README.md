# nvidiafku
NVIDIAFKU || Nvidia API endpoint cleanup to use for roleplay and normal use. 

1. **its beta and unstable so please report any crashes and problem to me. AI was also used in this project.**
2. **The server runs on localhost HTTP only (`http://localhost:5000/v1`). HTTPS and LAN access have been removed.**
3. **Read the full ReadME nicely before complaining and also if its still broken report me ASAP**
4. **Some android OS like Lenovo ZUI can face some issue idk why but on my other android it is working fine.**
5. **MacOS and Linux not tested**

---

## ⚡ Quick Start — One-Command Auto-Setup & Launch

**NVIDIAFKU (by `ai_sahil_`)** features a zero-touch startup system. You just paste one line into your terminal — it automatically checks/installs Python 3, sets up `.venv`, installs all required dependencies, registers the global command, and launches the interactive dashboard (`cli.py`).

---

# AVAILABLE MODELS

| Model | Specifications | Context Length | Parameters | Input Modalities | Output Modalities |
|---|---|---|---|---|---|
| `nvidia/nemotron-3.5-super-vl-120b-a12b` | Nemotron 3.5 Super early-access reasoning model for agentic, coding, tool-calling, and multimodal workloads | 262K | 124B | Text, Image | Text |
| `nvidia/nemotron-3.5-lightning-30b-a3b` | Fastest 30B A3B MoE model with leading domain accuracy for specialized agentic tasks | 1M | 30B | Text | Text |
| `moonshotai/kimi-k3.1-pro` | Moonshot AI multimodal reasoning model for agentic coding, 3D creation, and finance | 1M | 2.8T (104B active) | Text, Image | Text |
| `minimaxai/minimax-m3.1-flash` | MiniMax native multimodal MoE model for coding, agentic workflows, computer use, and cybersecurity | 1M | 428B (23B active) | Text, Image, Video | Text |
| `z-ai/glm-5.3-flash` | Z.ai natively multimodal GLM-5 MoE model for coding, reasoning, and multimodal workloads | 1M | 320B (18B active) | Text, Image | Text |
| `nvidia/nemotron-3-ultra-550b-a55b` | Open, efficient hybrid Mamba-Transformer MoE with 1M context, excelling in agentic reasoning, coding, planning, tool calling, and more | 1M | 561B | Text | Text |
| `openai/gpt-oss-20b` | Smaller Mixture of Experts (MoE) text-only LLM for efficient AI reasoning and math | 131K | 21B | Text | Text |
There are other text models also available but these are stable and ready to use for roleplay and coding tools.

## 🤖 AUTO-BEST MODEL MODE

NVIDIAFKU can pick the best model for you automatically. When enabled, the engine **pings every model in the catalog** with a tiny 1-token request, measures latency/availability, and routes your requests to the **fastest healthy model**. It re-probes in the background and re-selects automatically (with anti-flapping, so it won't jump between models for no reason).

- Toggle it in the CLI: **Models screen → [T]** (Desktop) or **[4] Best Model → [T]** (Mobile/Termux)
- REST API:
  - `GET /v1/engine/models/health` — last probe results & latencies
  - `POST /v1/engine/models/health` with `{"force": true, "select": true}` — re-probe now and switch to the best
  - `POST /v1/engine/auto-model` with `{"enabled": true}` — turn Auto-Best on/off
- Switching to a specific model manually (CLI or `POST /v1/engine/model`) always **disables Auto-Best** so your choice sticks. Re-enable it any time.

### 🚑 Hung-Model Failover (on by default)

If the active model **fails or hangs mid-request** (HTTP 5xx/408/429, connect/read timeout, or a stream that dies), NVIDIAFKU automatically **retries your request with the next fastest healthy model** and marks the failed one for re-probing. You'll see a `⚠️ FAILOVER` line in the logs. Configure it via `POST /v1/engine/config`:

- `{"auto_failover": false}` — disable failover (return the error instead)
- `{"failover_first_byte_timeout": 60}` — read timeout (seconds) for retry attempts
- `{"failover_max_models": 3}` — max models tried per request

*(Failover happens before any content is sent to your client, so you never get duplicated output. If a stream dies mid-generation, that response can't be retried — but the model is marked unhealthy so the next request routes elsewhere.)*

# Steps to get Nvidia API
1. go to `https://build.nvidia.com/models`
2. on the top right corner click on **Login**
3. Enter your email and login
4. click on the profile on the top right corner if you are logged in then the login should be replaced by it.
5. You will Get three options click on API Keys.
6. Click on Generate API keys name it and select the expiration date. <span style="color:red;">Note that the api will expire after that time period. </span>
7. copy the api key and then update it inside the CLI or your required destination.

** First installation will take time so keep you patience. Time depends on Your internet speed.

### 📱 1. Android (Termux)

Open **Termux** and paste this single command:

```bash
pkg update -y && pkg install -y python git && git clone https://github.com/aisahilbhagat/nvidiafku.git && cd nvidiafku && chmod +x start.sh && ./start.sh

```

## Below here please enter **y**. Press Enter ⏎ to confirm on your phone virtual keyboard.
<img src="img/help.jpg" alt="Dashboard" width="600"> 

---

# Other details for termux
1. arrow don't work so use number to navigate.
2.  Press Enter ⏎ to use Enter key for the CLI.


## WELL I DESIGNED IT KEEPING IS MIND FOR PROFESSIONAL WORK AND RP TOO SO HERE ARE THE CONFIG FOR ROPEPLAY 

| Setting | Value |
|---|---|
| **API Architecture** | `OpenAI` |
| **Reverse Proxy URL** | `http://localhost:5000/v1/chat/completions` or `http://127.0.0.1:5000/v1/chat/completions` |
| **API Key** | `anything`  |
| **Model** | `nvidia/nemotron-3.5-super-vl-120b-a12b` (see more from the list) |

About the API key 
1. update the api in the cli for persistence and then fill out anything on the janitor website or other tools


choose whatever suits you the script will automatically understand it. 


---

### 🪟 2. Windows (CMD or PowerShell) 
<span style="color:red;">This command expects git to be installed on your windows PC so ensure its installed</span>
<span style="color:green;">If you are smart just download it and unzip it and then run the start.bat .</span>




**Option A — Using Command Prompt (`cmd.exe`):**

```cmd
git clone https://github.com/aisahilbhagat/nvidiafku.git && cd nvidiafku && start.bat

```

**Option B — Using PowerShell:**

```powershell
git clone https://github.com/aisahilbhagat/nvidiafku.git; cd nvidiafku; .\start.bat

```

*(Or simply open the `nvidiafku` folder in File Explorer and double-click **`start.bat`**!)*

---

### 🐧 3. Linux (Ubuntu / Debian / Arch / Fedora)

<span style="color:red;"><bold>I haven't test on the Any of these Linux distros. So if any problem occurs do tell me.</bold></span>


Open your terminal and run:

```bash
git clone https://github.com/aisahilbhagat/nvidiafku.git && cd nvidiafku && chmod +x start.sh && ./start.sh

```

---

### 🍎 4. macOS (Terminal or Finder)

<span style="color:red;"><bold>I haven't test on the MacOS because I am poor.. So if any problem occurs do tell me.</bold></span>

Open **Terminal** and run:

```bash
git clone https://github.com/aisahilbhagat/nvidiafku.git && cd nvidiafku && chmod +x start.sh start.command && ./start.command

```

*(After the first run, you can also double-click **`start.command`** directly inside Finder!)*

---

## 🚀 Launching Every Time After First Setup

Once you have run the setup command above at least once, a global shortcut command is automatically registered on your system. Next time you open a terminal from **any folder**, simply type:

```bash
nvidiafku

```
---

## 🛠️ Optional Launcher Flags

If you ever need to bypass the automatic Git update check or force a clean dependency reinstall, you can pass these flags to the launcher:

* **Skip Git Auto-Update:**
```bash
./start.sh --no-update
# Or on Windows: start.bat --no-update

```


* **Force Reinstall Dependencies:**
```bash
./start.sh --reinstall-deps
# Or on Windows: start.bat --reinstall-deps

```
