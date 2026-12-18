"""
model_switch.py — Dynamic Model Catalog & Switcher for NVIDIA NIM Engine
========================================================================
How to add new models in the future:
  Simply add a new line inside `AVAILABLE_MODELS` below!
  You can either add just the model string:
      "nvidia/your-new-model-name",
  OR a dictionary if you want a custom label/description in the CLI:
      {
          "id": "nvidia/your-new-model-name",
          "name": "Friendly Display Name",
          "input_modalities": ["text", "image"],   # or ["text"], ["text", "image", "video"]
          "output_modalities": ["text"],
          "vision": True,        # optional legacy flag (derived from input_modalities)
          "thinking": True,
          "tools": True,
          "description": "Short note shown in CLI menu"
      },

`cli.py` and `nvidia_rp_cleaner.py` automatically read this list on startup
and whenever refreshed, so you NEVER have to touch `cli.py` when adding models!
"""

import json
import os
import time
import threading
from datetime import datetime

import requests
from flask import request, jsonify

# Import existing engine singletons without modifying nvidia_rp_cleaner.py
import nvidia_rp_cleaner
from nvidia_rp_cleaner import app, engine, DEFAULT_MODEL, normalize_modalities


# =====================================================================
# ✏️ USER MODEL CATALOG — ADD OR EDIT YOUR NVIDIA MODELS HERE!
# =====================================================================
# Pattern: Add as many NVIDIA model IDs as you want below.
# `cli.py` will automatically number and list every model in this list!
AVAILABLE_MODELS = [
    # 1. Default Primary Model
    {
        "id": "nvidia/nemotron-3.5-super-vl-120b-a12b",
        "name": "Nemotron 3.5 Super VL 120B",
        "input_modalities": ["text", "image"],
        "output_modalities": ["text"],
        "vision": True,
        "thinking": True,
        "tools": True,
        "description": "Primary Multimodal (Text + Image → Text)",
    },
    {
        "id": "moonshotai/kimi-k3.1-pro",
        "name": "Kimi K3.1 Pro",
        "input_modalities": ["text", "image"],
        "output_modalities": ["text"],
        "thinking": True,
        "tools": True,
        "description": "Moonshot AI multimodal reasoning model (Text + Image → Text)",
    },
    {
        "id": "minimaxai/minimax-m3.1-flash",
        "name": "MiniMax M3.1 Flash",
        "input_modalities": ["text", "image", "video"],
        "output_modalities": ["text"],
        "thinking": True,
        "tools": True,
        "description": "MiniMax native multimodal MoE model (Text + Image + Video → Text)",
    },
    {
        "id": "z-ai/glm-5.3-flash",
        "name": "GLM-5.3 Flash",
        "input_modalities": ["text", "image"],
        "output_modalities": ["text"],
        "thinking": True,
        "tools": True,
        "description": "Z.ai natively multimodal GLM-5 model (Text + Image → Text)",
    },
    {
        "id": "nvidia/nemotron-3-ultra-550b-a55b",
        "name": "Nemotron 3 Ultra 550B",
        "input_modalities": ["text"],
        "output_modalities": ["text"],
        "thinking": True,
        "tools": True,
        "description": "NVIDIA hybrid Mamba-Transformer MoE model (Text → Text)",
    },

    # -----------------------------------------------------------------
    # 👇 ADD YOUR FUTURE NVIDIA MODELS BELOW Following This Pattern 👇
    # (You can paste a simple string OR a dict like above)
    # -----------------------------------------------------------------
    # "meta/llama-3.2-90b-vision-instruct",
    # "deepseek-ai/deepseek-r1",
    # "qwen/qwen2.5-coder-32b-instruct",
    # {
    #     "id": "nvidia/model-id-here",
    #     "name": "Custom Name Here",
    #     "input_modalities": ["text", "image"],
    #     "output_modalities": ["text"],
    #     "thinking": True,
    #     "tools": True,
    #     "description": "Notes for CLI display",
    # },
]


# =====================================================================
# INTERNAL STATE & SYNCHRONIZATION WITH ENGINE REGISTRY
# =====================================================================
_catalog_lock = threading.RLock()

PREFERENCES_FILE = os.path.abspath("cli_preferences.json")


def _persist_preferences(updates):
    """
    Best-effort persistence of runtime preferences (same `cli_preferences.json`
    file the CLI's ConfigStore owns) so Auto-Best mode survives restarts.
    """
    prefs = {}
    try:
        if os.path.exists(PREFERENCES_FILE):
            with open(PREFERENCES_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    prefs = data
    except Exception:
        prefs = {}

    prefs.update(updates)
    prefs["updated_at"] = datetime.now().isoformat()

    try:
        with open(PREFERENCES_FILE, "w", encoding="utf-8") as f:
            json.dump(prefs, f, indent=2, ensure_ascii=False)
    except Exception:
        pass


def _normalize_model_entry(entry, index=1):
    """
    Normalizes either a plain string ("org/model-name") or a metadata dict
    into a standard dictionary structure for `cli.py` and `engine.model_registry`.
    """
    if isinstance(entry, str):
        model_id = entry.strip()
        if not model_id:
            return None
        short_title = model_id.split("/")[-1] if "/" in model_id else model_id
        return {
            "index": index,
            "id": model_id,
            "name": short_title,
            "vision": True,
            "video": False,
            "input_modalities": ["text", "image"],
            "output_modalities": ["text"],
            "thinking_capable": True,
            "tools_capable": True,
            "description": f"NVIDIA NIM Model ({model_id})",
        }

    if isinstance(entry, dict):
        model_id = str(entry.get("id") or entry.get("model") or "").strip()
        if not model_id:
            return None
        short_title = model_id.split("/")[-1] if "/" in model_id else model_id

        input_mods = normalize_modalities(entry.get("input_modalities"))
        if not input_mods:
            legacy_vision = bool(entry.get("vision", True))
            input_mods = ["text", "image"] if legacy_vision else ["text"]
            if entry.get("video") and "video" not in input_mods:
                input_mods.append("video")
        if "text" not in input_mods:
            input_mods.insert(0, "text")
        output_mods = normalize_modalities(entry.get("output_modalities")) or ["text"]

        return {
            "index": index,
            "id": model_id,
            "name": str(entry.get("name") or short_title).strip(),
            "vision": "image" in input_mods,
            "video": "video" in input_mods,
            "input_modalities": input_mods,
            "output_modalities": output_mods,
            "thinking_capable": bool(entry.get("thinking", entry.get("thinking_capable", True))),
            "tools_capable": bool(entry.get("tools", entry.get("tools_capable", True))),
            "description": str(entry.get("description") or f"NVIDIA NIM Model ({model_id})").strip(),
        }

    return None


def sync_catalog_to_engine():
    """
    Reads `AVAILABLE_MODELS` (plus any custom runtime-registered models in the engine)
    and registers all of them into `engine.model_registry` so both `/v1/models`
    and `cli.py` automatically see every model.
    """
    with _catalog_lock:
        catalog = []
        seen_ids = set()

        # Ensure DEFAULT_MODEL is always present if AVAILABLE_MODELS was emptied
        raw_entries = list(AVAILABLE_MODELS) if AVAILABLE_MODELS else [DEFAULT_MODEL]

        for entry in raw_entries:
            norm = _normalize_model_entry(entry, index=len(catalog) + 1)
            if not norm or norm["id"] in seen_ids:
                continue
            seen_ids.add(norm["id"])
            catalog.append(norm)

            # Register in nvidia_rp_cleaner.py's engine singleton
            engine.register_model(
                model_id=norm["id"],
                vision=norm["vision"],
                thinking_capable=norm["thinking_capable"],
                tools_capable=norm["tools_capable"],
                description=norm["description"],
                input_modalities=norm["input_modalities"],
                output_modalities=norm["output_modalities"],
                video=norm["video"],
            )

        # Also include any models dynamically registered at runtime via API/CLI
        for m_id, meta in list(engine.model_registry.items()):
            if m_id not in seen_ids:
                seen_ids.add(m_id)
                meta_input_mods = normalize_modalities(meta.get("input_modalities"))
                if not meta_input_mods:
                    meta_input_mods = ["text", "image"] if meta.get("vision", True) else ["text"]
                    if meta.get("video") and "video" not in meta_input_mods:
                        meta_input_mods.append("video")
                meta_output_mods = normalize_modalities(meta.get("output_modalities")) or ["text"]
                catalog.append({
                    "index": len(catalog) + 1,
                    "id": m_id,
                    "name": m_id.split("/")[-1] if "/" in m_id else m_id,
                    "vision": "image" in meta_input_mods,
                    "video": "video" in meta_input_mods,
                    "input_modalities": meta_input_mods,
                    "output_modalities": meta_output_mods,
                    "thinking_capable": bool(meta.get("thinking_capable", True)),
                    "tools_capable": bool(meta.get("tools_capable", True)),
                    "description": str(meta.get("description") or m_id),
                })

        return catalog


# =====================================================================
# PYTHON API FOR `cli.py` (Auto-lists & switches models by number or ID)
# =====================================================================
def get_available_models():
    """
    Returns the complete, numbered list of models for `cli.py` to display.
    Each item includes `is_active: True/False` so the CLI can highlight the active one.
    """
    catalog = sync_catalog_to_engine()
    active_id = engine.config.get("active_model", DEFAULT_MODEL)
    for item in catalog:
        item["is_active"] = (item["id"] == active_id)
    return catalog


def get_active_model():
    """Returns the currently active NVIDIA model ID."""
    return engine.config.get("active_model", DEFAULT_MODEL)


def switch_model(selection, force_active_model=None):
    """
    Switches the active model in the engine.
    `selection` can be:
      - An integer or numeric string (1-based index from the CLI menu, e.g. `1` or `"2"`)
      - A full model ID string (e.g. `"nvidia/nemotron-3.5-super-vl-120b-a12b"`)
      - A partial model name / display name match

    This is the *manual* switch path (CLI menu, REST API): it always disables
    Auto-Best mode so the user's explicit choice sticks until they re-enable it.
    """
    # Explicit manual switch always disables Auto-Best mode
    auto_was_on = bool(engine.config.get("auto_select_model", False))
    if auto_was_on:
        engine.update_config({"auto_select_model": False})
        _persist_preferences({"auto_select_model": False})

    catalog = get_available_models()
    target_model_id = None

    # 1. Check if selection is a 1-based menu index (e.g., 1, 2, "1", "2")
    if isinstance(selection, int) or (isinstance(selection, str) and selection.strip().isdigit()):
        idx = int(selection)
        for item in catalog:
            if item["index"] == idx:
                target_model_id = item["id"]
                break
        if not target_model_id:
            raise ValueError(
                f"Invalid model number '{idx}'. Available range: 1 to {len(catalog)}."
            )

    # 2. Check if selection is a model ID or name string
    elif isinstance(selection, str):
        cleaned_sel = selection.strip()
        if not cleaned_sel:
            raise ValueError("Model selection cannot be empty.")

        # Exact ID match
        for item in catalog:
            if item["id"].lower() == cleaned_sel.lower():
                target_model_id = item["id"]
                break

        # Display name or partial substring match
        if not target_model_id:
            for item in catalog:
                if cleaned_sel.lower() in item["id"].lower() or cleaned_sel.lower() in item["name"].lower():
                    target_model_id = item["id"]
                    break

        # If not in catalog yet, allow switching & auto-registering any valid "org/model" ID
        if not target_model_id:
            target_model_id = cleaned_sel

    if not target_model_id:
        raise ValueError("Could not resolve model selection.")

    previous_model, active_model = engine.switch_model(target_model_id, register_if_missing=True)

    if force_active_model is not None:
        engine.update_config({"force_active_model": bool(force_active_model)})

    return {
        "status": "switched",
        "previous_model": previous_model,
        "active_model": active_model,
        "force_active_model": engine.config.get("force_active_model", True),
        "auto_select_disabled": auto_was_on,
        "available_models": get_available_models(),
    }


def add_model_at_runtime(
    model_id,
    name="",
    description="",
    vision=True,
    thinking=True,
    tools=True,
    input_modalities=None,
    output_modalities=None,
    video=False,
):
    """
    Allows `cli.py` to temporarily or dynamically add a model ID during a session
    even if the user hasn't edited `AVAILABLE_MODELS` yet.
    """
    model_id = str(model_id or "").strip()
    if not model_id:
        raise ValueError("Model ID cannot be empty.")

    input_mods = normalize_modalities(input_modalities)
    if not input_mods:
        input_mods = ["text", "image"] if vision else ["text"]
        if video and "video" not in input_mods:
            input_mods.append("video")
    if "text" not in input_mods:
        input_mods.insert(0, "text")
    output_mods = normalize_modalities(output_modalities) or ["text"]

    with _catalog_lock:
        # Avoid duplicates in AVAILABLE_MODELS
        existing_ids = [m["id"] for m in get_available_models()]
        if model_id not in existing_ids:
            AVAILABLE_MODELS.append({
                "id": model_id,
                "name": name or (model_id.split("/")[-1] if "/" in model_id else model_id),
                "vision": "image" in input_mods,
                "video": "video" in input_mods,
                "input_modalities": input_mods,
                "output_modalities": output_mods,
                "thinking": bool(thinking),
                "tools": bool(tools),
                "description": description or f"NVIDIA NIM Model ({model_id})",
            })

    return get_available_models()


# =====================================================================
# 🤖 AUTO-BEST MODEL MODE (Health Probing & Fastest-Model Selection)
# =====================================================================
# When `engine.config["auto_select_model"]` is enabled:
#   1. Every catalog model is probed with a tiny (max_tokens=1) upstream request
#      and measured for latency / availability.
#   2. The fastest healthy model is automatically used for requests.
#   3. Hysteresis avoids flapping: the active model is only replaced when the
#      best model is meaningfully faster (default 25%) or the active one is
#      unhealthy.
#   4. Probing NEVER blocks chat requests — cached results are used and a
#      background thread refreshes them when stale.
#   5. A manual switch (CLI menu or /v1/engine/model) always disables
#      Auto-Best so the user's explicit pick sticks.

_HEALTH_STALE_AFTER = 300.0        # seconds before cached probe results count as stale
_AUTO_LOOP_INTERVAL = 600.0        # seconds between background re-probes while auto mode is on
_RATE_LIMIT_PENALTY_MS = 2500      # latency penalty added to HTTP 429 (throttled) probes
_DEFAULT_PROBE_TIMEOUT = (5, 12)   # (connect, read) seconds per probe request

_health_lock = threading.RLock()
_health_results = {}               # model_id -> probe result dict
_last_check_at = 0.0
_check_in_progress = False
_bg_check_pending = False
_auto_loop_started = False


def _pick_best_model(results):
    """Returns the model ID with the lowest latency among healthy probes (or None)."""
    healthy = [
        (mid, int(r.get("latency_ms") or 0))
        for mid, r in (results or {}).items()
        if isinstance(r, dict) and r.get("ok")
    ]
    if not healthy:
        return None
    healthy.sort(key=lambda kv: (kv[1], kv[0]))
    return healthy[0][0]


def probe_model(model_id, timeout=None):
    """
    Sends a tiny (max_tokens=1) chat request for `model_id` directly to NVIDIA's
    upstream API and measures latency / availability.
    Returns {ok, latency_ms, status, error, checked_at}.
    """
    core = nvidia_rp_cleaner
    api_key = core.resolve_engine_api_key()
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    payload = {
        "model": model_id,
        "messages": [{"role": "user", "content": "ping"}],
        "max_tokens": 1,
        "stream": False,
    }
    if timeout is None:
        timeout = _DEFAULT_PROBE_TIMEOUT

    started = time.perf_counter()
    try:
        resp = core.http_session.post(
            f"{core.NVIDIA_BASE_URL}/chat/completions",
            headers=headers,
            json=payload,
            timeout=timeout,
        )
        latency_ms = int((time.perf_counter() - started) * 1000)
        code = getattr(resp, "status_code", 0)
        result = {"ok": False, "latency_ms": latency_ms, "status": code, "error": None, "checked_at": time.time()}

        if code == 200:
            result["ok"] = True
        elif code == 429:
            # Model exists and the key works, but it is throttled right now —
            # mark usable but penalize so faster unthrottled models win.
            result["ok"] = True
            result["latency_ms"] = latency_ms + _RATE_LIMIT_PENALTY_MS
            result["error"] = "rate_limited (throttled)"
        else:
            detail = ""
            try:
                detail = str(resp.text)[:160]
            except Exception:
                pass
            result["error"] = f"HTTP {code}: {detail}" if detail else f"HTTP {code}"
        return result
    except Exception as e:
        latency_ms = int((time.perf_counter() - started) * 1000)
        return {
            "ok": False,
            "latency_ms": latency_ms,
            "status": None,
            "error": f"{type(e).__name__}: {str(e)[:160]}",
            "checked_at": time.time(),
        }


def run_health_check(force=False, timeout=None):
    """
    Probes every model in the catalog concurrently and caches latency/availability.
    Skips work when cached results are fresh (unless `force=True`) and guards
    against concurrent duplicate runs. Returns a JSON-safe report dict.
    """
    global _last_check_at, _check_in_progress

    core = nvidia_rp_cleaner
    with _health_lock:
        if _check_in_progress:
            report = get_model_health(refresh=False)
            report["status"] = "already_running"
            return report
        fresh = bool(_health_results) and (time.time() - _last_check_at) < _HEALTH_STALE_AFTER
        if fresh and not force:
            report = get_model_health(refresh=False)
            report["status"] = "cached"
            return report
        _check_in_progress = True

    try:
        if not core.is_valid_nvapi_key(core.resolve_engine_api_key()):
            report = get_model_health(refresh=False)
            report["status"] = "no_api_key"
            report["message"] = (
                "No valid NVIDIA API key configured — set your key in the CLI first, then run the health check."
            )
            return report

        model_ids = [m["id"] for m in get_available_models()]
        results = {}
        results_lock = threading.Lock()

        def _probe_worker(mid):
            res = probe_model(mid, timeout=timeout)
            with results_lock:
                results[mid] = res

        read_limit = _DEFAULT_PROBE_TIMEOUT[1] if timeout is None else float(timeout[1] if isinstance(timeout, (tuple, list)) else timeout)
        threads = []
        for mid in model_ids:
            t = threading.Thread(target=_probe_worker, args=(mid,), name=f"Probe-{mid.split('/')[-1]}", daemon=True)
            t.start()
            threads.append(t)
        for t in threads:
            t.join(timeout=read_limit + 10.0)

        with _health_lock:
            _health_results.clear()
            _health_results.update(results)
            _last_check_at = time.time()

        healthy_count = sum(1 for r in results.values() if r.get("ok"))
        best = _pick_best_model(results)

        auto_selection = None
        if engine.config.get("auto_select_model", False):
            auto_selection = auto_select_best_model()

        return {
            "status": "completed",
            "checked_at": _last_check_at,
            "probed": len(results),
            "healthy": healthy_count,
            "best_model": best,
            "results": results,
            "auto_selection": auto_selection,
        }
    finally:
        with _health_lock:
            _check_in_progress = False


def get_model_health(refresh=False):
    """
    Returns the cached health report for the CLI/TUI and REST API:
    per-model probe results, the current best model, and Auto-Best state.
    """
    if refresh:
        return run_health_check(force=True)

    with _health_lock:
        results = {mid: dict(r) for mid, r in _health_results.items()}
        last = _last_check_at
        in_progress = _check_in_progress

    return {
        "auto_select_model": bool(engine.config.get("auto_select_model", False)),
        "auto_failover": bool(engine.config.get("auto_failover", True)),
        "active_model": engine.config.get("active_model", DEFAULT_MODEL),
        "best_model": _pick_best_model(results),
        "last_check_seconds_ago": round(time.time() - last, 1) if last else None,
        "check_in_progress": in_progress,
        "total_models": len(get_available_models()),
        "results": results,
    }


def auto_select_best_model(force_switch=False, min_improvement=0.25):
    """
    Switches the active model to the fastest healthy probed model.
    Hysteresis: keeps the current model unless it is unhealthy or the best is
    at least `min_improvement` (25%) faster. `force_switch=True` always moves
    to the best model (used by the 'pick best now' CLI/REST action).
    """
    current = engine.config.get("active_model", DEFAULT_MODEL)
    with _health_lock:
        results = {mid: dict(r) for mid, r in _health_results.items()}
    best = _pick_best_model(results)

    if not best:
        return {"switched": False, "kept_model": current, "active_model": current, "reason": "no healthy model available"}
    if best == current:
        return {"switched": False, "kept_model": current, "active_model": current, "reason": "already using the best model"}

    cur = results.get(current)
    best_result = results.get(best, {})
    reason = "current model unhealthy"
    if (not force_switch) and isinstance(cur, dict) and cur.get("ok"):
        cur_latency = int(cur.get("latency_ms") or 0)
        best_latency = int(best_result.get("latency_ms") or 0)
        if best_latency >= cur_latency * (1.0 - min_improvement):
            return {
                "switched": False,
                "kept_model": current,
                "active_model": current,
                "reason": f"current model within {int(min_improvement * 100)}% of best ({best_latency}ms vs {cur_latency}ms)",
            }
        reason = f"best model is faster ({best_latency}ms vs {cur_latency}ms)"

    previous = current
    engine.switch_model(best)
    return {
        "switched": True,
        "previous_model": previous,
        "active_model": engine.config.get("active_model", DEFAULT_MODEL),
        "reason": "manual best-model selection" if force_switch else reason,
        "best_latency_ms": best_result.get("latency_ms"),
    }


def resolve_auto_model():
    """
    Per-request Auto-Best resolver (wired into nvidia_rp_cleaner.resolve_target_model).
    Uses cached probe results so requests are never blocked by probing; if data
    is missing or stale, a background refresh is kicked off asynchronously.
    """
    with _health_lock:
        has_data = bool(_health_results)
        stale = (not _last_check_at) or ((time.time() - _last_check_at) > _HEALTH_STALE_AFTER)
    if (not has_data) or stale:
        _kick_off_background_check()

    auto_select_best_model()
    return engine.config.get("active_model", DEFAULT_MODEL)


def get_failover_candidates(exclude=None, limit=2):
    """
    Returns up to `limit` healthy model IDs ordered by probe latency (fastest
    first), excluding `exclude`. Used by nvidia_rp_cleaner for in-flight
    failover when the active model fails or hangs mid-request.
    """
    with _health_lock:
        has_data = bool(_health_results)
        results = {mid: dict(r) for mid, r in _health_results.items()}
    if not has_data:
        # No probe data yet — warm up the cache in the background for next time.
        _kick_off_background_check()

    healthy = [
        (mid, int(r.get("latency_ms") or 0))
        for mid, r in results.items()
        if isinstance(r, dict) and r.get("ok") and mid != exclude
    ]
    healthy.sort(key=lambda kv: (kv[1], kv[0]))
    return [mid for mid, _ in healthy[: max(0, int(limit))]]


def on_model_failure(model_id, error_detail=None):
    """
    Called by nvidia_rp_cleaner when a model fails or hangs during a live
    request (HTTP 5xx/408/429, timeout, or a stream that died mid-generation).
    Marks it unhealthy in the probe cache so Auto-Best and failover avoid it,
    and kicks a background re-probe when auto mode is enabled.
    """
    with _health_lock:
        prev = _health_results.get(model_id, {})
        _health_results[model_id] = {
            "ok": False,
            "latency_ms": prev.get("latency_ms"),
            "status": None,
            "error": f"live request failure: {str(error_detail or 'unknown')[:120]}",
            "checked_at": time.time(),
        }
    if engine.config.get("auto_select_model", False):
        _kick_off_background_check()


def _kick_off_background_check():
    """Starts a one-shot daemon thread that refreshes probe data without blocking requests."""
    global _bg_check_pending
    with _health_lock:
        if _check_in_progress or _bg_check_pending:
            return
        _bg_check_pending = True

    def _worker():
        global _bg_check_pending
        try:
            run_health_check(force=False)
            if engine.config.get("auto_select_model", False):
                auto_select_best_model()
        except Exception as e:
            print(f"[Auto-Health Background Check Error]: {e}")
        finally:
            with _health_lock:
                _bg_check_pending = False

    threading.Thread(target=_worker, name="NVIDIAFKU-AutoHealthCheck", daemon=True).start()


def request_background_health_check():
    """Public helper for cli.py to warm up probe data without blocking startup."""
    _kick_off_background_check()


def set_auto_mode(enabled, run_check=True):
    """
    Enables/disables Auto-Best mode (used by the CLI, TUI, and REST API).
    Persists the preference to cli_preferences.json and, when enabling,
    immediately probes all models and selects the best one.
    """
    enabled = bool(enabled)
    engine.update_config({"auto_select_model": enabled})
    _persist_preferences({"auto_select_model": enabled})

    result = {
        "auto_select_model": enabled,
        "active_model": engine.config.get("active_model", DEFAULT_MODEL),
    }
    if enabled and run_check:
        check = run_health_check(force=True)
        result["health_status"] = check.get("status")
        result["best_model"] = check.get("best_model")
        result["message"] = check.get("message")
        if check.get("status") == "completed":
            result["selection"] = auto_select_best_model(force_switch=True)
        result["active_model"] = engine.config.get("active_model", DEFAULT_MODEL)
    return result


def start_auto_health_loop(interval=_AUTO_LOOP_INTERVAL):
    """
    Background daemon: periodically re-probes all models and re-selects the
    best one while Auto-Best mode is enabled. Started once from cli.py.
    """
    global _auto_loop_started
    with _health_lock:
        if _auto_loop_started:
            return
        _auto_loop_started = True

    def _loop():
        while True:
            time.sleep(interval)
            try:
                if engine.config.get("auto_select_model", False):
                    run_health_check(force=True)
                    auto_select_best_model()
            except Exception as e:
                print(f"[Auto-Health Loop Error]: {e}")

    threading.Thread(target=_loop, name="NVIDIAFKU-AutoHealthLoop", daemon=True).start()


# =====================================================================
# REST ENDPOINT FOR `cli.py` (`/v1/engine/models/catalog`)
# =====================================================================
_ROUTES_ATTACHED = False


def _attach_model_catalog_routes():
    """
    Attaches `/v1/engine/models/catalog` onto the shared Flask `app` so `cli.py`
    can query the numbered list and switch models by index or ID over HTTP as well
    as via direct Python import.
    """
    global _ROUTES_ATTACHED
    if _ROUTES_ATTACHED:
        return

    @app.route("/v1/engine/models/catalog", methods=["GET", "POST"])
    def model_catalog_endpoint():
        if request.method == "GET":
            models = get_available_models()
            return jsonify({
                "active_model": get_active_model(),
                "force_active_model": engine.config.get("force_active_model", True),
                "total_models": len(models),
                "models": models,
            })

        # POST: switch model by number (index) or ID, or add a new model
        data = request.get_json(force=True, silent=True) or {}
        action = str(data.get("action", "switch")).lower()

        if action == "add":
            new_id = data.get("model") or data.get("id")
            if not new_id:
                return jsonify({"error": "Missing 'model' ID"}), 400
            updated = add_model_at_runtime(
                model_id=new_id,
                name=data.get("name", ""),
                description=data.get("description", ""),
                vision=data.get("vision", True),
                thinking=data.get("thinking", True),
                tools=data.get("tools", True),
                input_modalities=data.get("input_modalities"),
                output_modalities=data.get("output_modalities"),
                video=data.get("video", False),
            )
            return jsonify({
                "status": "added",
                "active_model": get_active_model(),
                "models": updated,
            })

        selection = data.get("selection") or data.get("index") or data.get("model") or data.get("id")
        if selection is None:
            return jsonify({"error": "Provide 'selection', 'index', or 'model' to switch."}), 400

        try:
            result = switch_model(
                selection=selection,
                force_active_model=data.get("force_active_model"),
            )
            return jsonify(result)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400

    @app.route("/v1/engine/models/health", methods=["GET", "POST"])
    def model_health_endpoint():
        if request.method == "GET":
            return jsonify(get_model_health(refresh=False))

        # POST: re-probe now; optionally switch straight to the best model
        data = request.get_json(force=True, silent=True) or {}
        report = run_health_check(force=bool(data.get("force", True)))
        selection = None
        if data.get("select"):
            selection = auto_select_best_model(force_switch=True)
        return jsonify({"report": report, "selection": selection})

    @app.route("/v1/engine/auto-model", methods=["GET", "POST"])
    def auto_model_endpoint():
        if request.method == "GET":
            return jsonify({
                "auto_select_model": bool(engine.config.get("auto_select_model", False)),
                "active_model": engine.config.get("active_model", DEFAULT_MODEL),
                "health": get_model_health(refresh=False),
            })

        data = request.get_json(force=True, silent=True) or {}
        if "enabled" not in data:
            return jsonify({"error": "Provide 'enabled': true/false to toggle Auto-Best mode."}), 400
        result = set_auto_mode(bool(data.get("enabled")), run_check=bool(data.get("run_check", True)))
        return jsonify({"status": "auto_mode_updated", **result})

    _ROUTES_ATTACHED = True


# Automatically sync the catalog and attach routes on import
sync_catalog_to_engine()
_attach_model_catalog_routes()

# Wire the per-request Auto-Best resolver, failover candidates, and failure
# tracking into the engine, then start the background health loop daemon
# (the loop only acts when auto mode is enabled).
engine.auto_model_resolver = resolve_auto_model
engine.failover_candidates_provider = get_failover_candidates
engine.on_model_failure = on_model_failure
start_auto_health_loop()