# Прокси TeleRepka

sing-box запускается отдельной службой `telerepka-vpn.service` от пользователя `telerepka-vpn`, слушает смешанный HTTP/SOCKS порт `127.0.0.1:10808`. Проверка VLESS выполняется при каждом запуске; sing-box получает проверенный конфиг `/run/telerepka-vpn/config.json`. Ключ доступен только root, конфигурация только root и службе. Установка использует SHA-256 из API официального стабильного релиза SagerNet для ARM64. Стандартная служба `sing-box.service` маскируется. TUN, системный прокси, DNS ОС, маршруты и правила межсетевого экрана не используются.

## Установка и запуск

На работающей плате выполнить `sudo bash vpn/install.sh` из checkout с интеграцией. Автоматический выбор релиза можно заменить передачей официального архива и его SHA-256 двумя аргументами. Установка сохраняет ранее существующий VLESS-файл. Для новой системы доступен `sudo bash deploy/install.sh --user USER --with-kiosk --with-vpn`. Параметр `--with-vpn` независим от настройки GDM. При раздельном запуске пользовательской службы выполнить `systemctl --user restart telerepka-chromium.service` из аккаунта киоска. В установке с GDM без отдельной пользовательской службы новый PAC загружается с новым сеансом киоска. Перезапуск Flask для PAC не требуется.

Владелец редактирует ключ только на плате:

```sh
sudoedit /etc/telerepka/vpn/vless.key
sudo systemctl restart telerepka-vpn.service
sudo /usr/local/lib/telerepka/vpn/status.sh
```

Файл содержит одну полную VLESS-ссылку. Комментарий в URI после `#` используется как метка и не влияет на соединение. Поддерживаются TCP (также `raw`), TLS, REALITY, Vision поверх TCP с TLS/REALITY, WS и gRPC в режиме `gun`. Поддерживаются `sni`, `fp`, `pbk`, `sid`, ALPN, параметры транспорта `host/path/serviceName` и URL-кодирование. Некорректные, повторные, неизвестные параметры и отключение проверки сертификата отклоняются. При пустом файле или ошибке старт пропускается; при аварии самого sing-box systemd перезапускает процесс через 10 секунд с ограничением 4 старта за 300 секунд. Если лимит достигнут после исправления причины, перед перезапуском выполнить `sudo systemctl reset-failed telerepka-vpn.service`.

Диагностика показывает состояние конфигурации, unit и TCP-порта. Доступный loopback-порт не подтверждает качество, TLS или авторизацию удалённого соединения. Проверка выполняется локально, отказ не участвует в логике перезапуска Flask, Chromium и GDM.

## Правила Chromium

Источники правил — `/etc/telerepka/vpn/proxy-domains.txt` и `/etc/telerepka/vpn/direct-domains.txt`. Одна DNS-зона на строку, `#` начинает комментарий. Совпадают точное имя или поддомен по границе точки. Исключения имеют приоритет. Неизвестные домены, IP-литералы, внутренние зоны и локальные имена получают DIRECT. Для дополнительных внутренних доменных суффиксов добавить строку в direct-файл.

После редактирования обновить публичный PAC и перезапустить только Chromium:

```sh
sudo /usr/bin/python3 -B /usr/local/lib/telerepka/vpn/generate_pac.py
systemctl --user restart telerepka-chromium.service
```

Публичный PAC хранится в `/usr/local/share/telerepka/proxy.pac`. Запускатель кодирует его в `data:` URL перед запуском Snap Chromium, поэтому PAC не зависит от Flask и доступа snap к этому пути. Для выбранных доменов PAC возвращает только локальный HTTP proxy; при остановленном sing-box они недоступны, остальные идут напрямую. PAC применяется к HTTP(S) и WebSocket Chromium, системные приложения и UDP WebRTC остаются в своей существующей конфигурации. Правила не включают все сервисы Google или Meta; новые домены добавляются после проверки.

При откате выполнить `sudo bash vpn/uninstall.sh`, затем перезапустить Chromium. Скрипт сохраняет ключ, пользовательские списки, исходные резервные копии и выделенную учётную запись. Состояние обычной службы sing-box восстанавливается. Для временного снятия PAC без удаления пакета можно передать `TELEREPKA_USE_PAC=0` в окружение user unit Chromium и перезапустить его.

Источники: [официальная установка sing-box](https://sing-box.sagernet.org/installation/package-manager/), [VLESS](https://sing-box.sagernet.org/configuration/outbound/vless/), [TLS и REALITY](https://sing-box.sagernet.org/configuration/shared/tls/), [поддержка PAC data URL в Chromium](https://chromium.googlesource.com/chromium/src/+/HEAD/net/proxy_resolution/pac_file_fetcher_impl.cc).
