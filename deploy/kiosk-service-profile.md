# Профиль служб и watchdog

Сохранить GDM/Xorg, logind, user manager, dbus, polkit, snapd и Chromium mounts, nginx, NetworkManager, wpa_supplicant, resolved, SSH, UART, timesyncd, journald, udev и аудио. rsyslog полезен для отдельной ротации ядра. Не менять сетевые настройки, работу точки доступа и политику обновления.

1. Системные cups.service, cups-browsed.service, cups.socket, cups.path при подтверждённом отсутствии печати. Проверить snap connections chromium. Snap CUPS составляет отдельную группу.
2. ModemManager.service при отсутствии модема. Проверить сохранение Ethernet и Wi-Fi.
3. Bluetooth и Avahi оставить до проверки периферии и обнаружения фоторамок. fwupd считать обслуживающим компонентом.

Для каждого кандидата записать is-enabled, is-active и list-dependencies --reverse. Отключать отдельными группами с systemctl disable --now для исходно enabled unit, со stop для static unit. Проверить .socket/.path и повторную активацию. При откате восстановить ровно исходную активность и enable-состояние. Пакеты не удаляются, маскировка по умолчанию не применяется.

## Watchdog sunxi-wdt

Шаблон systemd/90-telerepka-watchdog.conf.example не устанавливается автоматически. Аппаратный RuntimeWatchdog остаётся выключенным. Аудит зафиксировал отклонение 600 секунд на reboot и регистрацию устройства с 16 секундами.

После отдельного согласования проверить на контрольной плате наличие UART и загрузочного восстановления, единственного владельца /dev/watchdog, фактически принимаемые параметры и штатный запуск/выключение. Предлагаемый runtime-кандидат — RuntimeWatchdogSec=16s, RebootWatchdogSec=0, KExecWatchdogSec=0, nowayout=0. Только PID 1 обслуживает аппаратный watchdog. WatchdogSec=90s у процессов датчиков к аппаратному устройству не обращается. Не проверять пропуск обслуживания на рабочем узле.

При откате убрать установленный drop-in или вернуть RuntimeWatchdogSec=0 и применить настройки в согласованное окно. Если доступ потерян, удалить drop-in из корневой ФС через консоль восстановления.

Для системных групп printing и modem скрипт kiosk-service-profile.sh поддерживает inspect, apply и restore. inspect доступен без root. apply сначала создаёт закрытый файл состояния (существующий файл не перезаписывается), затем выключает группу. При частичном сбое используйте restore с этим файлом. Скрипт не управляет snap CUPS. Для печати проверить печатную очередь и snap connections chromium, для модема — физически используемое подключение до применения.
