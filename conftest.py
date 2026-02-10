"""Shared pytest fixtures for Selectel device farm tests."""
import importlib.util
import os
import sys
from pathlib import Path
from typing import Dict

# Project root = directory containing this conftest.py
_project_root = Path(__file__).resolve().parent
if str(_project_root) not in sys.path:
    sys.path.insert(0, str(_project_root))

# Import device_farm_helpers: try normal import first, then load by path
try:
    from device_farm_helpers import DeviceFarmSessionManager
except ModuleNotFoundError:
    _helpers_path = _project_root / "device_farm_helpers.py"
    if not _helpers_path.exists():
        raise RuntimeError(
            f"Файл device_farm_helpers.py не найден в {_project_root}. "
            "Запускайте pytest из корня проекта: cd Test-Task"
        ) from None
    _spec = importlib.util.spec_from_file_location("device_farm_helpers", _helpers_path)
    _helpers = importlib.util.module_from_spec(_spec)
    sys.modules["device_farm_helpers"] = _helpers
    _spec.loader.exec_module(_helpers)
    DeviceFarmSessionManager = _helpers.DeviceFarmSessionManager

import pytest
from dotenv import load_dotenv


@pytest.fixture(scope="function")
def device_manager() -> DeviceFarmSessionManager:
    """Selectel device farm session."""
    config = Path(__file__).parent / "selectel.yml"
    manager = DeviceFarmSessionManager(config)
    manager.ensure_driver()
    yield manager
    if manager.driver:
        try:
            manager.collect_logs()
        except Exception:
            try:
                manager.driver.quit()
            except Exception:
                pass


@pytest.fixture(scope="module")
def credentials() -> Dict[str, str]:
    """Google test account from .env."""
    load_dotenv(Path(__file__).parent / ".env")
    return {
        "email": os.getenv("TEST_GOOGLE_EMAIL", ""),
        "password": os.getenv("TEST_GOOGLE_PASSWORD", ""),
        "backup_code": os.getenv("TEST_GOOGLE_BACKUP_CODE", ""),
    }
