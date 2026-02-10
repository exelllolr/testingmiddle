# Миграция MLBB автоматизации на Selectel Mobile Farm

## Описание проекта

Проект для автоматизации входа в Google аккаунт на Android устройстве из фермы Selectel и установки/входа в игру Mobile Legends: Bang Bang (MLBB).

## Текущий статус

✅ **Реализовано:**
- Авторизация Google на BrowserStack (полный flow: логин → пароль → backup code)
- Тесты для всех этапов авторизации
- Логирование и сбор артефактов

🚧 **В процессе миграции:**
- Адаптация кода для Selectel Mobile Farm
- Установка MLBB
- Вход в игру с Google аккаунтом

## Структура проекта

```
.
├── bs_helpers.py              # Хелперы для BrowserStack (старая версия)
├── device_farm_helpers.py     # Хелперы для Selectel (новая версия)
├── test_minimize_settings.py  # Тесты авторизации Google
├── browserstack.yml           # Конфигурация BrowserStack
├── selectel.yml              # Конфигурация Selectel
├── .env.example              # Пример переменных окружения
└── requirements.txt          # Зависимости Python
```

## Быстрый старт

### 1. Установка зависимостей

```bash
pip install -r requirements.txt
```

### 2. Настройка Selectel Mobile Farm

**Подробная инструкция:** см. [SETUP_SELECTEL.md](./SETUP_SELECTEL.md)

Кратко:
1. Зарегистрируйтесь в Selectel и получите доступ к Mobile Farm
2. Создайте ADB ключ и загрузите его в панель Selectel
3. Подключитесь к устройству: `adb connect adb.mobfarm.selectel.ru:3094`
4. Получите UDID устройства: `adb devices`

### 3. Настройка переменных окружения

Скопируйте `.env.example` в `.env` и заполните:

```bash
cp .env.example .env
```

**Обязательные переменные:**
- `SELECTEL_DEVICE_UDID` - UDID устройства (из `adb devices`)
- `SELECTEL_APPIUM_HOST` - Host Appium сервера (по умолчанию: 127.0.0.1)
- `SELECTEL_APPIUM_PORT` - Port Appium сервера (по умолчанию: 4723)
- `TEST_GOOGLE_EMAIL` - Email Google аккаунта
- `TEST_GOOGLE_PASSWORD` - Пароль Google аккаунта
- `TEST_GOOGLE_BACKUP_CODE` - Резервный код для 2FA

### 4. Проверка подключения

```bash
# Тест подключения к Selectel
pytest test_selectel_connection.py -v
```

### 5. Запуск E2E теста (Selectel + MLBB)

**Сначала должен быть запущен Appium.** Иначе pytest выдаст ошибку «Подключение отклонено».

**Вариант А — одной командой (рекомендуется):**
```powershell
powershell -ExecutionPolicy Bypass -File run_e2e.ps1
```
Скрипт сам подставит ANDROID_HOME (если не задан), запустит Appium и затем pytest.

**Вариант Б — вручную:**
1. В первом терминале:
   ```bash
   appium
   ```
   (Нужно задать ANDROID_HOME, если ещё не задан, например: `set ANDROID_HOME=C:\Users\<user>\AppData\Local\Android\Sdk`)
2. Во втором терминале из каталога проекта:
   ```bash
   python -m pytest test_e2e_selectel_mlbb.py -v -m e2e
   ```

### 6. Остальные тесты

```bash
# Тесты авторизации Google (старые, для BrowserStack)
pytest test_minimize_settings.py

# Проверка подключения к Selectel
pytest test_selectel_connection.py -v
```

## План миграции

Подробный план миграции см. в [MIGRATION_PLAN.md](./MIGRATION_PLAN.md)

## Документация

- [Selectel Mobile Farm API](https://docs.selectel.ru/api/mobile-farm)
- [Selectel Appium Example](https://github.com/selectel/mobile-farm-appium-example)

## Следующие шаги

1. ✅ Создана базовая структура для Selectel
2. ⏳ Изучить Selectel API и настроить подключение
3. ⏳ Адаптировать тесты для новой фермы
4. ⏳ Реализовать установку MLBB
5. ⏳ Реализовать вход в игру
6. ⏳ Протестировать полный E2E flow
7. ⏳ Записать видео демонстрации
