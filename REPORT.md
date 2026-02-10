# Краткий отчёт по миграции автоматизации MLBB на Selectel Mobile Farm

## 1. Провайдер фермы и мотивация

- **Выбранный провайдер**: Selectel Mobile Farm.
- **Почему:**
  - Даёт **полный ADB‑доступ** к устройствам (подключение по `adb connect`, установка APK, чтение логов).
  - Нет ограничений на установку сторонних APK (на BrowserStack MLBB недоступна).
  - Есть готовые примеры работы с Appium и простая модель подключения (хост/порт + UDID).

## 2. Что осталось от старого решения (BrowserStack)

- Модуль `bs_helpers.py`:
  - Полная логика онбординга Google‑аккаунта:
    - `enter_google_login`, `enter_google_password`, `enter_backup_code`;
    - `wait_for_password_field`, `wait_for_backup_field`;
    - `finalize_google_auth`, `press_home` и навигация по Settings.
  - Логирование действий и этапов через `agent_log` и `mark_stage`.
- Структура тестов:
  - Сначала логин в Google‑аккаунт на устройстве.
  - Затем действия в приложениях (Play Store, MLBB).

## 3. Что изменено / добавлено

### 3.1. Новый слой фермы (Selectel)

- Создан модуль `device_farm_helpers.py` с классом `DeviceFarmSessionManager`:
  - Читает `selectel.yml` и `.env`.
  - Собирает капабилити `UiAutomator2Options` без BrowserStack.
  - Проверяет доступность Appium (`/status`).
  - Проверяет ADB‑подключение (`adb devices`), при `offline` выполняет `adb disconnect` / `adb connect`.
  - Управляет жизненным циклом драйвера (`webdriver.Remote`) и логами.

### 3.2. Установка MLBB

- **Основной путь — из APK:**
  - Если в `.env` задан корректный `APP_PATH`, игра устанавливается через:
    - `adb -s <UDID> install -g <APP_PATH>` с увеличенным таймаутом (до 600 секунд).
- **Fallback — через Google Play:**
  - Открываем карточку `market://details?id=com.mobile.legends`:
    - через `mobile: shell` или `adb shell am start ...`.
  - Если нужно — поиск по UI:
    - ввод `Mobile Legends: Bang Bang` в строку поиска;
    - выбор результата только с полным названием игры;
    - клик по `Установить` и ожидание завершения установки.
- В капабилити **не передаётся `app`**, чтобы Appium не пытался сам ставить APK при старте сессии (это устранило таймауты `androidInstallTimeout`).

### 3.3. Вход в игру через Google

- Реализована функция `login_mlbb_with_google`:
  1. На экране MLBB «Сменить аккаунт» выбирает `Аккаунт Google`.
  2. В системном диалоге «Выберите аккаунт…» выбирает сохранённый Google‑аккаунт.
  3. На экране «Разрешите вход в приложение…» нажимает `Принять и дать доступ` / `Allow`.
- Все шаги логируются в `agent_debug.log`.

### 3.4. Тесты под Selectel

- `test_selectel_connection.py` — проверка:
  - успешного создания сессии Appium;
  - получения информации об устройстве;
  - базовых действий (кнопка HOME).
- `test_e2e_selectel_mlbb.py` — полный e2e‑сценарий:
  1. Play Store → логин в Google (логин, пароль, резервный код).
  2. Установка MLBB (из APK или Play).
  3. Запуск MLBB.
  4. Вход в игру через Google‑аккаунт.

## 4. Как запускать и что нужно для прогона

### 4.1. Зависимости

pip install -r requirements.txt
npm install -g appium
