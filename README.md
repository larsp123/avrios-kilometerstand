# Avrios Kilometerstand

Home-Assistant-Integration, die den Kilometerstand des Dienstwagens an die Avrios-Fahrer-App (Shiftmove) meldet. Sie ersetzt das Eintragen unter **Mein Fahrzeug → Kilometerstand melden**.

> Inoffiziell: Die Integration nutzt dieselbe Schnittstelle wie die Web-App `app.avrios.com/driver-dashboard`. Ändert Avrios die Web-App, kann sie ausfallen. Sie meldet dann einen Fehler und trägt keine falschen Werte ein.

## Zwei Arten zu melden

1. **Wöchentlich mit Bestätigung (so im Einsatz):** Die Automation in [`beispiele/automation_montag.yaml`](beispiele/automation_montag.yaml) läuft jeden Montag um 13:00.
   - Sie holt frische Fahrzeugdaten und schickt eine Push-Nachricht mit Avrios-Fahrzeug, zuletzt gemeldetem Stand und Datum sowie dem aktuellen Kilometerstand.
   - Erst nach Tippen auf **Melden** wird genau dieser Wert an genau dieses Fahrzeug gemeldet.
   - Sind die Werte unplausibel, gibt es eine Warnung und keinen Melden-Button: Der aktuelle Wert ist niedriger als der gemeldete, oder seit der letzten Meldung sind mehr als 5.000 km dazugekommen.
2. **Automatisch nach dem Laden:** In den Optionen der Integration einen Auslöser wählen, z. B. evcc „verbunden“. Wechselt er von „an“ auf „aus“, also beim Abstecken, läuft Folgendes ab:
   1. Die Integration drückt optional einen Button zum Aktualisieren der Fahrzeugdaten.
   2. Sie wartet bis zu 10 Minuten auf einen frischen Kilometerstand.
   3. Sie meldet den Wert an Avrios.

In allen Fällen (Automation, automatische Meldung, Button, Aktion) prüft die Integration selbst vor dem Senden:

- Ein Wert, der gleich oder niedriger als der bereits gemeldete ist, wird nicht gesendet.
- Ein Wert, der mehr als den **max. Zuwachs** (Standard 5.000 km, einstellbar in den Optionen, 0 = aus) über dem gemeldeten liegt, wird abgelehnt. Ein falscher, zu hoher Stand bei Avrios würde sonst alle korrekten Werte danach blockieren.
- Kann der aktuelle Stand bei Avrios vorher nicht abgefragt werden, wird nichts gesendet.
- Laufen mehrere Meldungen gleichzeitig, wird der Wert trotzdem nur einmal gesendet.

## Was die Integration mitbringt

| | |
|---|---|
| Sensor `Gemeldeter Kilometerstand` | aktueller Stand bei Avrios, alle 6 Stunden abgefragt; Attribut `vehicle` = Kennzeichen bei Avrios |
| Sensor `Gemeldet am` | Zeitpunkt der letzten Meldung bei Avrios |
| Sensor `Letzter Meldeversuch` | Diagnose: gemeldet / unverändert / niedriger als gemeldet / unplausibel hoch |
| Button `Kilometerstand jetzt melden` | meldet den Wert des Kilometerstand-Sensors aus den Optionen |
| Aktion `avrios.report_mileage` | `mileage` (optional, sonst Sensor aus den Optionen), `date`, `config_entry_id`; Antwort enthält `reported`, `mileage`, `previous`, `reason` |
| Ereignis `avrios_mileage_reported` | nach jeder erfolgreichen Meldung |

## Installation

1. Den Ordner `custom_components/avrios` nach `/config/custom_components/avrios` kopieren, z. B. per Samba oder Studio Code Server.
2. Home Assistant neu starten.
3. **Einstellungen → Geräte & Dienste → Integration hinzufügen → „Avrios Kilometerstand“.**

## Token holen (einmalig)

Avrios meldet sich über ein Shiftmove-Konto an, Benutzername und Passwort landen nicht in Home Assistant. Die Integration braucht nur den Refresh-Token aus dem Browser:

1. Ein **privates Browserfenster** öffnen und unter <https://app.avrios.com/driver-dashboard> anmelden.
2. Die Entwicklertools öffnen (F12), dann **Anwendung** (Chrome/Edge) bzw. **Web-Speicher** (Firefox) → **Cookies**.
3. Den Wert des Cookies **`app.rt`** kopieren. Auch `app.rt=…` wird akzeptiert.
4. Das Fenster **schließen, ohne dich abzumelden.** Abmelden macht den Token ungültig.
5. Den Wert in Home Assistant einfügen. Das Fahrzeug wird automatisch gefunden. Falls nicht: Die Adresse der Seite „Kilometerstand melden“ (`…/driver-dashboard/mileages/<ID>`) ins Feld „Fahrzeug-ID“ kopieren.

Die Integration erneuert den Token selbst und speichert den neuen. Wird er trotzdem ungültig, meldet Home Assistant „Erneut authentifizieren“. Dann die Schritte 1–5 wiederholen.

## Optionen

| Option | In meiner Installation |
|---|---|
| Kilometerstand-Sensor | `sensor.jarvis_odometer` |
| Auslöser „Laden beendet“ | leer, weil wöchentlich per Push gemeldet wird; für die automatische Meldung `binary_sensor.evcc_carport_connected` |
| Button zum Aktualisieren | `button.jarvis_force_data_update` |
| Max. Wartezeit / Mindestdauer „an“ | 10 min / 5 min |
| Max. Zuwachs seit der letzten Meldung | 5.000 km |

Als Kilometerstand-Sensor lassen sich nur Sensoren mit der Geräteklasse „Entfernung“ auswählen.

## Fahrzeugwechsel

1. Die Integration für das neue Fahrzeug neu hinzufügen.
2. In der Montags-Automation die Variablen oben anpassen: `odometer`, `refresh_button`, `data_update`, `avrios_km`, `avrios_date`.
3. Die Plausibilitätsprüfung fängt vergessene Umstellungen ab, und die Push-Nachricht zeigt das Kennzeichen bei Avrios und die Quelle des Kilometerstands.

## Erster Test ohne Risiko

Nach der Einrichtung zeigt der Sensor `Gemeldeter Kilometerstand` den Wert, der aktuell bei Avrios steht. Damit ist geprüft, dass Anmeldung und Lesen funktionieren, ohne dass etwas eingetragen wurde.

## Fehlersuche

```yaml
logger:
  logs:
    custom_components.avrios: debug
```

- **„Schutz vor automatisierten Zugriffen hat blockiert“:** Avrios hat vor der API eine AWS-Bot-Erkennung. Lässt sie Home Assistant nicht durch, kann die Integration nicht arbeiten. Sie versucht nicht, die Erkennung zu umgehen.
- **„Token abgelaufen“:** Neu verbinden, siehe oben.

## Tests

```
cd avrios-kilometerstand
pip install -r requirements-test.txt
pytest
```
