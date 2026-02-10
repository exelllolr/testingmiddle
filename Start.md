1. Регистрация и базовая настройка Selectel Mobile Farm
Регистрация в Selectel
Зайди на сайт Selectel, создай аккаунт.
Включи услугу Mobile Farm (часто через раздел «Услуги» → Mobile Farm / Мобильная ферма).
Создание проекта / пула устройств
В панели Selectel открой раздел Mobile Farm.
Создай проект (если нужно) и выбери доступный пул/кластер устройств Android.
Выбор устройства
В интерфейсе Mobile Farm найди устройство (например, SAMSUNG A15, Android 13).
Обрати внимание на параметры:
модель,
версия Android,
наличие Google Play.
Нажми подключиться / connect и запомни адрес для ADB, обычно вида:
adb.mobfarm.selectel.ru:9057
(это и есть UDID устройства для adb).
Создание и добавление ADB‑ключа
На локальной машине сгенерируй ADB‑ключ (чаще всего он уже есть, если ты пользовался adb):
по умолчанию ключи лежат в ~/.android/adbkey и ~/.android/adbkey.pub.
В панели Selectel:
открой раздел управления ключами ADB,
загрузи публичный ключ adbkey.pub.
Привяжи ключ к своему аккаунту/проекту Mobile Farm.
2. Подготовка локального окружения
2.1. Установка инструментов
Python 3.11+
Установи с официального сайта или через пакетный менеджер.
Проверь:
     python --version
Node.js и Appium
Установи Node.js LTS.
Затем:
     npm install -g appium     appium --version
Android SDK (ADB)
Установи Android Studio или отдельно Android SDK.
Убедись, что platform-tools (adb) доступны в PATH:
     adb version
JDK (Java)
Установи JDK 11 или 17 (Temurin / OpenJDK).
Пропиши переменные:
JAVA_HOME — путь к JDK, например:
C:\Program Files\Java\jdk-17
добавь %JAVA_HOME%\bin в PATH.
Проверь:
     java -version
2.2. Клонирование репозитория и зависимости
Клонировать репозиторий с тестовым заданием
   git clone <url_нового_репозитория> Test-Task   cd Test-Task
Установить Python‑зависимости
   pip install -r requirements.txt
3. Настройка .env и selectel.yml
3.1. Создать .env из примера
В корне проекта:
   cp .env.example .env    # на Windows в PowerShell: copy .env.example .env
Открой .env и заполни:
# Selectel Mobile FarmSELECTEL_DEVICE_UDID=adb.mobfarm.selectel.ru:9057   # твой UDID из панели (adb-адрес)SELECTEL_DEVICE_NAME=SAMSUNG a15                    # любое удобное имяSELECTEL_APPIUM_HOST=127.0.0.1SELECTEL_APPIUM_PORT=4723# Тестовый Google-аккаунт (НУЖНЫ реальные рабочие данные)TEST_GOOGLE_EMAIL=example@gmail.comTEST_GOOGLE_PASSWORD=super_secret_passwordTEST_GOOGLE_BACKUP_CODE=12345678   # действующий 8-значный резервный код# Mobile Legends: Bang BangAPP_PATH=C:/Users/you/Desktop/Test-Task/apks/mlbb.apk   # абсолютный путь к APK MLBBMLBB_PACKAGE_NAME=com.mobile.legends
> Важно: APP_PATH должен указывать на реально существующий файл mlbb.apk.
3.2. Проверка selectel.yml
В selectel.yml обычно ничего менять не нужно — он уже использует значения из .env. Просто убедись, что:
udid: ${SELECTEL_DEVICE_UDID}appium_host: ${SELECTEL_APPIUM_HOST:-127.0.0.1}appium_port: ${SELECTEL_APPIUM_PORT:-4723}app_path: ${APP_PATH}
4. Подключение к устройству Selectel по ADB
В терминале:
adb connect adb.mobfarm.selectel.ru:9057
Проверь:
adb devices
Ожидаемый вывод:
List of devices attachedadb.mobfarm.selectel.ru:9057    device
Если статус offline:
adb disconnect adb.mobfarm.selectel.ru:9057adb connect adb.mobfarm.selectel.ru:9057adb devices
5. Запуск Appium
В отдельном терминале из любого каталога:
appium
Оставь этот процесс запущенным (он должен слушать http://127.0.0.1:4723).
6. Проверка подключения тестом
Во втором терминале (корень проекта):
cd C:\Users\exelllolr\Desktop\Test-Task   # или путь к твоему репоpython -m pytest test_selectel_connection.py -v
Этот тест:
создаёт сессию Appium через DeviceFarmSessionManager;
проверяет platformName == Android;
делает базовые действия (получение текущего пакета, нажатие HOME).
Если он прошёл — базовая интеграция Appium + ADB + Selectel работает.
7. Запуск полного e2e‑сценария
7.1. Логика сценария
Тест test_e2e_selectel_mlbb.py::test_e2e_google_then_mlbb делает:
Google Play → логин:
открывает Play Store;
запускает добавление Google‑аккаунта;
вводит:
TEST_GOOGLE_EMAIL,
TEST_GOOGLE_PASSWORD,
TEST_GOOGLE_BACKUP_CODE (через экран 2FA);
проходит все экраны «Принять», «Не включать» и т.п.
Установка MLBB:
если APP_PATH указан и APK существует:
выполняет adb install -g <APP_PATH>;
иначе — пытается установить через Google Play.
Запуск MLBB:
вызывает driver.activate_app("com.mobile.legends");
ждёт загрузки игры.
Логин в игре через Google:
в меню «Сменить аккаунт» выбирает Аккаунт Google;
в системном диалоге выбирает нужный Google‑аккаунт;
на экране согласия нажимает Принять и дать доступ.
7.2. Команда запуска
Во втором терминале (Appium уже должен работать):
cd C:\Users\exelllolr\Desktop\Test-Taskpython -m pytest test_e2e_selectel_mlbb.py -v -m e2e
Во время выполнения:
на устройстве увидишь:
онбординг Google в Play Store (логин/пароль/резервный код);
затем установку MLBB (либо через APK, либо через Play);
запуск игры и вход через Google.
8. Альтернативный запуск через PowerShell‑скрипт (если есть run_e2e.ps1)
Если в проекте есть run_e2e.ps1, можно запустить всё одной командой:
cd C:\Users\exelllolr\Desktop\Test-Taskpowershell -ExecutionPolicy Bypass -File .\run_e2e.ps1
Скрипт:
сам подставит ANDROID_HOME, если он не задан;
запустит Appium;
выполнит e2e‑тест.