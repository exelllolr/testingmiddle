import os
from pathlib import Path
from typing import Dict, List

import pytest
from dotenv import load_dotenv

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
    wait_for_password_field,
    wait_for_backup_field,
)
from device_farm_helpers import (
    DeviceFarmSessionManager,
    mark_stage,
    search_markers_in_logs,
)

def _assert_markers_in_logs(manager: DeviceFarmSessionManager, markers: List[str]) -> None:
    artifacts = manager.collect_logs()
    marker_results = search_markers_in_logs(artifacts.logs_dir, markers)
    missing = [m for m, found in marker_results.items() if not found]
    assert not missing, f"Missing stage markers in logs: {missing}"


def test_stage1_open_settings(device_manager: DeviceFarmSessionManager):
    markers: List[str] = []
    driver = device_manager.ensure_driver()
    artifacts = None
    try:
        press_home(driver)
        activate_settings(driver)
        assert "settings" in (driver.current_package or "").lower()
        markers.append(
            mark_stage(
                "STAGE1",
                "stage1-open-settings",
                "Opened Settings",
                {"package": driver.current_package},
                driver=driver,
            )
        )
        _assert_markers_in_logs(device_manager, markers)
    finally:
        if artifacts is None:
            try:
                device_manager.collect_logs()
            except Exception:
                pass


def test_stage2_open_accounts(device_manager: DeviceFarmSessionManager):
    markers: List[str] = []
    driver = device_manager.ensure_driver()
    artifacts = None
    try:
        press_home(driver)
        activate_settings(driver)
        markers.append(
            mark_stage(
                "STAGE2",
                "stage1-open-settings",
                "Opened Settings",
                {"package": driver.current_package},
                driver=driver,
            )
        )
        assert navigate_to_accounts(driver) or open_manage_accounts(driver), "Failed to open Accounts section"
        markers.append(
            mark_stage("STAGE2", "stage2-open-accounts", "Opened Accounts settings", {}, driver=driver)
        )
        _assert_markers_in_logs(device_manager, markers)
    finally:
        if artifacts is None:
            try:
                device_manager.collect_logs()
            except Exception:
                pass


def test_stage3_add_account_google(device_manager: DeviceFarmSessionManager):
    markers: List[str] = []
    driver = device_manager.ensure_driver()
    artifacts = None
    try:
        press_home(driver)
        activate_settings(driver)
        markers.append(
            mark_stage(
                "STAGE3",
                "stage1-open-settings",
                "Opened Settings",
                {"package": driver.current_package},
                driver=driver,
            )
        )
        assert navigate_to_accounts(driver) or open_manage_accounts(driver), "Failed to open Accounts section"
        markers.append(
            mark_stage("STAGE3", "stage2-open-accounts", "Opened Accounts settings", {}, driver=driver)
        )
        open_manage_accounts(driver)
        assert tap_add_account_google(driver), "Failed to tap Add account -> Google"
        markers.append(
            mark_stage("STAGE3", "stage3-add-account-google", "Tapped Add account Google", {}, driver=driver)
        )
        _assert_markers_in_logs(device_manager, markers)
    finally:
        if artifacts is None:
            try:
                device_manager.collect_logs()
            except Exception:
                pass


def test_stage4_enter_login(
    device_manager: DeviceFarmSessionManager, credentials: Dict[str, str]
):
    if not credentials["email"]:
        pytest.skip("TEST_GOOGLE_EMAIL is not set")
    markers: List[str] = []
    driver = device_manager.ensure_driver()
    artifacts = None
    try:
        press_home(driver)
        activate_settings(driver)
        markers.append(
            mark_stage(
                "STAGE4",
                "stage1-open-settings",
                "Opened Settings",
                {"package": driver.current_package},
                driver=driver,
            )
        )
        assert navigate_to_accounts(driver) or open_manage_accounts(driver), "Failed to open Accounts section"
        markers.append(
            mark_stage("STAGE4", "stage2-open-accounts", "Opened Accounts settings", {}, driver=driver)
        )
        open_manage_accounts(driver)
        assert tap_add_account_google(driver), "Failed to tap Add account -> Google"
        markers.append(
            mark_stage("STAGE4", "stage3-add-account-google", "Tapped Add account Google", {}, driver=driver)
        )
        assert enter_google_login(driver, credentials["email"]), "Failed to enter Google login"
        assert wait_for_password_field(driver), "Password field did not appear after login"
        markers.append(mark_stage("STAGE4", "stage4-enter-login", "Entered Google login", {}, driver=driver))
        _assert_markers_in_logs(device_manager, markers)
    finally:
        if artifacts is None:
            try:
                device_manager.collect_logs()
            except Exception:
                pass


def test_stage5_enter_password(
    device_manager: DeviceFarmSessionManager, credentials: Dict[str, str]
):
    if not credentials["password"]:
        pytest.skip("TEST_GOOGLE_PASSWORD is not set")
    markers: List[str] = []
    driver = device_manager.ensure_driver()
    artifacts = None
    try:
        press_home(driver)
        activate_settings(driver)
        markers.append(
            mark_stage(
                "STAGE5",
                "stage1-open-settings",
                "Opened Settings",
                {"package": driver.current_package},
                driver=driver,
            )
        )
        assert navigate_to_accounts(driver) or open_manage_accounts(driver), "Failed to open Accounts section"
        markers.append(
            mark_stage("STAGE5", "stage2-open-accounts", "Opened Accounts settings", {}, driver=driver)
        )
        open_manage_accounts(driver)
        assert tap_add_account_google(driver), "Failed to tap Add account -> Google"
        markers.append(
            mark_stage("STAGE5", "stage3-add-account-google", "Tapped Add account Google", {}, driver=driver)
        )
        assert enter_google_login(driver, credentials["email"]), "Failed to enter Google login"
        markers.append(mark_stage("STAGE5", "stage4-enter-login", "Entered Google login", {}, driver=driver))
        assert wait_for_password_field(driver), "Password field did not appear after login"
        assert enter_google_password(driver, credentials["password"]), "Failed to enter Google password"
        markers.append(
            mark_stage("STAGE5", "stage5-enter-password", "Entered Google password", {}, driver=driver)
        )
        _assert_markers_in_logs(device_manager, markers)
    finally:
        if artifacts is None:
            try:
                device_manager.collect_logs()
            except Exception:
                pass


def test_stage6_enter_backup_code(
    device_manager: DeviceFarmSessionManager, credentials: Dict[str, str]
):
    if not credentials["backup_code"]:
        pytest.skip("TEST_GOOGLE_BACKUP_CODE is not set")
    markers: List[str] = []
    driver = device_manager.ensure_driver()
    artifacts = None
    try:
        press_home(driver)
        activate_settings(driver)
        markers.append(
            mark_stage(
                "STAGE6",
                "stage1-open-settings",
                "Opened Settings",
                {"package": driver.current_package},
                driver=driver,
            )
        )
        assert navigate_to_accounts(driver) or open_manage_accounts(driver), "Failed to open Accounts section"
        markers.append(
            mark_stage("STAGE6", "stage2-open-accounts", "Opened Accounts settings", {}, driver=driver)
        )
        open_manage_accounts(driver)
        assert tap_add_account_google(driver), "Failed to tap Add account -> Google"
        markers.append(
            mark_stage("STAGE6", "stage3-add-account-google", "Tapped Add account Google", {}, driver=driver)
        )
        assert enter_google_login(driver, credentials["email"]), "Failed to enter Google login"
        markers.append(mark_stage("STAGE6", "stage4-enter-login", "Entered Google login", {}, driver=driver))
        assert wait_for_password_field(driver), "Password field did not appear after login"
        assert enter_google_password(driver, credentials["password"]), "Failed to enter Google password"
        markers.append(
            mark_stage("STAGE6", "stage5-enter-password", "Entered Google password", {}, driver=driver)
        )
        assert wait_for_backup_field(driver), "Backup code field did not appear after password"
        assert enter_backup_code(driver, credentials["backup_code"]), "Failed to enter backup code"
        markers.append(
            mark_stage("STAGE6", "stage6-enter-backup-code", "Entered backup code", {}, driver=driver)
        )
        _assert_markers_in_logs(device_manager, markers)
    finally:
        if artifacts is None:
            try:
                device_manager.collect_logs()
            except Exception:
                pass


def test_stage7_finalize_auth(device_manager: DeviceFarmSessionManager, credentials: Dict[str, str]):
    markers: List[str] = []
    driver = device_manager.ensure_driver()
    artifacts = None
    try:
        press_home(driver)
        activate_settings(driver)
        markers.append(
            mark_stage(
                "STAGE7",
                "stage1-open-settings",
                "Opened Settings",
                {"package": driver.current_package},
                driver=driver,
            )
        )
        assert navigate_to_accounts(driver) or open_manage_accounts(driver), "Failed to open Accounts section"
        markers.append(
            mark_stage("STAGE7", "stage2-open-accounts", "Opened Accounts settings", {}, driver=driver)
        )
        open_manage_accounts(driver)
        assert tap_add_account_google(driver), "Failed to tap Add account -> Google"
        markers.append(
            mark_stage("STAGE7", "stage3-add-account-google", "Tapped Add account Google", {}, driver=driver)
        )
        if credentials["email"]:
            assert enter_google_login(driver, credentials["email"]), "Failed to enter Google login"
            markers.append(
                mark_stage("STAGE7", "stage4-enter-login", "Entered Google login", {}, driver=driver)
            )
        if credentials["password"]:
            assert wait_for_password_field(driver), "Password field did not appear after login"
            assert enter_google_password(driver, credentials["password"]), "Failed to enter Google password"
            markers.append(
                mark_stage("STAGE7", "stage5-enter-password", "Entered Google password", {}, driver=driver)
            )
        if credentials["backup_code"]:
            assert wait_for_backup_field(driver), "Backup code field did not appear"
            assert enter_backup_code(driver, credentials["backup_code"]), "Failed to enter backup code"
            markers.append(
                mark_stage("STAGE7", "stage6-enter-backup-code", "Entered backup code", {}, driver=driver)
            )
        assert finalize_google_auth(driver), "Failed to finalize Google auth"
        markers.append(
            mark_stage("STAGE7", "stage7-finalize-auth", "Finalize Google auth flow", {}, driver=driver)
        )
        _assert_markers_in_logs(device_manager, markers)
    finally:
        if artifacts is None:
            try:
                device_manager.collect_logs()
            except Exception:
                pass
