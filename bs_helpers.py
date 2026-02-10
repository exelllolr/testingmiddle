"""
Shared utilities for BrowserStack App Automate staged tests.

Includes:
- capability loading from browserstack.yml + .env
- NDJSON agent logging for local debugging
- driver/session lifecycle helpers
- log collection and marker-based validation
- UI helpers for the Google account onboarding flow
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, MutableMapping, Optional, Sequence, Tuple

import requests
import yaml
from appium import webdriver
from appium.options.android import UiAutomator2Options
from appium.webdriver.common.appiumby import AppiumBy
from appium.webdriver.extensions.android.nativekey import AndroidKey
from dotenv import load_dotenv
from selenium.common.exceptions import NoSuchElementException
from selenium.webdriver.common.by import By

# Map local filenames to keys returned by BrowserStack session details.
LOG_KEYS: Dict[str, str] = {
    "appium.log": "appiumLogsUrl",
    "device.log": "deviceLogsUrl",
    "network.log": "networkLogsUrl",
    "video.mp4": "videoUrl",
}
REQUIRED_LOGS = {"appium.log", "device.log", "video.mp4"}
AGENT_LOG_PATH = Path(__file__).parent / "logs" / "agent_debug.log"
API_KEY_MAP = {
    "appium_log_url": "appiumLogsUrl",
    "appium_logs_url": "appiumLogsUrl",
    "device_log_url": "deviceLogsUrl",
    "device_logs_url": "deviceLogsUrl",
    "network_log_url": "networkLogsUrl",
    "network_logs_url": "networkLogsUrl",
    "video_url": "videoUrl",
}

MAX_WAIT_SHORT = 8.0
MAX_WAIT_LONG = 15.0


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


def _download_asset(url: str, destination: Path, auth, retries: int = 12, delay: float = 10.0) -> None:
    last_exc = None
    for attempt in range(1, retries + 1):
        try:
            response = requests.get(url, auth=auth, timeout=120)
            response.raise_for_status()
            destination.write_bytes(response.content)
            return
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if attempt < retries:
                time.sleep(delay)
            else:
                raise last_exc


def _fetch_session_details_via_api(session_id: str, auth, retries: int = 6, delay: float = 5.0) -> dict:
    if not auth or not all(auth):
        return {}
    url = f"https://api-cloud.browserstack.com/app-automate/sessions/{session_id}.json"
    for attempt in range(1, retries + 1):
        resp = requests.get(url, auth=auth, timeout=30)
        if resp.status_code == 200:
            data = (resp.json() or {}).get("automation_session") or {}
            normalized = dict(data)
            for api_key, internal_key in API_KEY_MAP.items():
                if api_key in data:
                    normalized[internal_key] = data[api_key]
            if any(normalized.get(v) for v in API_KEY_MAP.values()):
                return normalized
        if attempt < retries:
            time.sleep(delay)
    return {}


def load_bs_options(config_path: Path) -> Tuple[UiAutomator2Options, str, dict]:
    """Load BrowserStack capabilities from yaml + .env (same directory)."""
    load_dotenv(config_path.with_name(".env"))
    cfg = {}
    if config_path.exists():
        with open(config_path, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}

    username = os.getenv("BROWSERSTACK_USERNAME")
    access_key = os.getenv("BROWSERSTACK_ACCESS_KEY")
    if not username or not access_key:
        raise RuntimeError("Set BROWSERSTACK_USERNAME and BROWSERSTACK_ACCESS_KEY")

    options = UiAutomator2Options()
    platform = (cfg.get("platforms") or [{}])[0]

    options.set_capability("app", cfg.get("app"))
    for key, val in platform.items():
        options.set_capability(key, val)
    for key, val in (cfg.get("capabilities") or {}).items():
        options.set_capability(key, val)

    bstack_options = {
        "projectName": cfg.get("projectName"),
        "buildName": cfg.get("buildName"),
        "sessionName": cfg.get("sessionName"),
        "debug": cfg.get("debug"),
        "networkLogs": cfg.get("networkLogs"),
        "appiumLogs": cfg.get("appiumLogs"),
        "deviceLogs": cfg.get("deviceLogs"),
        "video": cfg.get("video"),
    }
    options.set_capability(
        "bstack:options", {k: v for k, v in bstack_options.items() if v is not None}
    )

    remote_url = f"https://{username}:{access_key}@hub.browserstack.com/wd/hub"

    agent_log(
        "H_load",
        "bs_helpers:load_bs_options",
        "Built capabilities",
        {
            "app": cfg.get("app"),
            "platformName": platform.get("platformName"),
            "deviceName": platform.get("deviceName"),
            "platformVersion": platform.get("platformVersion"),
        },
    )
    return options, remote_url, cfg


@dataclass
class SessionArtifacts:
    session_id: str
    session_details: dict
    logs_dir: Path
    downloaded: set[str]


@dataclass
class StageTracker:
    completed: set[str] = field(default_factory=set)

    def require(self, prereq: Sequence[str]) -> None:
        missing = [p for p in prereq if p not in self.completed]
        if missing:
            raise RuntimeError(f"Prerequisite stages not completed: {', '.join(missing)}")

    def mark_done(self, stage: str) -> None:
        self.completed.add(stage)


class BrowserStackSessionManager:
    """Manage driver lifecycle, logging and log collection."""

    def __init__(self, config_path: Path, logs_root: Optional[Path] = None):
        self.config_path = config_path
        self.logs_root = logs_root or (Path(__file__).parent / "logs")
        self.driver: Optional[webdriver.Remote] = None
        self.session_details: dict = {}
        self.session_id: Optional[str] = None
        self._options = None
        self._remote_url = None

    def ensure_driver(self, monkeypatch=None) -> webdriver.Remote:
        if self.driver:
            return self.driver
        options, remote_url, _ = load_bs_options(self.config_path)
        if monkeypatch:
            monkeypatch.setenv("BROWSERSTACK_CONFIG_FILE", str(self.config_path))
        agent_log(
            "H_driver",
            "bs_helpers:ensure_driver",
            "Creating Remote driver",
            {"remote_url_masked": "https://<user>:<key>@hub.browserstack.com/wd/hub"},
        )
        self.driver = webdriver.Remote(command_executor=remote_url, options=options)
        self.session_details = {"sessionId": self.driver.session_id}
        self.session_id = self.driver.session_id
        agent_log(
            "H_driver",
            "bs_helpers:ensure_driver",
            "Driver created",
            {"session_id": self.session_id},
        )
        self._options = options
        self._remote_url = remote_url
        return self.driver

    def collect_logs(self) -> SessionArtifacts:
        """Fetch session details and download logs to logs/<session_id>."""
        session_details = dict(self.session_details)
        if self.driver:
            session_id = self.driver.session_id
            try:
                session_details = self.driver.execute_script(
                    'browserstack_executor: {"action": "getSessionDetails"}'
                )
                if not isinstance(session_details, dict):
                    session_details = {}
                agent_log(
                    "H_logs",
                    "bs_helpers:collect_logs",
                    "Session details fetched",
                    {
                        "has_hashed_id": bool(session_details.get("hashed_id")),
                        "has_sessionId": bool(session_details.get("sessionId")),
                        "keys": sorted(session_details.keys()),
                    },
                )
            except Exception as exc:  # noqa: BLE001
                agent_log(
                    "H_logs",
                    "bs_helpers:collect_logs",
                    "Failed to fetch session details",
                    {"error": str(exc)},
                )
                session_details.setdefault("sessionId", session_id)
            try:
                self.driver.quit()
            finally:
                self.driver = None
        session_id = (
            session_details.get("hashed_id")
            or session_details.get("sessionId")
            or self.session_id
        )
        if not session_id:
            raise RuntimeError("BrowserStack session id is missing; cannot collect logs.")

        logs_dir = self.logs_root / str(session_id)
        logs_dir.mkdir(parents=True, exist_ok=True)

        username = os.getenv("BROWSERSTACK_USERNAME")
        access_key = os.getenv("BROWSERSTACK_ACCESS_KEY")
        auth = (username, access_key) if username and access_key else None

        # If executor did not return URLs, try REST fallback (with retries).
        if not any(session_details.get(key) for key in LOG_KEYS.values()):
            api_details = _fetch_session_details_via_api(session_id, auth)
            if api_details:
                session_details.update(api_details)

        downloaded: set[str] = set()
        for filename, key in LOG_KEYS.items():
            url = session_details.get(key)
            if not url:
                continue

            destination = logs_dir / filename
            try:
                _download_asset(url, destination, auth=auth)
                downloaded.add(filename)
            except Exception as exc:  # noqa: BLE001
                agent_log(
                    "H_logs",
                    "bs_helpers:collect_logs",
                    f"Failed to download {filename}",
                    {"url": url, "error": str(exc)},
                )

        missing = REQUIRED_LOGS - downloaded
        if missing:
            raise RuntimeError(f"Missing mandatory logs: {', '.join(sorted(missing))}")

        agent_log(
            "H_logs",
            "bs_helpers:collect_logs",
            "Finished log collection",
            {"session_id": session_id, "logs_dir": str(logs_dir)},
        )
        return SessionArtifacts(
            session_id=session_id,
            session_details=session_details,
            logs_dir=logs_dir,
            downloaded=downloaded,
        )


def search_markers_in_logs(
    logs_dir: Path,
    markers: Iterable[str],
    files: Sequence[str] = ("appium.log", "device.log", "agent_debug.log"),
) -> Dict[str, bool]:
    """Search for markers in collected log files (substring search)."""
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
    """Send BrowserStack annotation so it appears in remote logs."""
    if not driver:
        return
    try:
        safe_marker = json.dumps({"data": marker})
        driver.execute_script(f'browserstack_executor: {{"action": "annotate", "arguments": {safe_marker}}}')
    except Exception:
        # Best effort: do not fail test on annotation error.
        pass


def mark_stage(
    agent_id: str,
    stage: str,
    message: str,
    data: Mapping | None = None,
    driver: Optional[webdriver.Remote] = None,
) -> str:
    """Log a stage marker, annotate BrowserStack logs, and return marker text."""
    marker = f"[{agent_id}:{stage}] {message}"
    agent_log(agent_id, f"stage:{stage}", marker, data or {})
    annotate_session(driver, marker)
    return marker


# --- UI helpers for Google account flow ---


def press_home(driver: webdriver.Remote) -> None:
    driver.press_keycode(AndroidKey.HOME)


def activate_settings(driver: webdriver.Remote) -> None:
    driver.activate_app("com.android.settings")


def _tap_first(driver: webdriver.Remote, locators: Sequence[Tuple[str, str]]) -> bool:
    for by, value in locators:
        try:
            el = driver.find_element(by, value)
            if el and el.is_displayed():
                el.click()
                return True
        except Exception:
            continue
    return False


def _scroll_and_tap_text(driver: webdriver.Remote, texts: Sequence[str]) -> bool:
    """Use UiScrollable to bring an item into view and tap it."""
    for text in texts:
        try:
            el = driver.find_element(
                AppiumBy.ANDROID_UIAUTOMATOR,
                (
                    'new UiScrollable(new UiSelector().scrollable(true)).'
                    f'scrollIntoView(new UiSelector().textContains("{text}"))'
                ),
            )
            if el and el.is_displayed():
                el.click()
                return True
        except Exception:
            continue
    return False


def _tap_texts(driver: webdriver.Remote, texts: Sequence[str]) -> bool:
    """Tap first visible text match; falls back to scroll."""
    locators = [
        (AppiumBy.ANDROID_UIAUTOMATOR, f'new UiSelector().textContains("{txt}")')
        for txt in texts
    ]
    if _tap_first(driver, locators):
        return True
    return _scroll_and_tap_text(driver, texts)


def _send_keys_first(driver: webdriver.Remote, text: str, locators: Sequence[Tuple[str, str]]) -> bool:
    for by, value in locators:
        try:
            el = driver.find_element(by, value)
            if el and el.is_displayed():
                el.clear()
                el.send_keys(text)
                return True
        except Exception:
            continue
    return False


def _send_keys(element: webdriver.WebElement, text: str) -> None:
    """Send keys to the element."""
    element.clear()
    element.send_keys(text)

def _wait_for_any(
    driver: webdriver.Remote, locators: Sequence[Tuple[str, str]], timeout: float = MAX_WAIT_LONG
):
    """Wait until any locator is displayed; return element or None."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        for by, value in locators:
            try:
                el = driver.find_element(by, value)
                if el and el.is_displayed():
                    return el
            except Exception:
                continue
        time.sleep(0.5)
    return None

def navigate_to_accounts(driver: webdriver.Remote) -> bool:
    """Navigate Settings -> Accounts / Passwords & accounts. Supports EN and RU (Samsung One UI)."""
    # English + Russian + Samsung "Учетные записи и архивация"
    locators = [
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Accounts and backup")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Accounts & backup")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Accounts")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Passwords & accounts")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Users & accounts")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Аккаунты и резервное копирование")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Учетные записи и резервное копирование")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Учетные записи и архивация")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Аккаунты")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Учетные записи")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Пароли и аккаунты")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Пользователи и аккаунты")'),
    ]
    texts = [
        "Accounts and backup", "Accounts & backup", "Accounts",
        "Passwords & accounts", "Users & accounts",
        "Аккаунты и резервное копирование", "Учетные записи и резервное копирование",
        "Учетные записи и архивация", "Аккаунты", "Учетные записи",
        "Пароли и аккаунты", "Пользователи и аккаунты",
    ]
    if _tap_first(driver, locators):
        return True
    return _scroll_and_tap_text(driver, texts)


def open_manage_accounts(driver: webdriver.Remote) -> bool:
    """Tap Manage accounts / Accounts section if present. Supports EN and RU (Samsung One UI)."""
    locators = [
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Manage accounts")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Manage Accounts")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Accounts")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Управление аккаунтами")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Управление учетными записями")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Аккаунты")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Учетные записи")'),
    ]
    texts = [
        "Manage accounts", "Manage Accounts", "Accounts",
        "Управление аккаунтами", "Управление учетными записями", "Аккаунты", "Учетные записи",
    ]
    if _tap_first(driver, locators):
        return True
    return _scroll_and_tap_text(driver, texts)


def tap_add_account_google(driver: webdriver.Remote) -> bool:
    """Open Google sign-in: try Android intent first (works on Samsung A15/One UI), then UI taps."""
    # 1) Intent: open "Add Google account" directly (works when Settings UI differs)
    try:
        driver.execute_script(
            "mobile: shell",
            {
                "command": "am",
                "args": [
                    "start",
                    "-a", "android.settings.ADD_ACCOUNT_SETTINGS",
                    "--esa", "account_types", "com.google",
                ],
            },
        )
        time.sleep(3.0)
        # If we get here, intent was sent; next step (enter_google_login) will handle the form
        return True
    except Exception:
        pass

    # 2) UI path: tap Add account then Google (Samsung / stock Android)
    locators_add = [
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Add account")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Add Account")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Add an account")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Добавить аккаунт")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Добавить учетную запись")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().descriptionContains("Add account")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().descriptionContains("Добавить")'),
        (AppiumBy.ID, "com.android.settings:id/add_account"),
        (AppiumBy.ID, "com.android.settings:id/add_an_account"),
        (AppiumBy.ID, "com.samsung.android.settings.accounts:id/add_account"),
        (AppiumBy.ACCESSIBILITY_ID, "Add account"),
    ]
    locators_google = [
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Google")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().descriptionContains("Google")'),
        (AppiumBy.ID, "com.android.settings:id/title"),
        (AppiumBy.ID, "android:id/title"),
    ]
    add_account_texts = [
        "Add account", "Add Account", "Add an account",
        "Добавить аккаунт", "Добавить учетную запись",
    ]
    if not _tap_first(driver, locators_add):
        if not _scroll_and_tap_text(driver, add_account_texts):
            try:
                driver.execute_script(
                    "mobile: shell",
                    {"command": "am", "args": ["start", "-a", "android.settings.ADD_ACCOUNT_SETTINGS"]},
                )
                time.sleep(2.0)
            except Exception:
                try:
                    driver.execute_script(
                        "mobile: shell",
                        {
                            "command": "am",
                            "args": ["start", "-a", "android.settings.ADD_ACCOUNT", "-e", "accountType", "com.google"],
                        },
                    )
                    time.sleep(2.0)
                except Exception:
                    return False
    time.sleep(2.0)
    if _tap_first(driver, locators_google):
        return True
    return _scroll_and_tap_text(driver, ["Google"])


def _switch_to_webview(driver: webdriver.Remote, timeout: float = 10.0) -> bool:
    """Switch to first WEBVIEW/CHROMIUM context, polling until timeout."""
    deadline = time.time() + min(timeout, MAX_WAIT_LONG)
    while time.time() < deadline:
        try:
            for ctx in driver.contexts or []:
                if "WEBVIEW" in ctx.upper() or "CHROMIUM" in ctx.upper():
                    driver.switch_to.context(ctx)
                    time.sleep(0.5)
                    return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def _find_send_keys_web(driver: webdriver.Remote, text: str, locators: Sequence[Tuple[str, str]]) -> bool:
    """In current web context, send keys to first matching element."""
    for by, value in locators:
        try:
            el = driver.find_element(by, value)
            if el and el.is_displayed():
                el.clear()
                el.send_keys(text)
                return True
        except Exception:
            continue
    return False


def _find_web_any(driver: webdriver.Remote, locators: Sequence[Tuple[str, str]]):
    for by, value in locators:
        try:
            el = driver.find_element(by, value)
            if el and el.is_displayed():
                return el
        except Exception:
            continue
    return None


def _find_tap_web(driver: webdriver.Remote, locators: Sequence[Tuple[str, str]]) -> bool:
    """In current web context, tap first matching element."""
    for by, value in locators:
        try:
            el = driver.find_element(by, value)
            if el and el.is_displayed():
                el.click()
                return True
        except Exception:
            continue
    return False


def _tap_web_text(driver: webdriver.Remote, texts: Sequence[str]) -> bool:
    locators = []
    for txt in texts:
        locators.extend(
            [
                (By.XPATH, f"//*[contains(normalize-space(), '{txt}')]"),
                (By.XPATH, f"//button[contains(., '{txt}')]"),
                (By.XPATH, f"//span[contains(., '{txt}')]"),
            ]
        )
    return _find_tap_web(driver, locators)


def enter_google_login(driver: webdriver.Remote, email: str) -> bool:
    # Give Google sign-in page time to load (intent/Play Store often opens WebView)
    time.sleep(5.0)
    native_locators = [
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().className("android.widget.EditText")'),
        (AppiumBy.ACCESSIBILITY_ID, "Email or phone"),
        (AppiumBy.ACCESSIBILITY_ID, "IdentifierId"),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().resourceIdMatches(".*identifier.*")'),
        (AppiumBy.XPATH, "//android.widget.EditText"),
    ]
    locators_next = [
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Next")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Далее")'),
        (AppiumBy.ACCESSIBILITY_ID, "Next"),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().resourceIdMatches(".*identifierNext.*")'),
    ]
    target = _wait_for_any(driver, native_locators, timeout=20.0)
    if target:
        _send_keys(target, email)
        return _tap_first(driver, locators_next)
    # WebView fallback (Google sign-in is often inside Chrome/WebView on Android 14)
    if _switch_to_webview(driver, timeout=15.0):
        web_email_locators = [
            (By.ID, "identifierId"),
            (By.CSS_SELECTOR, "input[type='email']"),
            (By.CSS_SELECTOR, "input[name='identifier']"),
            (By.XPATH, "//input[@type='email']"),
            (By.XPATH, "//input[@id='identifierId']"),
        ]
        if _find_send_keys_web(driver, email, web_email_locators):
            web_next = [
                (By.XPATH, "//span[text()='Next']/ancestor::button"),
                (By.XPATH, "//span[text()='Далее']/ancestor::button"),
                (By.CSS_SELECTOR, "button[type='button'][jsname][aria-label*='Next']"),
                (By.CSS_SELECTOR, "div[role='button']#identifierNext"),
                (By.ID, "identifierNext"),
            ]
            if _find_tap_web(driver, web_next):
                return True
        try:
            driver.switch_to.context("NATIVE_APP")
        except Exception:
            pass
    return False


def enter_google_password(driver: webdriver.Remote, password: str) -> bool:
    time.sleep(3.0)
    native_locators = [
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().className("android.widget.EditText")'),
        (AppiumBy.ACCESSIBILITY_ID, "Enter your password"),
        (AppiumBy.ACCESSIBILITY_ID, "password"),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().resourceIdMatches(".*password.*")'),
        (AppiumBy.XPATH, "//android.widget.EditText"),
    ]
    locators_next = [
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Next")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Далее")'),
        (AppiumBy.ACCESSIBILITY_ID, "Next"),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().resourceIdMatches(".*passwordNext.*")'),
    ]
    target = _wait_for_any(driver, native_locators, timeout=20.0)
    if target:
        _send_keys(target, password)
        return _tap_first(driver, locators_next)
    # WebView fallback (same session as email step)
    if _switch_to_webview(driver, timeout=10.0):
        web_pass_locators = [
            (By.CSS_SELECTOR, "input[type='password']"),
            (By.CSS_SELECTOR, "input[name='password']"),
            (By.XPATH, "//input[@type='password']"),
        ]
        if _find_send_keys_web(driver, password, web_pass_locators):
            web_next = [
                (By.XPATH, "//span[text()='Next']/ancestor::button"),
                (By.XPATH, "//span[text()='Далее']/ancestor::button"),
                (By.CSS_SELECTOR, "button[type='button'][jsname][aria-label*='Next']"),
                (By.ID, "passwordNext"),
            ]
            if _find_tap_web(driver, web_next):
                return True
        try:
            driver.switch_to.context("NATIVE_APP")
        except Exception:
            pass
    return False


def enter_backup_code(driver: webdriver.Remote, backup_code: str) -> bool:
    agent_log("H_2fa", "enter_backup_code", "Starting backup code entry", {"code_len": len(backup_code)})
    # Do not tap "Try another way" here; input field is below on backup code screen.
    
    # Standard native locators for EditText
    native_locators = [
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().className("android.widget.EditText")'),
        (AppiumBy.ACCESSIBILITY_ID, "Enter code"),
        (AppiumBy.ACCESSIBILITY_ID, "backup code"),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().resourceIdMatches(".*code.*")'),
        (AppiumBy.XPATH, "//android.widget.EditText"),
    ]
    locators_next = [
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Next")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Далее")'),
        (AppiumBy.ACCESSIBILITY_ID, "Next"),
        (AppiumBy.XPATH, "//android.widget.Button[@text='Next']"),
        (AppiumBy.XPATH, "//*[@text='Далее']"),
    ]
    
    target = _wait_for_any(driver, native_locators, timeout=10.0)
    if target:
        agent_log("H_2fa", "enter_backup_code", "Found native EditText", {})
        _send_keys(target, backup_code)
        return _tap_first(driver, locators_next)
    
    # Scroll down and find the single WebView input below (input is below).
    webview_input_locators = [
        (AppiumBy.XPATH, "//android.webkit.WebView//android.view.View[@focusable='true' and @clickable='true']"),
        (AppiumBy.XPATH, "//android.webkit.WebView//android.view.View[@focusable='true'][@text='']"),
        (AppiumBy.XPATH, "//android.webkit.WebView/android.view.View/android.view.View[@text='']"),
    ]
    for scroll_attempt in range(3):
        try:
            driver.find_element(
                AppiumBy.ANDROID_UIAUTOMATOR,
                "new UiScrollable(new UiSelector().scrollable(true)).scrollForward()",
            )
            agent_log("H_2fa", "enter_backup_code", "Scrolled down for input", {"attempt": scroll_attempt + 1})
            time.sleep(1.0)
        except Exception as scroll_exc:
            agent_log(
                "H_2fa",
                "enter_backup_code",
                "Scroll forward failed",
                {"error": str(scroll_exc)[:80], "attempt": scroll_attempt + 1},
            )
        for by, value in webview_input_locators:
            try:
                el = driver.find_element(by, value)
                if el and el.is_displayed():
                    agent_log("H_2fa", "enter_backup_code", "Found WebView input after scroll", {"locator": value[:50]})
                    el.click()
                    time.sleep(0.5)
                    try:
                        el.send_keys(backup_code)
                    except Exception:
                        driver.execute_script("mobile: type", {"text": backup_code})
                    time.sleep(1.0)
                    if _tap_first(driver, locators_next):
                        agent_log("H_2fa", "enter_backup_code", "Tapped Next after typing", {})
                        return True
                    # Fallback: try explicit Next button lookup (EN + RU)
                    next_locators = [
                        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().text("Next")'),
                        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Next")'),
                        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().text("Далее")'),
                        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Далее")'),
                        (AppiumBy.XPATH, "//*[@text='Next']"),
                        (AppiumBy.XPATH, "//*[@text='Далее']"),
                        (AppiumBy.XPATH, "//android.widget.Button[@text='Next']"),
                        (AppiumBy.XPATH, "//android.widget.Button[@text='Далее']"),
                    ]
                    for by_next, value_next in next_locators:
                        try:
                            next_btn = driver.find_element(by_next, value_next)
                            if next_btn and next_btn.is_displayed():
                                try:
                                    next_btn.click()
                                except Exception:
                                    try:
                                        driver.execute_script("mobile: clickGesture", {"elementId": next_btn.id})
                                    except Exception:
                                        raise
                                agent_log(
                                    "H_2fa",
                                    "enter_backup_code",
                                    "Clicked Next button directly",
                                    {"locator": value_next},
                                )
                                return True
                        except Exception as next_exc:
                            agent_log(
                                "H_2fa",
                                "enter_backup_code",
                                "Next button click failed",
                                {"error": str(next_exc)[:80], "locator": value_next},
                            )
                    return False
            except Exception:
                continue

    # Fallback to webview context switch if available
    if _switch_to_webview(driver, timeout=MAX_WAIT_SHORT):
        web_locators = [
            (By.CSS_SELECTOR, "input[type='tel']"),
            (By.CSS_SELECTOR, "input[name='totpPin']"),
            (By.CSS_SELECTOR, "input[type='text']"),
        ]
        if _find_send_keys_web(driver, backup_code, web_locators):
            web_next = [
                (By.XPATH, "//span[text()='Next']/ancestor::button"),
                (By.XPATH, "//span[text()='Далее']/ancestor::button"),
                (By.CSS_SELECTOR, "button[type='button'][jsname][aria-label*='Next']"),
            ]
            return _find_tap_web(driver, web_next)
    
    agent_log("H_2fa", "enter_backup_code", "Failed to find backup code input", {})
    return False


def wait_for_password_field(driver: webdriver.Remote, timeout: float = 20.0) -> bool:
    time.sleep(4)
    locators = [
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().resourceIdMatches(".*password.*")'),
        (AppiumBy.ACCESSIBILITY_ID, "Enter your password"),
        (AppiumBy.XPATH, "//android.widget.EditText"),
    ]
    if _wait_for_any(driver, locators, timeout=timeout) is not None:
        return True
    # WebView: password page may be in same context after email step
    if _switch_to_webview(driver, timeout=8.0):
        try:
            driver.find_element(By.CSS_SELECTOR, "input[type='password']")
            return True
        except Exception:
            try:
                driver.switch_to.context("NATIVE_APP")
            except Exception:
                pass
    return False


def _dump_screen_texts(driver: webdriver.Remote, limit: int = 50) -> List[str]:
    """Capture all visible texts on screen for debugging."""
    texts = []
    try:
        # Get all elements with text or content-desc
        elements = driver.find_elements(AppiumBy.XPATH, "//*[@text!='' or @content-desc!='']")
        for el in elements[:limit]:
            try:
                text = el.get_attribute("text") or el.get_attribute("content-desc")
                if text and text.strip() and text.strip() not in texts:
                    texts.append(text.strip())
            except Exception:
                pass
    except Exception:
        pass
    return texts


def wait_for_backup_field(driver: webdriver.Remote, timeout: float = 60.0) -> bool:
    # First, wait for the 2FA page to actually load (detect we're on 2FA screen)
    agent_log("H_2fa", "wait_for_backup_field", "Waiting for 2FA screen to load", {})
    time.sleep(5.0)  # Give Google time to load the 2FA page
    
    # Dump screen for debugging
    screen_texts = _dump_screen_texts(driver)
    agent_log("H_2fa", "wait_for_backup_field", "Screen texts after password", {"texts": screen_texts[:15]})
    
    # Indicators that we're on a 2FA/verification screen (EN + RU)
    twofa_indicators = [
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("2-Step Verification")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Двухэтапная аутентификация")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Verify it")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Confirm your identity")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Подтвердите свою личность")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("verification")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Verification")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("аутентификац")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("verify")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Verify")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("security")'),
        (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("Security")'),
    ]
    
    # "Another way" — to skip "verify on iPhone" and get to backup code (EN + RU)
    try_another_prompts = [
        "Другой способ",
        "Try another way",
        "try another way",
        "Use another way",
        "use another way",
        "Use another method",
        "More options",
        "I can't do this",
        "other options",
        "Other options",
    ]
    
    # Texts indicating backup code entry screen (EN + RU)
    backup_code_prompts = [
        "Резервный код",
        "Ввести резервный код",
        "Использовать резервный код",
        "Введите один из 8-значных резервных кодов",
        "Enter one of your 8-digit backup codes",
        "8-digit backup codes",
        "Backup codes",
        "backup code",
        "Use a backup code",
        "Backup code",
        "Get a verification code",
    ]
    
    # General code entry prompts
    code_prompts = [
        "Enter code",
        "Enter your code",
        "Verification code",
        "Enter the code",
        "Код",
        "Введите код",
    ]
    
    end_time = time.time() + timeout
    attempt = 0
    found_backup_option = False
    
    while time.time() < end_time:
        attempt += 1
        remaining = end_time - time.time()
        agent_log("H_2fa", "wait_for_backup_field", f"Attempt {attempt}", {"remaining_time": remaining})
        
        # Periodically dump screen to see what's available
        if attempt <= 2 or attempt % 3 == 0:
            screen_texts = _dump_screen_texts(driver, limit=50)
            agent_log("H_2fa", "wait_for_backup_field", f"Screen dump attempt {attempt}", {"texts": screen_texts[:20]})
        
        # Check if we're on a 2FA screen (e.g. "Verify on iPhone" / "Двухэтапная аутентификация")
        twofa_el = _wait_for_any(driver, twofa_indicators, timeout=2.0)
        if twofa_el:
            agent_log("H_2fa", "wait_for_backup_field", "Found 2FA indicator", {})
            # Tap "Другой способ" / "Try another way" first to get to backup code option (skip iPhone verification)
            if _tap_texts(driver, try_another_prompts):
                agent_log("H_2fa", "wait_for_backup_field", "Tapped Another way", {})
                time.sleep(3.0)
                found_backup_option = False  # allow tapping backup option next
        
        # Check if we're on the "Choose how you want to sign in" screen
        # In this case, backup codes might be in the list of options - scroll to find it
        if not found_backup_option:
            # Try to scroll to find backup codes option in the list
            for prompt in backup_code_prompts:
                try:
                    scroll_el = driver.find_element(
                        AppiumBy.ANDROID_UIAUTOMATOR,
                        f'new UiScrollable(new UiSelector().scrollable(true)).scrollIntoView('
                        f'new UiSelector().textContains("{prompt}"))'
                    )
                    if scroll_el:
                        agent_log("H_2fa", "wait_for_backup_field", f"Scrolled to '{prompt}'", {})
                        found_backup_option = True
                        scroll_el.click()
                        agent_log("H_2fa", "wait_for_backup_field", f"Clicked backup option: {prompt}", {})
                        time.sleep(4.0)
                        
                        # After clicking backup code option, immediately look for the input field
                        screen_texts = _dump_screen_texts(driver, limit=30)
                        agent_log("H_2fa", "wait_for_backup_field", "After clicking backup option", {"texts": screen_texts[:15]})
                        
                        # Dump all clickable/focusable elements for debugging
                        try:
                            focusable = driver.find_elements(AppiumBy.XPATH, "//*[@focusable='true' or @clickable='true']")
                            focusable_info = []
                            for el in focusable[:15]:
                                try:
                                    cls = el.get_attribute("class") or ""
                                    txt = el.get_attribute("text") or ""
                                    res = el.get_attribute("resource-id") or ""
                                    focusable_info.append(f"{cls}|{txt[:20]}|{res}")
                                except Exception:
                                    pass
                            agent_log("H_2fa", "wait_for_backup_field", "Focusable elements", {"elements": focusable_info})
                        except Exception as e:
                            agent_log("H_2fa", "wait_for_backup_field", "Failed to dump focusable", {"error": str(e)[:50]})
                        
                        # Check for native input field with expanded locators
                        # The WebView renders input as focusable android.view.View
                        native_locators = [
                            (AppiumBy.XPATH, "//android.widget.EditText"),
                            (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().className("android.widget.EditText")'),
                            (AppiumBy.XPATH, "//*[contains(@class, 'Edit')]"),
                            (AppiumBy.XPATH, "//*[contains(@class, 'Input')]"),
                            (AppiumBy.XPATH, "//*[@content-desc='Enter code' or @content-desc='backup code']"),
                        ]
                        input_el = _wait_for_any(driver, native_locators, timeout=3.0)
                        if input_el:
                            agent_log("H_2fa", "wait_for_backup_field", "Found native input field after clicking backup", {})
                            return True
                        
                        # The WebView input might be an android.view.View - look for it inside WebView
                        # and check if it's clickable/focusable
                        try:
                            webview_input_locators = [
                                # Find View elements inside WebView that are focusable (likely input)
                                (AppiumBy.XPATH, "//android.webkit.WebView//android.view.View[@focusable='true' and @clickable='true']"),
                                (AppiumBy.XPATH, "//android.webkit.WebView//android.view.View[@focusable='true'][@text='']"),
                                # Any View element inside WebView without text (likely input field)
                                (AppiumBy.XPATH, "//android.webkit.WebView/android.view.View/android.view.View[@text='']"),
                            ]
                            for by, value in webview_input_locators:
                                try:
                                    el = driver.find_element(by, value)
                                    if el and el.is_displayed():
                                        agent_log("H_2fa", "wait_for_backup_field", f"Found WebView input: {value[:50]}", {})
                                        return True
                                except Exception:
                                    continue
                        except Exception as e:
                            agent_log("H_2fa", "wait_for_backup_field", "WebView input search failed", {"error": str(e)[:50]})
                        
                        # Log available contexts
                        try:
                            contexts = driver.contexts or []
                            agent_log("H_2fa", "wait_for_backup_field", "Available contexts", {"contexts": list(contexts)})
                        except Exception:
                            pass
                        
                        # Try WebView - Google sign-in often uses WebView
                        if _switch_to_webview(driver, timeout=5.0):
                            agent_log("H_2fa", "wait_for_backup_field", "Switched to webview after clicking backup", {})
                            web_locators = [
                                (By.CSS_SELECTOR, "input[type='tel']"),
                                (By.CSS_SELECTOR, "input[type='text']"),
                                (By.CSS_SELECTOR, "input[name='totpPin']"),
                                (By.CSS_SELECTOR, "input[name*='code']"),
                                (By.CSS_SELECTOR, "input[name*='pin']"),
                                (By.XPATH, "//input"),
                            ]
                            if _find_web_any(driver, web_locators):
                                agent_log("H_2fa", "wait_for_backup_field", "Found webview input after clicking backup", {})
                                return True
                            # Switch back to native for retry
                            try:
                                driver.switch_to.context("NATIVE_APP")
                            except Exception:
                                pass
                        break
                except Exception:
                    continue
        
        # If we haven't found backup yet, try to find "Другой способ" / "Try another way" (scroll then tap)
        if not found_backup_option:
            for another_way_text in ("Другой способ", "Try another way", "Use another way"):
                try:
                    scroll_el = driver.find_element(
                        AppiumBy.ANDROID_UIAUTOMATOR,
                        'new UiScrollable(new UiSelector().scrollable(true)).scrollIntoView('
                        f'new UiSelector().textContains("{another_way_text}"))'
                    )
                    if scroll_el:
                        agent_log("H_2fa", "wait_for_backup_field", f"Scrolled to '{another_way_text}'", {})
                        scroll_el.click()
                        agent_log("H_2fa", "wait_for_backup_field", f"Clicked '{another_way_text}'", {})
                        time.sleep(3.0)
                        screen_texts = _dump_screen_texts(driver, limit=50)
                        agent_log("H_2fa", "wait_for_backup_field", "After Another way click", {"texts": screen_texts[:20]})
                        break
                except Exception as e:
                    agent_log("H_2fa", "wait_for_backup_field", f"No scroll to '{another_way_text}'", {"error": str(e)[:80]})
        
        # Only try tapping prompts if we haven't found backup option yet
        if not found_backup_option:
            # Try direct taps on various prompts
            if _tap_texts(driver, try_another_prompts):
                agent_log("H_2fa", "wait_for_backup_field", "Tapped 'Try another way' (direct)", {})
                time.sleep(2.0)
            
            # Also try tapping backup code prompts directly
            if _tap_texts(driver, backup_code_prompts):
                agent_log("H_2fa", "wait_for_backup_field", "Tapped backup codes option (direct)", {})
                found_backup_option = True
                time.sleep(2.0)
        
        _tap_texts(driver, code_prompts)
        
        # Look for the backup code input field
        native_locators = [
            (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().resourceIdMatches(".*code.*")'),
            (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().resourceIdMatches(".*verification.*")'),
            (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().resourceIdMatches(".*pin.*")'),
            (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().resourceIdMatches(".*totp.*")'),
            (AppiumBy.ACCESSIBILITY_ID, "Enter code"),
            (AppiumBy.ACCESSIBILITY_ID, "backup code"),
            (AppiumBy.ANDROID_UIAUTOMATOR, 'new UiSelector().textContains("8-digit backup codes")'),
            (AppiumBy.XPATH, "//android.widget.EditText"),
        ]
        el = _wait_for_any(driver, native_locators, timeout=3.0)
        if el:
            agent_log("H_2fa", "wait_for_backup_field", "Found native input field", {})
            return True
        
        # Try webview approach
        if _switch_to_webview(driver, timeout=3.0):
            agent_log("H_2fa", "wait_for_backup_field", "Switched to webview", {})
            
            # Try to navigate to backup codes in webview
            _tap_web_text(driver, try_another_prompts)
            time.sleep(1.0)
            _tap_web_text(driver, backup_code_prompts)
            time.sleep(1.0)
            _tap_web_text(driver, code_prompts)
            
            web_locators = [
                (By.CSS_SELECTOR, "input[type='tel']"),
                (By.CSS_SELECTOR, "input[name='totpPin']"),
                (By.CSS_SELECTOR, "input[type='text']"),
                (By.CSS_SELECTOR, "input[name*='code']"),
                (By.CSS_SELECTOR, "input[name*='otp']"),
                (By.CSS_SELECTOR, "input[name*='pin']"),
            ]
            if _find_web_any(driver, web_locators):
                agent_log("H_2fa", "wait_for_backup_field", "Found web input field", {})
                return True
            
            # Switch back to native for next iteration
            try:
                driver.switch_to.context("NATIVE_APP")
            except Exception:
                pass
        
        time.sleep(1.0)
    
    agent_log("H_2fa", "wait_for_backup_field", "Timed out waiting for backup field", {"attempts": attempt})
    return False


def _detect_google_postlogin_screen(driver: webdriver.Remote) -> str:
    """
    Определить, на каком пост-логин экране мы находимся.
    Возвращает: "contact_backup" | "address" | "terms" | "ok_dialog" | "done" | "unknown"
    """
    try:
        # Характерные фразы на экране (проверяем по тексту элементов)
        markers = [
            ("contact_backup", ["Резервное копирование", "Contact Backup", "контактов"]),
            ("address", ["домашний адрес", "Укажите домашний", "Home address", "Address"]),
            ("terms", ["Добро пожаловать", "Welcome", "Условия использования", "Terms of Service"]),
            ("ok_dialog", ["Ок", "OK", "Ok"]),  # диалог с одной кнопкой Ок
            ("done", ["Готово", "Done", "Готово!"]),
        ]
        for screen_id, texts in markers:
            for t in texts:
                try:
                    el = driver.find_element(
                        AppiumBy.ANDROID_UIAUTOMATOR,
                        f'new UiSelector().textContains("{t}")',
                    )
                    if el and el.is_displayed():
                        return screen_id
                except Exception:
                    continue
                try:
                    el = driver.find_element(
                        AppiumBy.ANDROID_UIAUTOMATOR,
                        f'new UiSelector().descriptionContains("{t}")',
                    )
                    if el and el.is_displayed():
                        return screen_id
                except Exception:
                    continue
    except Exception:
        pass
    return "unknown"


def _tap_accept_in_webview(driver: webdriver.Remote) -> bool:
    """In current WebView context find and click Пропустить/Skip/Не включать/Принимаю/Ок/Accept. Returns True if clicked."""
    xpaths = (
        "//*[contains(., 'Пропустить')]",
        "//button[contains(., 'Пропустить')]",
        "//*[contains(., 'Не включать')]",
        "//button[contains(., 'Не включать')]",
        "//*[contains(., 'Ок')]",
        "//button[contains(., 'Ок')]",
        "//*[contains(., 'OK')]",
        "//button[contains(., 'OK')]",
        "//*[contains(., 'Принимаю')]",
        "//button[contains(., 'Принимаю')]",
        "//*[@role='button' and contains(., 'Принимаю')]",
        "//span[text()='Принимаю']/ancestor::button",
        "//*[contains(., 'Accept')]",
        "//button[contains(., 'Accept')]",
        "//*[contains(., \"Don't enable\")]",
        "//*[contains(., 'Skip')]",
        "//*[contains(., 'Not now')]",
        "//*[contains(., 'Готово')]",
        "//button[.//span]",
    )
    for xpath in xpaths:
        try:
            el = driver.find_element(By.XPATH, xpath)
            if el and el.is_displayed():
                el.click()
                return True
        except Exception:
            continue
    return False


def _tap_finalize_button(driver: webdriver.Remote) -> bool:
    """Определить экран и нажать нужную кнопку: Пропустить, Не включать, Принимаю, Ок, Готово."""
    screen = _detect_google_postlogin_screen(driver)
    agent_log("H_finalize", "screen", "Определён экран после логина", {"screen": screen})
    # Кнопки в порядке приоритета в зависимости от экрана
    by_screen = {
        "contact_backup": ["Не включать", "Don't enable", "Пропустить", "Skip"],
        "address": ["Пропустить", "Skip", "Not now"],
        "terms": ["Принимаю", "Accept"],
        "ok_dialog": ["Ок", "OK", "Ok"],  # диалог с одной кнопкой — жмём Ок
        "done": ["Готово", "Done"],
        "unknown": ["Пропустить", "Skip", "Ок", "OK", "Не включать", "Принимаю", "Accept", "Готово", "Done"],
    }
    preferred = by_screen.get(screen, by_screen["unknown"])

    # 1) Native: сначала кнопки для текущего экрана, затем остальные
    all_buttons = [
        "Пропустить", "Skip", "Not now", "Ок", "OK", "Ok", "Не включать",
        "Принимаю", "Accept", "Готово", "Done",
    ]
    order = [t for t in preferred if t in all_buttons]
    order += [t for t in all_buttons if t not in order]
    native_selectors = []
    for t in order:
        native_selectors.append(f'new UiSelector().text("{t}").clickable(true)')
        native_selectors.append(f'new UiSelector().textContains("{t}").clickable(true)')
        native_selectors.append(f'new UiSelector().descriptionContains("{t}")')
    for sel in native_selectors:
        try:
            el = driver.find_element(AppiumBy.ANDROID_UIAUTOMATOR, sel)
            if el and el.is_displayed():
                el.click()
                return True
        except Exception:
            continue
    if _scroll_and_tap_text(driver, order + ["Готово", "Done"]):
        return True

    # 2) WebView: перебираем все WEBVIEW/CHROMIUM контексты и ждём появления кнопки
    try:
        contexts = driver.contexts or []
    except Exception:
        contexts = []
    for ctx in contexts:
        if "WEBVIEW" not in ctx.upper() and "CHROMIUM" not in ctx.upper():
            continue
        try:
            driver.switch_to.context(ctx)
            # Ждём появления кнопки (страница могла ещё грузиться)
            for _ in range(20):
                if _tap_accept_in_webview(driver):
                    try:
                        driver.switch_to.context("NATIVE_APP")
                    except Exception:
                        pass
                    return True
                time.sleep(0.5)
        except Exception:
            continue
        finally:
            try:
                driver.switch_to.context("NATIVE_APP")
            except Exception:
                pass

    # 3) Fallback: тап по координатам — сначала «Не включать» слева, затем «Принимаю» справа
    try:
        size = driver.get_window_size()
        w, h = size.get("width") or 1080, size.get("height") or 1920
        # «Не включать» — слева внизу; «Пропустить» — часто слева/центр; «Принимаю» — справа внизу
        for x_ratio, name in [(0.22, "left"), (0.85, "right")]:
            x, y = int(w * x_ratio), int(h * 0.88)
            try:
                driver.execute_script("mobile: clickGesture", {"x": x, "y": y})
            except Exception:
                try:
                    driver.execute_script("mobile: tap", {"x": x, "y": y})
                except Exception:
                    try:
                        from appium.webdriver.common.touch_action import TouchAction
                        TouchAction(driver).tap(x=x, y=y).perform()
                    except Exception:
                        continue
            time.sleep(1.5)
            return True
    except Exception:
        pass
    return False


def finalize_google_auth(driver: webdriver.Remote) -> bool:
    """Закрыть все пост-логин экраны: Принимаю, Не включать, Пропустить (адрес и т.д.), Готово."""
    time.sleep(4.0)
    tapped_any = False
    for attempt in range(12):
        if _tap_finalize_button(driver):
            tapped_any = True
            time.sleep(2.5)
            continue
        if attempt < 5:
            time.sleep(2.0)
            continue
        break
    if not tapped_any:
        try:
            for _ in range(2):
                driver.press_keycode(AndroidKey.BACK)
                time.sleep(1.0)
        except Exception:
            pass
    return True
