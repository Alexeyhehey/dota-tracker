# Подпись установщика

Состояние на 11.12.2026: установщик — `DotaImprove-Setup.cmd`. Windows показывает «Unknown Publisher» и
предупреждение SmartScreen. Сам пакет клиента подписан своим ключом выпуска (Ed25519, `tools/release_sign.py`),
это защищает обновления, но не убирает предупреждение Windows.

## Что выяснено (ссылки — в конце)
- `.cmd` подписать Authenticode нельзя: в списке типов SignTool его нет. Подписывать можно exe, msi, msix, ps1.
  Любой путь начинается с маленького `.exe`-загрузчика вместо `.cmd` (Inno Setup, NSIS или свой stub), логика
  загрузки и проверки SHA-256 остаётся прежней.
- Подпись OV/EV не убирает SmartScreen сразу: репутация копится неделями и сотнями чистых установок, EV с 2024
  года не даёт мгновенного доверия. Смена сертификата сбрасывает репутацию издателя.
- Без предупреждения сразу — только Microsoft Store (MSIX переподписывает Microsoft). Регистрация физлица
  бесплатна с 09.2025 (паспорт + селфи); пускает ли она жителей РФ/РБ — не подтверждено.
- SignPath Foundation — бесплатно для открытых проектов: лицензия OSI без коммерческого двойного
  лицензирования, сборка в CI из репозитория, MFA, ручное одобрение релиза; издателем будет «SignPath
  Foundation». У репозитория сейчас нет лицензии, а продукт планируется платным — это расходится с условиями.
- Azure Artifact Signing (~$9.99/мес) — физлица только США и Канада.
- Certum Open Source (€49–69) — продажи гражданам РФ и РБ приостановлены с 2022.
- OV: SSL.com от $129/год (облачный ключ eSigner), Sectigo и DigiCert — РФ/РБ не обслуживают; срок
  сертификата с 01.03.2026 не больше 460 дней.

## Порядок, если решено подписывать
1. `.exe`-загрузчик вместо `.cmd` (без подписи тоже полезен: понятнее для игрока, один файл).
2. Проверить доступность Microsoft Store для страны владельца — если да, MSIX в Store.
3. Иначе — OV у CA, который обслуживает страну владельца (или юрлицо в другой стране), ключ в облаке CA;
   подпись — отдельный шаг `tools/build_beta.py` после сборки, ключ вне репозитория.
4. Деньги, регистрации и выбор лицензии — решения владельца.

## Источники
- https://learn.microsoft.com/windows/win32/seccrypto/cryptography-tools
- https://learn.microsoft.com/windows/apps/package-and-deploy/code-signing-options
- https://learn.microsoft.com/windows/apps/package-and-deploy/smartscreen-reputation
- https://learn.microsoft.com/en-us/windows/apps/publish/partner-center/open-a-developer-account
- https://learn.microsoft.com/azure/artifact-signing/quickstart
- https://signpath.org/terms
- https://www.certum.eu/en/?p=9839
- https://www.ssl.com/certificates/code-signing/buy/
- https://knowledge.digicert.com/alerts/code-signing-certificates-459-day-validity
- https://www.sectigo.com/knowledge-base/detail/Banned-Country-List-1527076085907
