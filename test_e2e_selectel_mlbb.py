"""
E2E test: Play Store -> Google sign-in -> Install MLBB -> Launch -> Login in game.
Только путь через Play Маркет: вход в аккаунт там, установка игры, вход в MLBB.
"""
from typing import Dict

import pytest

from bs_helpers import (
    enter_backup_code,
    enter_google_login,
    enter_google_password,
    finalize_google_auth,
    press_home,
    wait_for_backup_field,
    wait_for_password_field,
)
from device_farm_helpers import (
    DeviceFarmSessionManager,
    add_google_account_via_play_store,
    install_mlbb,
    launch_mlbb,
    login_mlbb_with_google,
    mark_stage,
)


@pytest.mark.e2e
def test_e2e_google_then_mlbb(
    device_manager: DeviceFarmSessionManager,
    credentials: Dict[str, str],
):
    """
    Полный сценарий на устройстве Selectel:
    1. Play Маркет -> войти в Google (логин/пароль/резервный код)
    2. Установить MLBB из Play Маркета (или пропустить, если уже установлен)
    3. Запустить MLBB
    4. Войти в игру через Google
    """
    driver = device_manager.ensure_driver()

    # --- Вход в Google через Play Маркет ---
    press_home(driver)
    mark_stage("E2E", "google-play", "Opening Play Store for Google sign-in", {}, driver=driver)
    google_screen = add_google_account_via_play_store(driver)
    assert google_screen, "Failed to open Google sign-in from Play Store"
    mark_stage("E2E", "google-add-account", "Google sign-in screen opened", {}, driver=driver)

    if credentials["email"]:
        assert enter_google_login(driver, credentials["email"]), "Failed to enter Google login"
    if credentials["password"]:
        assert wait_for_password_field(driver), "Password field did not appear"
        assert enter_google_password(driver, credentials["password"]), "Failed to enter password"
    if credentials["backup_code"]:
        assert wait_for_backup_field(driver), "Backup code field did not appear"
        assert enter_backup_code(driver, credentials["backup_code"]), "Failed to enter backup code"

    assert finalize_google_auth(driver), "Failed to finalize Google auth"
    mark_stage("E2E", "google-done", "Google auth completed", {}, driver=driver)

    # --- MLBB: install (if APK) or assume installed ---
    mark_stage("E2E", "mlbb-install-start", "Starting MLBB install from Play Store", {}, driver=driver)
    assert install_mlbb(driver), "MLBB install or check failed"
    mark_stage("E2E", "mlbb-installed", "MLBB ready", {}, driver=driver)

    # --- Launch and login in game ---
    assert launch_mlbb(driver), "Failed to launch MLBB"
    mark_stage("E2E", "mlbb-launched", "MLBB launched", {}, driver=driver)

    login_ok = login_mlbb_with_google(driver)
    mark_stage("E2E", "mlbb-login", "MLBB login attempted", {"success": login_ok}, driver=driver)
    # Do not hard-fail if in-game login UI differs; step is best-effort
    assert login_ok, "MLBB Google login step failed (check UI selectors or run manually)"
