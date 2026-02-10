"""
Тест подключения к Selectel Mobile Farm.

Этот тест проверяет базовое подключение к устройству через Appium.
Используйте его для проверки настройки перед запуском полных тестов.
"""

import os
from pathlib import Path

import pytest
from dotenv import load_dotenv

from device_farm_helpers import DeviceFarmSessionManager, mark_stage

# Загружаем переменные окружения
load_dotenv(Path(__file__).parent / ".env")


@pytest.fixture(scope="function")
def device_manager() -> DeviceFarmSessionManager:
    """Создает менеджер сессии для Selectel."""
    config_path = Path(__file__).parent / "selectel.yml"
    manager = DeviceFarmSessionManager(config_path)
    manager.ensure_driver()
    yield manager
    # Закрываем драйвер после теста
    if manager.driver:
        try:
            manager.collect_logs()
        except Exception:
            manager.driver.quit()


def test_connection(device_manager: DeviceFarmSessionManager):
    """Тест базового подключения к устройству."""
    driver = device_manager.ensure_driver()
    
    # Проверяем, что драйвер создан
    assert driver is not None, "Driver не создан"
    assert driver.session_id is not None, "Session ID отсутствует"
    
    # Получаем информацию об устройстве
    platform_name = driver.capabilities.get("platformName")
    device_name = driver.capabilities.get("deviceName", "Unknown")
    
    mark_stage(
        "CONNECTION_TEST",
        "test_connection",
        f"Подключено к устройству: {device_name}",
        {
            "platformName": platform_name,
            "deviceName": device_name,
            "session_id": driver.session_id,
        },
        driver=driver,
    )
    
    assert platform_name == "Android", f"Ожидался Android, получен {platform_name}"


def test_device_info(device_manager: DeviceFarmSessionManager):
    """Тест получения информации об устройстве."""
    driver = device_manager.ensure_driver()
    
    # Получаем базовую информацию
    current_package = driver.current_package
    current_activity = driver.current_activity
    
    mark_stage(
        "DEVICE_INFO",
        "test_device_info",
        "Получена информация об устройстве",
        {
            "current_package": current_package,
            "current_activity": current_activity,
        },
        driver=driver,
    )
    
    # Проверяем, что можем получить информацию
    assert current_package is not None or current_activity is not None, "Не удалось получить информацию об устройстве"


def test_basic_interaction(device_manager: DeviceFarmSessionManager):
    """Тест базового взаимодействия с устройством."""
    driver = device_manager.ensure_driver()
    
    # Пробуем нажать кнопку Home
    try:
        driver.press_keycode(3)  # KEYCODE_HOME
        mark_stage(
            "BASIC_INTERACTION",
            "test_basic_interaction",
            "Нажата кнопка Home",
            {},
            driver=driver,
        )
    except Exception as e:
        pytest.fail(f"Не удалось выполнить базовое взаимодействие: {e}")


if __name__ == "__main__":
    # Можно запустить напрямую для быстрой проверки
    pytest.main([__file__, "-v"])
