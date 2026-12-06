# Первый запуск Cloud Companion на PS4

## Сервер на ноутбуке

Подключите PS4 и ноутбук к одной локальной сети. Из корня проекта
установите зависимости, заполните `BOT_TOKEN` в корневом `.env` и запустите сервер.

```sh
python -m pip install -r requirements.txt
python -m uvicorn server.main:app --host 0.0.0.0 --port 8010 --no-access-log
```

Узнайте адрес ноутбука через `hostname -I` и задайте доступный консоли URL в
`PUBLIC_BASE_URL` и `base_url`. Используйте HTTP только в доверенной локальной сети.

## Установка через FTP

1. Включите FTP и загрузку плагинов в GoldHEN. Скопируйте
   `client/cloud_companion.prx` в `/data/GoldHEN/plugins/cloud_companion.prx`.
2. Запустите `./deploy_ps4.sh <IPv4-консоли>` или задайте `PS4_HOST`. Загрузчик GoldHEN запускает плагин при
   старте игры. Скрипт добавит запись в `/data/GoldHEN/plugins.ini`.

   ```ini
   [default]
   /data/GoldHEN/plugins/cloud_companion.prx
   ```

3. Запустите тестовую игру. При первом запуске плагин создаст
   `/data/cloud_companion/`, `/data/cloud_companion/tmp/` и, если его ещё нет,
   `/data/cloud_companion/config.ini`. Проверьте уведомление на ТВ. Замените шаблон
   файлом на основе `client/config.ini.example`, указав свой адрес сервера, и перезапустите игру.
   Для автоматизации через `deploy_ps4.sh` сохраните локальную копию как `client/config.ini.ready`.
   Используйте строки `ключ=значение` без секций.

   ```ini
   base_url=http://<IPv4-ноутбука>:8010
   legacy_tls=0
   poll_interval=5
   api_token=
   saves_root=
   ```

4. Отправьте шестизначный код в личном чате с ботом. Команда `/link <CODE>` также работает. Проверьте
   `/data/cloud_companion/companion.log` через FTP. При успешной привязке
   появятся ответы HTTP 200 и запись `Telegram pairing complete`.
   Чтобы проверить сканирование, задайте в `saves_root` путь к каталогу
   с папками сейвов и перезапустите игру. В логе появится число найденных папок.


`./deploy_ps4.sh` сохраняет существующий `/data/cloud_companion/config.ini`.
Команда `/web` использует `PUBLIC_BASE_URL`. После изменения адреса обновите `.env` и перезапустите сервер.

Для новой привязки закройте игру и выполните `./deploy_ps4.sh --reset-config`.
Скрипт переименует старый конфиг в `config.ini.backup-…` на консоли и загрузит
конфиг с пустым токеном. Старый файл сохраняет свои права доступа.

## Синхронизация сейвов

Если `save_key` пуст, клиент генерирует отдельный AES-ключ и записывает
его в защищённый `config.ini` перед первой отправкой. Сохраните этот ключ
для восстановления бэкапов.

Слоты запущенной игры перечисляются через SaveData и монтируются только для
чтения. Занятые слоты проверяются повторно в следующем цикле. Для другой игры
клиент пробует получить fingerprint из читаемого keystone в appmeta. Можно
также указать разрешённый fingerprint в
`/data/cloud_companion/fingerprints/CUSAxxxxx`. Если игра не предоставляет
fingerprint или SaveData отклоняет монтирование, слот пропускается с записью
в журнал. Успешные отправки сохраняются в `sync_state.txt`.

## Выпуск клиентского релиза

Увеличьте `CLIENT_VERSION` в `client/core/version.h` и отправьте коммит с
изменениями клиента в `origin/main`. На машине с OpenOrbis, доступом к
`xe-oracle` и авторизованным `gh` запустите:

```bash
OO_PS4_TOOLCHAIN=/path/to/OpenOrbis/PS4Toolchain \
INSTALL_BASE_URL=https://companion.example \
PYTHON="$PWD/.venv/bin/python" scripts/publish_client_release.sh
```

Команда собирает PRX и установщик, публикует их на GitHub и атомарно заменяет
`storage/releases/` на VPS. После публикации она удаляет предыдущие GitHub
Releases и их теги. Обычный серверный деплой эту команду не запускает.

Установщик доступен по `/downloads/PS4_Cloud_Companion_Installer.pkg`.
До публикации можно указать резервную HTTPS-ссылку `INSTALLER_PKG_URL`.
Для перехода с версии без OTA один раз установите новый PKG или обновите
PRX вручную через FTP. После привязки консоль проверяет релиз за пределами
30-секундного окна запуска и загружает его по HTTPS с проверкой сертификата.
После успешной замены запустите игру заново.
