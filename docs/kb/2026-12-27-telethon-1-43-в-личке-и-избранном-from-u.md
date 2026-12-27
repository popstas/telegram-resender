---
kind: fact
tags: []
by: 19b70bad-6bb3-41d8-ac9e-dc71bab494a5
date: 2026-12-27
source: https://github.com/popstas/telegram-resender/pull/66
---
Telethon 1.43: в личке (и «Избранном») from_user в iter_messages/get_messages фильтруется на клиенте и листает всю историю; в группах фильтрует сервер. Глобальный поиск messages.Search с InputPeerEmpty супергруппы не видит, поэтому «свой последний чат» ищется обходом iter_dialogs (src/connect.py, _find_last).
