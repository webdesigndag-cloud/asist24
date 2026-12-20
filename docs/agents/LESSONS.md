# Уроки инцидентов (Asist24 / DSH)

## 2026-12-20 — BOM в `package.json` desktop-профиля → DSH не стартовал

**Что случилось.** При починке ссылок на локальные плагины после переноса проекта в `D:\Asist`
файл `C:\Users\user\.dsh\profiles\desktop\package.json` был перезаписан через PowerShell
`Set-Content -Encoding UTF8`. В PowerShell 5.1 это UTF-8 **с BOM** (`EF BB BF`).
DSH читает манифест профиля через `JSON.parse` без снятия BOM → `SyntaxError: Unexpected token 'п»ї'`
→ приложение падало на старте (7 краш-логов с 11:33 до 12:22 МСК, `readProfileManifest`).
Файл восстановили без BOM — DSH стартовал, плагины загрузились.

**Правило на будущее:**
- JSON/YAML-конфиги DSH (и вообще JSON) писать **только UTF-8 без BOM**:
  Python `Path.write_text(..., encoding="utf-8")`;
  PowerShell: `[IO.File]::WriteAllText($path, $text, (New-Object System.Text.UTF8Encoding($false)))`.
- **Не использовать** `Set-Content -Encoding UTF8` в PowerShell 5.1 (и `Out-File` с той же кодировкой).
- После правок конфигов — прогонять `python tests/check_no_bom.py` (exit 0 = чисто).
- Копии/бэкапы файлов тоже проверять: `package — копия.json` тоже содержала BOM.
