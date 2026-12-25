# Telemetrie-Endpoint

Empfängt die opt-in Nutzungsstatistik von open bridge server
([openbridgeserver#1235](https://github.com/abeggled/openbridgeserver/issues/1235)) unter
`https://telemetry.open-bridge.io`.

| Endpoint | Verhalten |
|---|---|
| `POST /v1/ping` | prüft gegen `ping.schema.json`, legt die Zeile der Installation an oder ersetzt sie; `204`, `422` bei Schemafehler, `413` über 4 KB, `429` bei mehr als einem Ping pro Stunde und ID |
| `DELETE /v1/installations/{id}` | löscht die Zeile; `204` auch bei unbekannter ID |
| `GET /healthz` | Zustand des Dienstes |

Ein Ping ohne `features` wird auch innerhalb der Stunde angenommen, wenn vorher `features`
gespeichert waren: Der Widerruf der zweiten Einwilligung wirkt sofort. Weil keine IP-Adressen
vorliegen, gibt es keine Begrenzung pro Absender; stattdessen werden höchstens 500 neue
Installationen pro Stunde angenommen (`MAX_NEW_PER_HOUR`).

## Was gespeichert wird

Eine Tabelle mit einer Zeile pro Installation und nur dem letzten Stand: `installation_id`,
`first_seen`, `last_seen`, `version`, `channel`, `platform`, `arch`, `os_id`, `python`,
`features_json`. Keine Ping-Historie, keine IP-Adresse, kein User-Agent. Caddy reicht die Adresse
nicht weiter und schreibt sie auch bei Fehlern nicht ins Log (globaler Block im `Caddyfile`).

**Löschung:** sofort durch `DELETE` (Zustimmung zurückgezogen oder ID zurückgesetzt). Liegt der letzte
Ping länger als 90 Tage zurück, löscht der nächste erfolgreiche tägliche Löschlauf den Datensatz.
Auf Anfrage mit `installation_id`:

```sh
curl -X DELETE https://telemetry.open-bridge.io/v1/installations/<id>
```

**Backup:** keines. Die Daten sind ersetzbar, und ein Backup würde Löschungen unterlaufen.

**Zugriff:** nur wer Shell-Zugriff auf den Server hat. Der Container ist nicht auf dem Host
veröffentlicht.

## Deployment

1. DNS-Eintrag `telemetry.open-bridge.io` auf den Server.
2. Dienst starten, `CADDY_NETWORK` ist das Docker-Netz des Caddy-Containers:

   ```sh
   CADDY_NETWORK=<netz> docker compose -f telemetry/docker-compose.yml up -d --build
   ```

3. `Caddyfile` übernehmen und Caddy neu laden. Danach prüfen:
   `curl https://telemetry.open-bridge.io/healthz`
4. `openbridgeserver-ops` mit einem Deploy Key mit Schreibrecht für dieses Repo klonen.
   Sobald [Ops-PR #2](https://github.com/abeggled/openbridgeserver-ops/pull/2) enthalten ist,
   den täglichen Lauf einrichten:

   ```cron
   17 3 * * *  python3 /pfad/openbridgeserver-ops/scripts/publish_stats.py
   ```

   Der Container heisst standardmässig `telemetry`. Bei einem anderen Namen im Cron-Job
   `TELEMETRY_CONTAINER` setzen. Ein bestehender Aufruf von `telemetry/daily.sh` ruft denselben
   Ops-Job auf. Dafür muss der angegebene Ops-Checkout `scripts/publish_stats.py` enthalten.

Der Cronjob löscht abgelaufene Zeilen vor der Prüfung und Veröffentlichung der Statistik. Fällt ein
Löschlauf aus, bleiben diese Zeilen bis zum nächsten erfolgreichen Löschlauf gespeichert.

## Statistik

Der Ops-Job veröffentlicht `stats/latest.json` und `stats/YYYY-MM-DD.json` mit der Anzahl
Installationen in den letzten 90 Tagen, den aktiven Installationen in 7 und 30 Tagen und
Zählungen je Feld. Werte mit weniger als fünf Installationen landen in `other`. Schlägt die
Prüfung vor dem Push fehl, bleiben die zuletzt veröffentlichten Dateien erhalten.

Pings sind anonym, ihr Inhalt ist also nicht vertrauenswürdig. `version`, `arch`, `os_id` und
`adapters` erscheinen deshalb nur mit Werten, die `app/labels.py` kennt; alles andere zählt als
`other`. Nightlies werden je Tag ohne Commit gezählt. Neue Adapter, Architekturen oder
Distributionen dort ergänzen; gespeicherte Pings zählen ab dem nächsten täglichen Lauf richtig.

## Schema ändern

`ping.schema.json` wird in `openbridgeserver` unter `tests/contracts/telemetry-ping.schema.json`
gespiegelt. Reihenfolge: zuerst hier deployen, dann den Client ändern. Ein neues Feld braucht
außerdem die Datenschutzerklärung, die Hilfeseite und eine neue Einwilligung.

## Tests

```sh
cd telemetry && pip install -r requirements_dev.txt && pytest
```
