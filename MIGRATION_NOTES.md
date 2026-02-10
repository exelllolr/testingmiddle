
---

### MIGRATION_NOTES.md (документация по изменениям и слою фермы)

# MIGRATION_NOTES: миграция с BrowserStack на Selectel Mobile Farm

## 1. Цель

Перенести существующий поток автоматизации:

1. Логин в Google на Android‑устройстве.
2. Установка и запуск Mobile Legends: Bang Bang (MLBB).
3. Вход в игру под этим Google‑аккаунтом.

с фермы BrowserStack на ферму Selectel Mobile Farm, не переписывая логику онбординга Google и минимально меняя внешний интерфейс тестов.

---

## 2. Архитектура до и после миграции

### 2.1. Старый слой (BrowserStack)

- Модуль `bs_helpers.py`:
  - `BrowserStackSessionManager`:
    - читает `browserstack.yml` + `.env`;
    - собирает капабилити для BrowserStack (`UiAutomator2Options` + `bstack:options`);
    - создаёт удалённый драйвер `webdriver.Remote` с URL вида `https://<user>:<key>@hub.browserstack.com/wd/hub`;
    - по завершении сессии скачивает логи и видео через API.
  - UI‑хелперы:
    - шаги онбординга Google (логин, пароль, 2FA, backup‑код);
    - навигация по Android Settings, нажатие HOME и т.п.

Ограничение: MLBB нельзя установить на устройствах BrowserStack, поэтому e2e‑сценарий не покрывает установку и вход в игру.

### 2.2. Новый слой (Selectel)

- Модуль `device_farm_helpers.py`:
  - `DeviceFarmSessionManager`:
    - читает `selectel.yml` и `.env`;
    - собирает капабилити для Appium/UiAutomator2 без привязки к конкретному облаку;
    - работает с обычным Appium‑сервером (локальным или прокси Selectel);
    - использует ADB (как при локальной отладке устройства).
  - Функции:
    - проверка доступности Appium;
    - проверка/восстановление ADB‑подключения;
    - установка MLBB (APK/Play);
    - запуск игры;
    - логин в MLBB через Google‑аккаунт.

Логика онбординга Google целиком остаётся в `bs_helpers.py` и используется новым слоем через Appium‑драйвер.

---

## 3. Конфигурация Selectel и окружения

### 3.1. `selectel.yml`

Формат:

# Appium
appium_host: ${SELECTEL_APPIUM_HOST:-127.0.0.1}
appium_port: ${SELECTEL_APPIUM_PORT:-4723}

# Устройство
udid: ${SELECTEL_DEVICE_UDID}
device_name: ${SELECTEL_DEVICE_NAME:-Android Device}
platform_version: ${SELECTEL_PLATFORM_VERSION:-13.0}

# APK MLBB (для ручной установки через adb)
app_path: ${APP_PATH}

# Общие капабилити
capabilities:
  newCommandTimeout: 300
  autoGrantPermissions: true
  noReset: false
  fullReset: false
```

### 3.2. `.env`

Содержит конкретные значения для переменных окружения, включая:

- доступ к ферме (`SELECTEL_DEVICE_UDID`, `SELECTEL_APPIUM_HOST`, `SELECTEL_APPIUM_PORT`);
- тестовый Google‑аккаунт (`TEST_GOOGLE_EMAIL`, `TEST_GOOGLE_PASSWORD`, `TEST_GOOGLE_BACKUP_CODE`);
- путь к APK MLBB (`APP_PATH`) и имя пакета (`MLBB_PACKAGE_NAME`).

---

## 4. DeviceFarmSessionManager и создание сессии

### 4.1. `load_device_farm_options`

- Загружает `.env` и `selectel.yml`.
- Настраивает `UiAutomator2Options`:
  - `platformName=Android`,
  - `automationName=UiAutomator2`,
  - `udid=<SELECTEL_DEVICE_UDID>`,
  - `deviceName`, `platformVersion`.
- **Не устанавливает capability `app`**, даже если `APP_PATH` указан:
  - установка APK переносится в отдельный шаг (`install_mlbb`), чтобы избежать таймаутов при старте сессии.

### 4.2. Проверка Appium и ADB

- `_check_appium_reachable(remote_url)`:
  - вызывает `GET <remote_url>/status`;
  - при ошибке выбрасывает `RuntimeError` c подсказками, как запустить Appium.

- `_ensure_adb_connected(udid)`:
  - смотрит `adb devices`;
  - если устройство `offline` — делает `adb disconnect` + `adb connect`;
  - если нет в списке — делает `adb connect`;
  - используется и при старте драйвера, и при установке APK.

### 4.3. Жизненный цикл драйвера

- `ensure_driver()`:
  - загружает капабилити и URL Appium;
  - проверяет Appium и ADB;
  - создаёт `webdriver.Remote`;
  - сохраняет `session_id`.

- `collect_logs()`:
  - закрывает драйвер;
  - создаёт директорию `logs/<session_id>`;
  - возвращает объект `SessionArtifacts` с путём к логам.

---

## 5. Установка MLBB

### 5.1. Приоритеты

Функция `install_mlbb(driver, apk_path=None)`:

1. Если существует `APP_PATH` — установка через ADB.
2. Если `APP_PATH` не задан, но игра уже установлена — просто возвращает `True`.
3. Иначе — установка из Google Play.

### 5.2. Установка через ADB

- Устройство должно быть подключено (`adb devices` → `device`).
- Выполняется:

adb -s <SELECTEL_DEVICE_UDID> install -g <APP_PATH>
