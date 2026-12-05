# Android-приложение «Ассистент» (APK)

Тонкая нативная оболочка: WebView, который открывает локальный сервер ассистента
(ту же PWA). Приложение не хранит письма и пароли — только адрес сервера.

## Уже собрано

`android/out/Assistant.apk` — 97 КБ, подписан отладочным ключом, minSdk 24
(Android 7+), targetSdk 34.

Установка:

1. Скачайте APK прямо с сервера: в приложении Настройки → «Скачать приложение
   для Android (.apk)», либо откройте `http://<IP-ПК>:8765/app.apk` в браузере
   телефона.
2. Разрешите установку из этого источника (Chrome предложит).
3. При первом запуске приложение спросит адрес сервера — тот, что показывает
   `run.bat` на компьютере (`http://192.168.1.50:8765`), либо облачный адрес
   `https://assistant.вашдомен.ru`. Для облака дополнительно введите токен
   доступа в Настройках приложения.
4. Кнопка ⟳ — обновить, ⚙ — сменить адрес сервера.

## Сборка с нуля

```powershell
# 1. JDK 17 + Android SDK (platform-tools, platform 34, build-tools 34)
python tools/install_android_sdk.py   # если sdkmanager не работает — tools/fetch_sdk.py

# 2. Иконки
cd android
python make_android_icons.py

# 3. APK
python build.py
```

Сборка без Gradle: `aapt2 compile/link` → `javac` → `d8` → `zipalign` →
`apksigner`. Поэтому не нужны ни Gradle, ни Android Studio, ни Maven.

## Структура

```
android/
  AndroidManifest.xml              манифест (package com.assistant.app)
  src/com/assistant/app/MainActivity.java   WebView + выбор адреса сервера
  res/values/colors.xml            цвет фона adaptive-иконки
  res/mipmap-anydpi-v26/           adaptive icon
  res/mipmap-*/                    растровые иконки (legacy + foreground)
  make_android_icons.py            генерация иконок из assistant/static
  build.py                         сборка и подпись APK
  keystore/debug.keystore          отладочный ключ (android/android)
  out/Assistant.apk                результат
```

## Что внутри MainActivity

- WebView с JS, DOM storage, mixed content, разрешён cleartext (http в локальной сети).
- Адрес сервера хранится в SharedPreferences, задаётся при первом запуске.
- Баннер «Нет связи с сервером» при ошибке загрузки, нажатие — повторить.
- Кнопки в шапке: ⟳ обновить, ⚙ сменить адрес.
- Кнопка «Назад» листает историю WebView, затем выходит.
- Возврат в приложение перезагружает страницу (свежие данные).

## Ограничения

- Подпись **отладочная**: для Play нужен свой keystore и release-сборка
  (`--ks` свой, `--minify` не требуется). Для личного использования этого
  достаточно, но при обновлении APK подпись должна совпадать.
- Нужен запущенный сервер и общая Wi-Fi сеть; из мобильного интернета не работает
  без проброса порта/VPN.
- Проверено сборкой и `apksigner verify`, на физическом устройстве не запускалось
  (в среде нет эмулятора/ADB-устройства). При первом запуске на телефоне, если
  что-то не так, присылайте текст ошибки — поправлю.
- `targetSdk 34` требует, чтобы WebView был обновлён (на современных телефонах так и есть).
