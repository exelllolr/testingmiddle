"""
Shared utilities for Selectel Mobile Farm device automation.

This module replaces bs_helpers.py for Selectel device farm.
It maintains compatibility with the existing Google auth flow while
adapting to Selectel's Appium-based infrastructure.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, MutableMapping, Optional, Sequence, Tuple

import yaml
from appium import webdriver
from appium.options.android import UiAutomator2Options
from appium.webdriver.common.appiumby import AppiumBy
from appium.webdriver.extensions.android.nativekey import AndroidKey
from dotenv import load_dotenv
from selenium.common.exceptions import NoSuchElementException, TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

# Import Google auth helpers from bs_helpers
# These functions work with standard Appium driver, so they're compatible
try:
    from bs_helpers import (
        activate_settings,
        enter_backup_code,
        enter_google_login,
        enter_google_password,
        finalize_google_auth,
        navigate_to_accounts,
        open_manage_accounts,
        press_home,
        tap_add_account_google,
        wait_for_backup_field,
        wait_for_password_field,
    )
except ImportError:
    # Fallback if bs_helpers is not available
    pass

MAX_WAIT_SHORT = 8.0
MAX_WAIT_LONG = 15.0
AGENT_LOG_PATH = Path(__file__).parent / "logs" / "agent_debug.log"


def agent_log(hypothesis_id: str, location: str, message: str, data: Mapping) -> None:
    """Append a single NDJSON debug log line (do not log secrets)."""
    payload = {
        "sessionId": "debug-session",
        "runId": "run1",
        "hypothesisId": hypothesis_id,
        "location": location,
        "message": message,
        "data": dict(data),
        "timestamp": int(time.time() * 1000),
    }
    log_path = AGENT_LOG_PATH
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as fp:
        fp.write(json.dumps(payload, ensure_ascii=True) + "\n")


def load_device_farm_options(config_path: Path) -> Tuple[UiAutomator2Options, str, dict]:
    """
    Load Selectel Mobile Farm capabilities from yaml + .env.
    
    Based on Selectel example: uses standard Appium capabilities.
    Format matches mobile-farm-appium-example structure.
    
    Required env variables:
    - SELECTEL_APPIUM_HOST (default: 127.0.0.1)
    - SELECTEL_APPIUM_PORT (default: 4723)
    - SELECTEL_DEVICE_UDID (required - device serial from 'adb devices')
    """
    load_dotenv(config_path.with_name(".env"))
    cfg = {}
    if config_path.exists():
        with open(config_path, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}

    # Get Appium connection details (hostname:port format like Selectel example)
    appium_host = os.getenv("SELECTEL_APPIUM_HOST") or cfg.get("appium_host") or "127.0.0.1"
    appium_port = int(os.getenv("SELECTEL_APPIUM_PORT") or cfg.get("appium_port") or 4723)
    
    # Build Appium URL
    # Appium 2/3 use base path "/" by default (session at /session). Use no /wd/hub for Appium 2+.
    appium_url = os.getenv("SELECTEL_APPIUM_URL")
    if not appium_url:
        appium_url = f"http://{appium_host}:{appium_port}"

    # UDID is required (device serial number); expand ${VAR} from env if present in yaml
    udid = os.getenv("SELECTEL_DEVICE_UDID") or cfg.get("udid") or ""
    if isinstance(udid, str) and "${" in udid:
        udid = re.sub(r"\$\{(\w+)\}", lambda m: (os.getenv(m.group(1)) or ""), udid)
    udid = (udid or "").strip()
    if not udid:
        raise RuntimeError(
            "SELECTEL_DEVICE_UDID не задан. Добавьте в .env строку с устройством из 'adb devices', например:\n"
            "  SELECTEL_DEVICE_UDID=adb.mobfarm.selectel.ru:9057"
        )

    options = UiAutomator2Options()
    
    # Standard Appium capabilities (matching Selectel example format)
    options.set_capability("platformName", "Android")
    options.set_capability("automationName", "UiAutomator2")
    options.set_capability("udid", udid)
    
    def _from_env_or_cfg(env_key: str, cfg_key: str) -> Optional[str]:
        """Get value from env or cfg; ignore cfg if it looks like unexpanded placeholder (${...})."""
        v = os.getenv(env_key)
        if v:
            return v
        v = cfg.get(cfg_key) or cfg.get(cfg_key.replace("_", ""))
        if v and isinstance(v, str) and "${" in v:
            return None  # unexpanded placeholder in yaml
        return v

    # Device name (optional, for logging)
    device_name = _from_env_or_cfg("SELECTEL_DEVICE_NAME", "device_name") or "Android Device"
    options.set_capability("deviceName", device_name)

    # Platform version (optional) - only from env or real yaml value
    platform_version = _from_env_or_cfg("SELECTEL_PLATFORM_VERSION", "platform_version")
    if platform_version:
        options.set_capability("platformVersion", platform_version)

    # App path (мы НЕ передаём как capability "app", чтобы Appium не пытался
    # автоматически ставить тяжёлый APK при создании сессии — это часто бьётся
    # об ограничение androidInstallTimeout на удалённых девайсах Selectel).
    # APK MLBB ставим вручную позже через install_mlbb().
    app_path = os.getenv("APP_PATH") or _from_env_or_cfg("APP_PATH", "app_path")
    if app_path and "${" not in str(app_path):
        app_path = str(app_path).strip()
        if app_path and not os.path.isabs(app_path):
            app_path = str(Path(app_path).resolve())
        if app_path and not os.path.exists(app_path):
            app_path = None
    else:
        app_path = None

    # Additional capabilities from config (skip unexpanded placeholders)
    for key, val in (cfg.get("capabilities") or {}).items():
        if val is not None and (not isinstance(val, str) or "${" not in val):
            options.set_capability(key, val)

    agent_log(
        "H_load",
        "device_farm_helpers:load_device_farm_options",
        "Built capabilities",
        {
            "platformName": "Android",
            "automationName": "UiAutomator2",
            "udid": udid,
            "deviceName": device_name,
            "platformVersion": platform_version or "not set",
            "appium_url": appium_url,
            "app_path": app_path or "not set",
        },
    )
    return options, appium_url, {**cfg, "udid": udid}


def _get_adb_device_status(udid: str) -> Optional[str]:
    """Return status of device in 'adb devices' ('device', 'offline', 'unauthorized') or None if not in list."""
    try:
        r = subprocess.run(
            ["adb", "devices"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if r.returncode != 0:
            return None
        for line in (r.stdout or "").splitlines():
            line = line.strip()
            if not line or line.startswith("List of"):
                continue
            parts = line.split()
            if len(parts) >= 2 and parts[0] == udid:
                return parts[1]
        return None
    except Exception:
        return None


def _check_adb_device_connected(udid: str) -> bool:
    """Return True if udid appears in 'adb devices' with status 'device'."""
    return _get_adb_device_status(udid) == "device"


def _ensure_adb_connected(udid: str) -> bool:
    """Подключить устройство по ADB: connect при отсутствии, при offline — disconnect + connect. True только если статус 'device'."""
    if _check_adb_device_connected(udid):
        return True
    status = _get_adb_device_status(udid)
    # Если устройство offline — переподключить
    if status == "offline":
        try:
            subprocess.run(["adb", "disconnect", udid], capture_output=True, text=True, timeout=5)
            time.sleep(2.0)
        except Exception:
            pass
    try:
        subprocess.run(
            ["adb", "connect", udid],
            capture_output=True,
            text=True,
            timeout=15,
        )
        time.sleep(4.0)
    except Exception:
        pass
    if _check_adb_device_connected(udid):
        return True
    # Повторная попытка при offline (иногда помогает подождать и connect снова)
    if status == "offline":
        time.sleep(3.0)
        try:
            subprocess.run(["adb", "connect", udid], capture_output=True, text=True, timeout=15)
            time.sleep(3.0)
        except Exception:
            pass
    return _check_adb_device_connected(udid)


def _check_appium_reachable(remote_url: str) -> None:
    """Raise RuntimeError with clear message if Appium server is not running."""
    err_msg = (
        "Appium не запущен. Подключение к 127.0.0.1:4723 отклонено.\n\n"
        "Сделайте одно из двух:\n"
        "  1) В отдельном терминале выполните:  appium\n"
        "     Затем снова:  python -m pytest test_e2e_selectel_mlbb.py -v -m e2e\n"
        "  2) Или одной командой:  powershell -ExecutionPolicy Bypass -File run_e2e.ps1"
    )
    try:
        req = urllib.request.Request(
            remote_url.rstrip("/") + "/status",
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=5):
            return
    except urllib.error.URLError as e:
        reason = str(getattr(e, "reason", e))
        if "10061" in reason or "10061" in str(e) or "refused" in reason.lower() or "refused" in str(e).lower():
            raise RuntimeError(err_msg) from e
        raise RuntimeError(f"Не удалось подключиться к Appium ({remote_url}): {e}") from e
    except OSError as e:
        if e.errno == 10061 or "10061" in str(e) or "refused" in str(e).lower():
            raise RuntimeError(err_msg) from e
        raise
    except Exception as e:
        if "10061" in str(e) or "refused" in str(e).lower():
            raise RuntimeError(err_msg) from e
        raise


@dataclass
class SessionArtifacts:
    """Session artifacts for device farm (simplified compared to BrowserStack)."""
    session_id: str
    logs_dir: Path
    downloaded: set[str] = field(default_factory=set)


class DeviceFarmSessionManager:
    """
    Manage driver lifecycle for Selectel Mobile Farm.
    
    This replaces BrowserStackSessionManager for Selectel device farm.
    Simplified compared to BrowserStack version since Selectel doesn't provide
    automatic log collection via API.
    """

    def __init__(self, config_path: Path, logs_root: Optional[Path] = None):
        self.config_path = config_path
        self.logs_root = logs_root or (Path(__file__).parent / "logs")
        self.driver: Optional[webdriver.Remote] = None
        self.session_id: Optional[str] = None
        self._options = None
        self._remote_url = None

    def ensure_driver(self) -> webdriver.Remote:
        """Create and return Appium driver connected to Selectel device farm."""
        if self.driver:
            return self.driver
        
        options, remote_url, extra = load_device_farm_options(self.config_path)
        _check_appium_reachable(remote_url)
        udid = (extra or {}).get("udid", "")
        if udid and not _ensure_adb_connected(udid):
            status = _get_adb_device_status(udid) or "не в списке"
            msg = (
                f"Устройство {udid} недоступно по ADB (текущий статус: {status}).\n\n"
                "Если в 'adb devices' статус offline:\n"
                f"  1) adb disconnect {udid}\n"
                f"  2) подождите 2–3 сек, затем: adb connect {udid}\n"
                "  3) adb devices — должен быть статус 'device'.\n\n"
                "Если не помогает: adb kill-server, затем adb start-server и снова adb connect."
            )
            raise RuntimeError(msg)
        agent_log(
            "H_driver",
            "device_farm_helpers:ensure_driver",
            "Creating Remote driver",
            {"remote_url_masked": remote_url.split("@")[-1] if "@" in remote_url else remote_url},
        )
        self.driver = webdriver.Remote(command_executor=remote_url, options=options)
        self.session_id = self.driver.session_id
        
        agent_log(
            "H_driver",
            "device_farm_helpers:ensure_driver",
            "Driver created",
            {"session_id": self.session_id},
        )
        
        self._options = options
        self._remote_url = remote_url
        return self.driver

    def collect_logs(self) -> SessionArtifacts:
        """
        Collect logs from device farm session.
        
        Note: Selectel doesn't provide automatic log collection via API.
        Logs should be collected manually via ADB if needed.
        """
        session_id = self.session_id or (self.driver.session_id if self.driver else None)
        if not session_id:
            raise RuntimeError("Device farm session id is missing; cannot collect logs.")

        logs_dir = self.logs_root / str(session_id)
        logs_dir.mkdir(parents=True, exist_ok=True)

        # Close driver if still open
        if self.driver:
            try:
                self.driver.quit()
            finally:
                self.driver = None

        agent_log(
            "H_logs",
            "device_farm_helpers:collect_logs",
            "Finished log collection",
            {"session_id": session_id, "logs_dir": str(logs_dir)},
        )
        
        return SessionArtifacts(
            session_id=session_id,
            logs_dir=logs_dir,
            downloaded=set(),  # No automatic downloads for Selectel
        )


def search_markers_in_logs(
    logs_dir: Path,
    markers: Iterable[str],
    files: Sequence[str] = ("agent_debug.log",),
) -> Dict[str, bool]:
    """
    Search for markers in collected log files.
    
    Simplified version compared to BrowserStack since we only have agent logs.
    """
    results: Dict[str, bool] = {}
    cache: Dict[str, str] = {}
    
    for marker in markers:
        found = False
        for fname in files:
            path = logs_dir / fname
            if fname == "agent_debug.log":
                alt = logs_dir.parent / "agent_debug.log"
                path = alt if alt.exists() else path
            if not path.exists():
                continue
            if fname not in cache:
                cache[fname] = path.read_text(encoding="utf-8", errors="ignore")
            if marker in cache[fname]:
                found = True
                break
        results[marker] = found
    return results


def annotate_session(driver: Optional[webdriver.Remote], marker: str) -> None:
    """
    Log annotation marker (simplified for Selectel).
    
    Selectel doesn't have BrowserStack's annotation system,
    so we just log to agent log.
    """
    if driver:
        agent_log("H_annotate", "device_farm_helpers:annotate_session", marker, {})


def mark_stage(
    agent_id: str,
    stage: str,
    message: str,
    data: Mapping | None = None,
    driver: Optional[webdriver.Remote] = None,
) -> str:
    """Log a stage marker and return marker text."""
    marker = f"[{agent_id}:{stage}] {message}"
    agent_log(agent_id, f"stage:{stage}", marker, data or {})
    annotate_session(driver, marker)
    return marker


# MLBB-specific helpers

MLBB_WAIT_LAUNCH = 15.0
MLBB_WAIT_LOGIN_BUTTON = 20.0
PLAY_STORE_PACKAGE = "com.android.vending"
MLBB_PLAY_INSTALL_WAIT = 300.0  # max seconds to wait for Play Store install
PLAY_STORE_SIGNIN_WAIT = 15.0


def _dismiss_play_store_overlays(driver: webdriver.Remote, attempts: int = 6) -> None:
    """
    Dismiss Play Store offers / popups: tap anywhere + click common buttons.
    Best-effort; safe to call repeatedly.
    """
    # Важно: НЕ тапаем по центру экрана (можно открыть карточку рекомендации вроде Block Blast).
    # Вместо этого пытаемся нажать явные кнопки закрытия/пропуска или жмём Back.
    buttons = [
        "Пропустить", "Skip",
        "Не сейчас", "Not now",
        "Нет, спасибо", "No thanks",
        "Позже", "Later",
        "Понятно", "Got it",
        "Ок", "OK", "Ok",
        "Закрыть", "Close",
        "Отмена", "Cancel",
    ]
    # Иногда попап закрывается крестиком (content-desc) или кнопкой "X"
    close_desc = ["Close", "Закрыть", "Dismiss", "Cancel"]
    for _ in range(max(1, attempts)):
        agent_log("H_mlbb", "device_farm_helpers:play_store", "Dismiss overlays attempt", {})
        # 1) Крестик/закрытие по content-desc
        for d in close_desc:
            try:
                el = driver.find_element(
                    AppiumBy.ANDROID_UIAUTOMATOR,
                    f'new UiSelector().descriptionContains("{d}").clickable(true)',
                )
                if el and el.is_displayed():
                    el.click()
                    agent_log("H_mlbb", "device_farm_helpers:play_store", "Closed overlay by description", {"desc": d})
                    time.sleep(1.0)
                    break
            except Exception:
                continue
        # 2) Кнопки текстом
        for t in buttons:
            try:
                el = driver.find_element(
                    AppiumBy.ANDROID_UIAUTOMATOR,
                    f'new UiSelector().textContains("{t}").clickable(true)',
                )
                if el and el.is_displayed():
                    el.click()
                    agent_log("H_mlbb", "device_farm_helpers:play_store", "Clicked overlay button", {"text": t})
                    time.sleep(1.0)
                    break
            except Exception:
                continue
        # 3) Back как универсальное закрытие
        try:
            driver.press_keycode(AndroidKey.BACK)
        except Exception:
            pass
        time.sleep(0.7)


def _open_play_store_search(driver: webdriver.Remote) -> Optional[object]:
    """
    Open Play Store search UI and return an input element if found.
    На главном экране НЕ жмём кнопки Ок/Skip — они могут открыть карточку игры. Только поиск.
    """
    search_opened = False
    # 1) Prefer resource-ids (more stable; разные версии Play Store используют разные id)
    id_candidates = [
        "com.android.vending:id/search_box_idle_text",
        "com.android.vending:id/search_box_text_input",
        "com.android.vending:id/search_bar",
        "com.android.vending:id/search_box",
        "com.android.vending:id/search_input",
        "search_box_idle_text",
        "search_box_text_input",
        "search_bar",
        "search_box",
        "search_input",
    ]
    for rid in id_candidates:
        try:
            el = driver.find_element(AppiumBy.ID, rid)
            if el and el.is_displayed():
                agent_log("H_mlbb", "device_farm_helpers:play_store", "Click search by id", {"id": rid})
                el.click()
                time.sleep(1.5)
                search_opened = True
                break
        except Exception:
            continue
    if not search_opened:
        agent_log("H_mlbb", "device_farm_helpers:play_store", "Search bar not found by id, trying text/desc (topmost)", {})

    # 2) Fallback: строка поиска по тексту/описанию — только элемент ВВЕРХУ экрана (шапка)
    try:
        h = (driver.get_window_size() or {}).get("height") or 1920
        top_threshold = int(h * 0.18)
    except Exception:
        top_threshold = 350
    search_selectors = [
        'new UiSelector().textContains("Search for apps")',
        'new UiSelector().textContains("Поиск приложений")',
        'new UiSelector().descriptionContains("Search for apps")',
        'new UiSelector().descriptionContains("Поиск приложений")',
        'new UiSelector().textContains("Поиск")',
        'new UiSelector().descriptionContains("Search")',
        'new UiSelector().descriptionContains("Поиск")',
    ]
    if not search_opened:
        for sel in search_selectors:
            try:
                els = driver.find_elements(AppiumBy.ANDROID_UIAUTOMATOR, sel)
                topmost = None
                min_y = 99999
                for el in els:
                    try:
                        if not el.is_displayed():
                            continue
                        loc = el.location
                        y = loc.get("y", 99999)
                        if y < top_threshold and y < min_y:
                            min_y = y
                            topmost = el
                    except Exception:
                        continue
                if topmost:
                    agent_log("H_mlbb", "device_farm_helpers:play_store", "Click search (topmost in top area)", {"selector": sel[:50], "y": min_y})
                    topmost.click()
                    time.sleep(1.5)
                    search_opened = True
                    break
            except Exception as e:
                agent_log("H_mlbb", "device_farm_helpers:play_store", "Fallback selector failed (UIA2 may have crashed)", {"error": str(e)[:80]})
                continue

    # After click, try to get the actual input (с таймаутом, без долгого wait — UIA2 может падать)
    try:
        input_el = WebDriverWait(driver, 5.0).until(
            EC.presence_of_element_located(
                (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().className("android.widget.EditText")')
            )
        )
        if input_el and input_el.is_displayed():
            agent_log("H_mlbb", "device_farm_helpers:play_store", "Search input found (EditText)", {})
            return input_el
    except Exception:
        pass
    try:
        for inp in driver.find_elements(
            AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().className("android.widget.EditText")'
        ):
            if inp.is_displayed():
                return inp
    except Exception:
        pass
    return None


def _clear_search_field(driver: webdriver.Remote, input_el) -> None:
    """Clear Play Store search field (best-effort)."""
    agent_log("H_mlbb", "device_farm_helpers:play_store", "Clearing search field", {})
    try:
        input_el.click()
    except Exception:
        pass
    # Try .clear()
    try:
        input_el.clear()
        time.sleep(0.3)
    except Exception:
        pass
    # If still not empty, send backspaces
    try:
        txt = getattr(input_el, "text", "") or ""
        for _ in range(min(len(txt), 60)):
            driver.press_keycode(AndroidKey.DEL)
    except Exception:
        pass


def _type_search_query(driver: webdriver.Remote, input_el, query: str) -> bool:
    """Type query into Play Store search field using multiple strategies."""
    agent_log("H_mlbb", "device_farm_helpers:play_store", "Typing query", {"query": query})
    try:
        input_el.send_keys(query)
        return True
    except Exception:
        pass
    try:
        driver.execute_script("mobile: type", {"text": query})
        return True
    except Exception:
        pass
    return False


def add_google_account_via_play_store(driver: webdriver.Remote) -> bool:
    """
    Open Google Play Store and tap Sign in / Add account to start Google sign-in flow.
    Use when Settings -> Add account path fails (e.g. Samsung A15 / One UI).
    """
    agent_log("H_google", "device_farm_helpers:add_google_account_via_play_store", "Opening Play Store for sign-in", {})
    try:
        driver.activate_app(PLAY_STORE_PACKAGE)
    except Exception as e:
        agent_log("H_google", "device_farm_helpers:add_google_account_via_play_store", "Failed to open Play Store", {"error": str(e)})
        return False
    time.sleep(5.0)
    # Sign in / Add account: EN and RU
    signin_locators = [
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Sign in")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Войти")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Add account")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Добавить аккаунт")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().descriptionContains("Sign in")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().descriptionContains("Войти")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Sign in to your Google Account")'),
    ]
    for by, value in signin_locators:
        try:
            el = WebDriverWait(driver, 8.0).until(EC.element_to_be_clickable((by, value)))
            if el and el.is_displayed():
                el.click()
                agent_log("H_google", "device_farm_helpers:add_google_account_via_play_store", "Tapped Sign in", {})
                time.sleep(4.0)
                return True
        except TimeoutException:
            continue
        except Exception as e:
            agent_log("H_google", "device_farm_helpers:add_google_account_via_play_store", "Tap failed", {"error": str(e)})
            continue
    agent_log("H_google", "device_farm_helpers:add_google_account_via_play_store", "No Sign in button found", {})
    return False


def _is_mlbb_installed(driver: webdriver.Remote, package: str) -> bool:
    try:
        driver.activate_app(package)
        time.sleep(1.0)
        driver.press_keycode(AndroidKey.HOME)
        return True
    except Exception:
        return False


def _open_play_store_mlbb_page_via_adb(package: str) -> bool:
    """
    Open MLBB page in Play Store via direct ADB intent.

    Это более надёжный путь для Selectel: минуем главный экран Play Маркета
    и любые рандомные рекомендации (Duolingo и т.п.), сразу открываем
    карточку нужного приложения.
    """
    # Загружаем .env, чтобы прочитать SELECTEL_DEVICE_UDID
    load_dotenv(Path(__file__).parent / ".env")
    udid = (os.getenv("SELECTEL_DEVICE_UDID") or "").strip()
    if not udid:
        agent_log(
            "H_mlbb",
            "device_farm_helpers:install_mlbb",
            "Cannot open MLBB via adb – SELECTEL_DEVICE_UDID is empty",
            {},
        )
        return False

    # Убедимся, что устройство доступно по ADB
    if not _ensure_adb_connected(udid):
        agent_log(
            "H_mlbb",
            "device_farm_helpers:install_mlbb",
            "Cannot open MLBB via adb – device not connected",
            {"udid": udid, "status": _get_adb_device_status(udid) or "unknown"},
        )
        return False

    try:
        cmd = [
            "adb",
            "-s",
            udid,
            "shell",
            "am",
            "start",
            "-a",
            "android.intent.action.VIEW",
            "-d",
            f"market://details?id={package}",
        ]
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=20,
        )
        agent_log(
            "H_mlbb",
            "device_farm_helpers:install_mlbb",
            "adb shell start Play Store MLBB",
            {
                "udid": udid,
                "returncode": result.returncode,
                "stdout": (result.stdout or "")[:200],
                "stderr": (result.stderr or "")[:200],
            },
        )
        if result.returncode != 0:
            return False
        # Даём Play Маркету время открыть карточку игры
        time.sleep(5.0)
        return True
    except Exception as e:
        agent_log(
            "H_mlbb",
            "device_farm_helpers:install_mlbb",
            "adb shell intent failed",
            {"error": str(e)[:200], "udid": udid},
        )
        return False


def _open_play_store_mlbb_page(driver: webdriver.Remote, package: str) -> bool:
    """
    Open Play Store on the MLBB app page.
    Prefer intent via mobile: shell if allowed; else open Play Store and search by UI (no adb_shell).
    """
    # 1) Try Appium mobile: shell intent (если включен adb_shell в Appium)
    try:
        driver.execute_script(
            "mobile: shell",
            {
                "command": "am",
                "args": [
                    "start",
                    "-a", "android.intent.action.VIEW",
                    "-d", f"market://details?id={package}",
                ],
            },
        )
        time.sleep(5.0)
        return True
    except Exception as e:
        # Если mobile: shell запрещён (часто на прод‑девайсах) — логируем и падаем на ADB.
        if "adb_shell" in str(e).lower() or "insecure" in str(e).lower():
            agent_log(
                "H_mlbb",
                "device_farm_helpers:install_mlbb",
                "mobile: shell disabled, trying adb-based intent",
                {},
            )
        else:
            agent_log(
                "H_mlbb",
                "device_farm_helpers:install_mlbb",
                "Intent open failed, trying adb-based intent",
                {"error": str(e)[:200]},
            )

    # 1b) Надёжный путь для Selectel — прямой ADB intent до карточки MLBB.
    if _open_play_store_mlbb_page_via_adb(package):
        return True

    # 2) Fallback: open Play Store and search for MLBB by UI (менее надёжно,
    # т.к. можно попасть в рандомную рекомендацию на главном экране)
    try:
        driver.activate_app(PLAY_STORE_PACKAGE)
        agent_log("H_mlbb", "device_farm_helpers:play_store", "Play Store activated", {})
    except Exception as e:
        agent_log("H_mlbb", "device_farm_helpers:install_mlbb", "Failed to open Play Store", {"error": str(e)})
        return False
    time.sleep(5.0)
    # Только Back — закрыть диалог после логина. Не жмём Ок/Skip на главной (откроется рандомная игра).
    try:
        driver.press_keycode(AndroidKey.BACK)
        time.sleep(2.5)
    except Exception:
        pass
    agent_log(
        "H_mlbb",
        "device_farm_helpers:play_store",
        "Going straight to search (no overlay clicks)",
        {},
    )
    input_el = _open_play_store_search(driver)
    if not input_el:
        # Повтор: иногда UiAutomator2 падает или экран ещё не готов — Back и ещё одна попытка
        agent_log("H_mlbb", "device_farm_helpers:install_mlbb", "Search not found, retrying after Back", {})
        try:
            driver.press_keycode(AndroidKey.BACK)
            time.sleep(3.0)
        except Exception:
            pass
        input_el = _open_play_store_search(driver)
    if not input_el:
        agent_log(
            "H_mlbb",
            "device_farm_helpers:install_mlbb",
            "Play Store search input not found",
            {},
        )
        return False
    _clear_search_field(driver, input_el)
    # Проверка: если после clear остался текст — ещё раз backspace'ами
    try:
        if (getattr(input_el, "text", "") or "").strip():
            _clear_search_field(driver, input_el)
    except Exception:
        pass
    # Бьем точно по названию игры, чтобы не открывать рандомные рекомендации.
    search_query_primary = "Mobile Legends: Bang Bang"
    search_query_fallback = "Mobile Legends"

    if not _type_search_query(driver, input_el, search_query_primary):
        agent_log(
            "H_mlbb",
            "device_farm_helpers:install_mlbb",
            "Failed to type primary search query, trying fallback",
            {"query": search_query_primary},
        )
        if not _type_search_query(driver, input_el, search_query_fallback):
            agent_log(
                "H_mlbb",
                "device_farm_helpers:install_mlbb",
                "Failed to type any search query",
                {"primary": search_query_primary, "fallback": search_query_fallback},
            )
            return False
        return False
    time.sleep(1.2)
    try:
        driver.press_keycode(66)  # ENTER
    except Exception:
        pass
    time.sleep(4.0)

    # Результат поиска: выбираем именно игру (первый в списке по Y), не рекламу
    agent_log(
        "H_mlbb",
        "device_farm_helpers:play_store",
        "Looking for MLBB in search results",
        {},
    )
    try:
        els = driver.find_elements(
            AppiumBy.ANDROID_UIAUTOMATOR,
            'new UiSelector().textContains("Mobile Legends")',
        )
        candidates = []
        for el in els:
            if not el.is_displayed():
                continue
            try:
                y = el.location.get("y", 99999)
                full_text = getattr(el, "text", "") or ""
                text = full_text[:80]
                # Отбрасываем любой результат, где нет "Mobile Legends: Bang Bang",
                # чтобы не открыть рандомную игру на главном экране.
                if "Mobile Legends: Bang Bang" not in full_text:
                    continue
                candidates.append((y, el, text))
            except Exception:
                continue
        # Сначала "Mobile Legends: Bang Bang", затем по минимальному Y (первый в списке)
        candidates.sort(key=lambda t: (0 if "Bang Bang" in (t[2] or "") else 1, t[0]))
        if candidates:
            _, best, _ = candidates[0]
            best.click()
            agent_log(
                "H_mlbb",
                "device_farm_helpers:install_mlbb",
                "Tapped MLBB in search results",
                {"total_candidates": len(candidates)},
            )
            time.sleep(5.0)
            return True
    except Exception as e:
        agent_log("H_mlbb", "device_farm_helpers:install_mlbb", "Tap MLBB result failed", {"error": str(e)})
    try:
        els = driver.find_elements(
            AppiumBy.ANDROID_UIAUTOMATOR,
            'new UiSelector().descriptionContains("Mobile Legends")',
        )
        candidates = [(el.location.get("y", 99999), el) for el in els if el.is_displayed()]
        candidates.sort(key=lambda t: t[0])
        if candidates:
            candidates[0][1].click()
            agent_log("H_mlbb", "device_farm_helpers:install_mlbb", "Tapped MLBB by description", {})
            time.sleep(5.0)
            return True
    except Exception:
        pass
    agent_log("H_mlbb", "device_farm_helpers:install_mlbb", "MLBB search result not found", {})
    return False


def _install_mlbb_via_play_store(driver: webdriver.Remote, package: str) -> bool:
    """Open Play Store on MLBB page and tap Install (or Open if already installed)."""
    agent_log("H_mlbb", "device_farm_helpers:install_mlbb", "Opening Play Store for MLBB", {"package": package})
    if not _open_play_store_mlbb_page(driver, package):
        return False

    # Install / Open button: EN and RU (Play Store)
    locators = [
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Install")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Установить")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Install now")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Open")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Открыть")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().descriptionContains("Install")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().descriptionContains("Установить")'),
    ]
    agent_log("H_mlbb", "device_farm_helpers:install_mlbb", "Looking for Install/Open button", {})
    for by, value in locators:
        try:
            el = WebDriverWait(driver, 15.0).until(EC.element_to_be_clickable((by, value)))
            if el and el.is_displayed():
                el.click()
                agent_log("H_mlbb", "device_farm_helpers:install_mlbb", "Tapped Install/Open in Play Store", {})
                break
        except TimeoutException:
            continue
        except Exception as e:
            agent_log("H_mlbb", "device_farm_helpers:install_mlbb", "Tap Install failed", {"error": str(e)})
            continue
    else:
        agent_log("H_mlbb", "device_farm_helpers:install_mlbb", "No Install/Open button found", {})

    agent_log("H_mlbb", "device_farm_helpers:install_mlbb", "Waiting for MLBB install to complete", {})
    deadline = time.time() + MLBB_PLAY_INSTALL_WAIT
    while time.time() < deadline:
        time.sleep(10.0)
        if _is_mlbb_installed(driver, package):
            agent_log("H_mlbb", "device_farm_helpers:install_mlbb", "MLBB installed from Play Store", {})
            # Prefer tapping Open in Play Store (если мы всё ещё там)
            try:
                for by, value in [
                    (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Open")'),
                    (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Открыть")'),
                ]:
                    try:
                        el = driver.find_element(by, value)
                        if el and el.is_displayed():
                            el.click()
                            time.sleep(5.0)
                            break
                    except Exception:
                        continue
            except Exception:
                pass
            return True
        # Dismiss Play Store to home so next activate_app is clean
        try:
            driver.press_keycode(AndroidKey.HOME)
        except Exception:
            pass
    agent_log("H_mlbb", "device_farm_helpers:install_mlbb", "Play Store install timeout", {})
    return False


def install_mlbb(driver: webdriver.Remote, apk_path: Optional[str] = None) -> bool:
    """
    Install MLBB on the device.
    - If APP_PATH (or apk_path) is set and file exists: install from APK.
    - Else if app already installed: return True.
    - Else: install from Google Play Store (open market://details?id=com.mobile.legends, tap Install).
    """
    load_dotenv(Path(__file__).parent / ".env")
    path = apk_path or os.getenv("APP_PATH", "").strip()
    mlbb_package = os.getenv("MLBB_PACKAGE_NAME", "com.mobile.legends")
    agent_log("H_mlbb", "device_farm_helpers:install_mlbb", "Installing MLBB", {"apk_path": path or None})

    if path and Path(path).exists():
        # Ставим APK напрямую через adb, чтобы не упираться в androidInstallTimeout Appium.
        udid = (os.getenv("SELECTEL_DEVICE_UDID") or "").strip()
        if not udid:
            agent_log(
                "H_mlbb",
                "device_farm_helpers:install_mlbb",
                "Cannot install APK via adb – SELECTEL_DEVICE_UDID is empty",
                {},
            )
            return False
        if not _ensure_adb_connected(udid):
            agent_log(
                "H_mlbb",
                "device_farm_helpers:install_mlbb",
                "Cannot install APK via adb – device not connected",
                {"udid": udid, "status": _get_adb_device_status(udid) or "unknown"},
            )
            return False
        try:
            cmd = [
                "adb",
                "-s",
                udid,
                "install",
                "-g",
                path,
            ]
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=600,  # до 10 минут на установку большого APK по удалённому ADB
            )
            agent_log(
                "H_mlbb",
                "device_farm_helpers:install_mlbb",
                "adb install finished",
                {
                    "udid": udid,
                    "returncode": result.returncode,
                    "stdout": (result.stdout or "")[:200],
                    "stderr": (result.stderr or "")[:200],
                },
            )
            if result.returncode != 0:
                return False
            # Дадим системе время зарегистрировать пакет
            time.sleep(5.0)
            return True
        except Exception as e:
            agent_log(
                "H_mlbb",
                "device_farm_helpers:install_mlbb",
                "adb install failed",
                {"error": str(e)[:200]},
            )
            return False

    if _is_mlbb_installed(driver, mlbb_package):
        agent_log("H_mlbb", "device_farm_helpers:install_mlbb", "App already installed", {})
        return True

    return _install_mlbb_via_play_store(driver, mlbb_package)


def launch_mlbb(driver: webdriver.Remote) -> bool:
    """Launch MLBB game."""
    mlbb_package = os.getenv("MLBB_PACKAGE_NAME", "com.mobile.legends")
    agent_log("H_mlbb", "device_farm_helpers:launch_mlbb", "Launching MLBB", {"package": mlbb_package})
    try:
        driver.activate_app(mlbb_package)
        time.sleep(MLBB_WAIT_LAUNCH)
        return True
    except Exception as e:
        agent_log("H_mlbb", "device_farm_helpers:launch_mlbb", "Failed to launch", {"error": str(e)})
        return False


def _find_clickable(driver: webdriver.Remote, by: str, value: str, timeout: float = 10.0):
    try:
        wait = WebDriverWait(driver, timeout)
        el = wait.until(EC.element_to_be_clickable((by, value)))
        return el
    except TimeoutException:
        return None


def login_mlbb_with_google(driver: webdriver.Remote) -> bool:
    """
    Login to MLBB using the Google account already on the device.
    Tries common UI: "Google", "Sign in with Google", "Play Games", then system account picker.
    """
    agent_log("H_mlbb", "device_farm_helpers:login_mlbb_with_google", "Logging into MLBB", {})
    wait = WebDriverWait(driver, MLBB_WAIT_LOGIN_BUTTON)

    # 1) Экран "Сменить аккаунт" в MLBB: выбираем "Аккаунт Google"
    try:
        change_account = _find_clickable(
            driver,
            AppiumBy.ANDROID_UIAUTOMATOR,
            'new UiSelector().textContains("Сменить аккаунт")',
            timeout=5.0,
        )
        if change_account:
            change_account.click()
            time.sleep(1.5)
    except Exception:
        pass

    try:
        google_account_btn = _find_clickable(
            driver,
            AppiumBy.ANDROID_UIAUTOMATOR,
            'new UiSelector().textContains("Аккаунт Google")',
            timeout=5.0,
        )
        if google_account_btn:
            google_account_btn.click()
            agent_log(
                "H_mlbb",
                "device_farm_helpers:login_mlbb_with_google",
                "Clicked 'Аккаунт Google' button",
                {},
            )
            time.sleep(4.0)
    except Exception:
        pass

    # 2) Если предыдущий шаг не сработал, ищем любую кнопку "Google"/"Sign in with Google"
    selectors = [
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Аккаунт Google")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Google")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Sign in with Google")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().descriptionContains("Google")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Play Games")'),
        (AppiumBy.XPATH, "//*[contains(@text,'Google') or contains(@content-desc,'Google')]"),
    ]

    clicked_google = False
    for by, value in selectors:
        try:
            el = wait.until(EC.element_to_be_clickable((by, value)))
            if el and el.is_displayed():
                el.click()
                clicked_google = True
                agent_log(
                    "H_mlbb",
                    "device_farm_helpers:login_mlbb_with_google",
                    "Clicked Google button",
                    {"by": str(by), "value": value[:80]},
                )
                time.sleep(5.0)  # Account picker or consent
                break
        except TimeoutException:
            continue
        except Exception as e:
            agent_log(
                "H_mlbb",
                "device_farm_helpers:login_mlbb_with_google",
                "Click failed",
                {"error": str(e)[:120]},
            )
            continue

    if not clicked_google:
        agent_log(
            "H_mlbb",
            "device_farm_helpers:login_mlbb_with_google",
            "No Google button found",
            {},
        )
        return False

    # 3) Системный выбор аккаунта Google ("Выберите аккаунт ...")
    time.sleep(3.0)
    try:
        first_account = _find_clickable(
            driver,
            AppiumBy.ANDROID_UIAUTOMATOR,
            'new UiSelector().className("android.widget.LinearLayout").clickable(true).instance(1)',
            timeout=8.0,
        )
        if first_account:
            first_account.click()
            agent_log(
                "H_mlbb",
                "device_farm_helpers:login_mlbb_with_google",
                "Clicked first Google account in picker",
                {},
            )
            time.sleep(3.0)
    except Exception:
        pass

    # 4) Экран согласия: "Принять и дать доступ" (RU) / "Allow" (EN)
    consent_selectors = [
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Принять и дать доступ")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Разрешить")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Allow")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Продолжить")'),
        (AppiumBy.XPATH, "//*[@text='Принять и дать доступ']"),
        (AppiumBy.XPATH, "//*[contains(@text,'Принять') and contains(@text,'доступ')]"),
        (AppiumBy.XPATH, "//*[@text='Allow']"),
    ]
    try:
        consent_btn = None
        for by, value in consent_selectors:
            consent_btn = _find_clickable(driver, by, value, timeout=5.0)
            if consent_btn:
                break
        if consent_btn:
            consent_btn.click()
            agent_log(
                "H_mlbb",
                "device_farm_helpers:login_mlbb_with_google",
                "Clicked consent button",
                {},
            )
            time.sleep(4.0)
    except Exception:
        pass

    agent_log("H_mlbb", "device_farm_helpers:login_mlbb_with_google", "Login flow completed", {})
    return True
