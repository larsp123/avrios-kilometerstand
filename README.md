# Avrios Kilometerstand

Home-Assistant-Integration, die den Kilometerstand des Dienstwagens an die Avrios-Fahrer-App (Shiftmove) meldet. Sie ersetzt das Eintragen unter **Mein Fahrzeug → Kilometerstand melden**.

> Inoffiziell: Die Integration nutzt dieselbe Schnittstelle wie die Web-App `app.avrios.com/driver-dashboard`. Ändert Avrios die Web-App, kann sie ausfallen. Sie meldet dann einen Fehler und trägt keine falschen Werte ein. Vor dem Einsatz am besten mit dem Fuhrpark klären, ob automatische Meldungen in Ordnung sind.

## Wofür

- Den Kilometerstand nicht mehr vergessen: wöchentlich per Push-Nachricht mit Bestätigung, oder ganz automatisch nach dem Laden.
- Sehen, welcher Stand bei Avrios hinterlegt ist und wann zuletzt gemeldet wurde, z. B. auf dem Dashboard.
- Eigene Automationen bauen, die auf eine erfolgreiche Meldung reagieren.

## Voraussetzungen

- Ein Dienstwagen, der dir in Avrios zugeordnet ist, und Zugang zum Fahrer-Dashboard unter <https://app.avrios.com/driver-dashboard>. Getestet mit Konten, die sich über Shiftmove anmelden.
- Für die Meldung aus Home Assistant heraus: ein Sensor mit dem Kilometerstand des Autos, Geräteklasse „Entfernung“. Getestet mit der Tesla-Integration (`sensor.<auto>_odometer`); andere Fahrzeug-Integrationen mit Kilometerstand-Sensor funktionieren genauso.
- Für die automatische Meldung nach dem Laden zusätzlich ein Binärsensor, der beim Laden bzw. Einstecken „an“ ist, z. B. evcc „verbunden“.
- Home Assistant 2025.8 oder neuer.

Ohne Kilometerstand-Sensor lässt sich die Integration trotzdem nutzen: Die Sensoren zeigen den Stand bei Avrios, gemeldet wird dann mit der Aktion und einem eingegebenen Wert.

## Wie gemeldet wird

1. **Wöchentlich mit Bestätigung (empfohlen):** Die Automation in [`beispiele/automation_montag.yaml`](beispiele/automation_montag.yaml) läuft jeden Montag um 13:00.
   - Sie holt frische Fahrzeugdaten und schickt eine Push-Nachricht mit Avrios-Fahrzeug, zuletzt gemeldetem Stand und Datum sowie dem aktuellen Kilometerstand.
   - Erst nach Tippen auf **Melden** wird genau dieser Wert an genau dieses Fahrzeug gemeldet.
   - Sind die Werte unplausibel, gibt es eine Warnung und keinen Melden-Button: Der aktuelle Wert ist niedriger als der gemeldete, oder seit der letzten Meldung sind mehr als 5.000 km dazugekommen.
   - Vor dem Einsatz die Variablen oben (Sensoren, Button, Avrios-Sensoren) und `notify.mobile_app_…` an die eigene Installation anpassen.
2. **Automatisch nach dem Laden:** In den Optionen der Integration einen Auslöser wählen. Wechselt er von „an“ auf „aus“, also beim Abstecken, läuft Folgendes ab:
   1. Die Integration drückt optional einen Button zum Aktualisieren der Fahrzeugdaten.
   2. Sie wartet bis zur eingestellten Zeit auf einen frischen Kilometerstand.
   3. Sie meldet den Wert an Avrios. Schlägt das fehl, erscheint eine Benachrichtigung in Home Assistant.
3. **Von Hand:** Button `Kilometerstand jetzt melden` oder Aktion `avrios.report_mileage`.

In allen Fällen prüft die Integration selbst vor dem Senden:

- Ein Wert, der gleich oder niedriger als der bereits gemeldete ist, wird nicht gesendet.
- Ein Wert, der mehr als den **max. Zuwachs** (Standard 5.000 km, einstellbar in den Optionen, 0 = aus) über dem gemeldeten liegt, wird abgelehnt. Ein falscher, zu hoher Stand bei Avrios würde sonst alle korrekten Werte danach blockieren.
- Kann der aktuelle Stand bei Avrios vorher nicht abgefragt werden, wird nichts gesendet.
- Laufen mehrere Meldungen gleichzeitig, wird der Wert trotzdem nur einmal gesendet.

## Was die Integration mitbringt

Pro Fahrzeug entsteht ein Gerät „Avrios <Fahrzeug>“ mit:

| | |
|---|---|
| Sensor `Gemeldeter Kilometerstand` | aktueller Stand bei Avrios; Attribut `vehicle` = Kennzeichen bei Avrios |
| Sensor `Gemeldet am` | Zeitpunkt der letzten Meldung bei Avrios |
| Sensor `Letzter Meldeversuch` | Diagnose: gemeldet / unverändert / niedriger als gemeldet / unplausibel hoch; Attribute `mileage`, `previous`, `time` |
| Button `Kilometerstand jetzt melden` | meldet den Wert des Kilometerstand-Sensors aus den Optionen |
| Aktion `avrios.report_mileage` | `mileage` (optional, sonst Sensor aus den Optionen), `date` (optional, Standard jetzt), `config_entry_id` (nur bei mehreren Fahrzeugen nötig); Antwort enthält `reported`, `mileage`, `previous`, `reason` |
| Ereignis `avrios_mileage_reported` | nach jeder erfolgreichen Meldung, mit `config_entry_id`, `mileage`, `previous`, `source` (`auto`, `button`, `service`) |

## Datenaktualisierung

- Der Stand bei Avrios wird **alle 6 Stunden** abgefragt und zusätzlich **direkt vor jeder Meldung**, damit immer gegen den aktuellen Wert verglichen wird.
- Sofort aktualisieren: Aktion `homeassistant.update_entity` auf den Sensor `Gemeldeter Kilometerstand`.
- Der Kilometerstand des Autos kommt aus dessen eigener Integration. Wie aktuell er ist, hängt von ihr ab; deshalb lässt sich ein Button zum Aktualisieren der Fahrzeugdaten hinterlegen.
- Ist Avrios nicht erreichbar, werden die Sensoren „nicht verfügbar“, bis die nächste Abfrage klappt.

## Installation

1. Den Ordner `custom_components/avrios` nach `/config/custom_components/avrios` kopieren, z. B. per Samba oder Studio Code Server.
2. Home Assistant neu starten.
3. **Einstellungen → Geräte & Dienste → Integration hinzufügen → „Avrios Kilometerstand“.**

### Token holen

Avrios meldet sich über ein Shiftmove-Konto an. Benutzername und Passwort landen nicht in Home Assistant, die Integration braucht nur den Refresh-Token aus dem Browser:

1. Ein **privates Browserfenster** öffnen und unter <https://app.avrios.com/driver-dashboard> anmelden.
2. Die Entwicklertools öffnen (F12), dann **Anwendung** (Chrome/Edge) bzw. **Web-Speicher** (Firefox) → **Cookies**.
3. Den Wert des Cookies **`app.rt`** kopieren. Auch `app.rt=…` wird akzeptiert.
4. Das Fenster **schließen, ohne dich abzumelden.** Abmelden macht den Token ungültig.

### Felder bei der Einrichtung

| Feld | Bedeutung |
|---|---|
| Refresh-Token (Cookie app.rt) | der kopierte Wert aus den Schritten oben |
| Fahrzeug-ID (optional) | nur nötig, wenn das Fahrzeug nicht automatisch gefunden wird: die Adresse der Seite „Kilometerstand melden“ (`…/driver-dashboard/mileages/<ID>`) oder nur die ID |

Sind dir mehrere Fahrzeuge zugeordnet, fragt die Einrichtung, welches gemeint ist. Für jedes weitere Fahrzeug die Integration erneut hinzufügen.

**Erster Test ohne Risiko:** Nach der Einrichtung zeigt der Sensor `Gemeldeter Kilometerstand` den Wert, der aktuell bei Avrios steht. Damit ist geprüft, dass Anmeldung und Lesen funktionieren, ohne dass etwas eingetragen wurde.

## Optionen

Unter **Einstellungen → Geräte & Dienste → Avrios Kilometerstand → Konfigurieren**:

| Option | Bedeutung | Standard |
|---|---|---|
| Kilometerstand-Sensor | Quelle für Button, Aktion ohne Wert und automatische Meldung. Nur Sensoren mit Geräteklasse „Entfernung“; Meilen werden umgerechnet. | leer |
| Auslöser „Laden beendet“ | Binärsensor; der Wechsel von „an“ auf „aus“ löst die automatische Meldung aus. Leer = nur manuell melden. | leer |
| Button zum Aktualisieren der Fahrzeugdaten | wird beim Ladeende gedrückt, damit das Auto einen frischen Kilometerstand liefert | leer |
| Max. Wartezeit auf aktuellen Kilometerstand | so lange wird nach dem Ladeende auf einen neuen Wert gewartet, danach wird der letzte gültige gemeldet | 10 min |
| Mindestdauer „an“ vor dem Melden | kürzere Zustände (Wackelkontakt, kurz eingesteckt) lösen nichts aus | 5 min |
| Max. Zuwachs seit der letzten Meldung | höhere Werte werden abgelehnt, 0 schaltet die Prüfung ab | 5.000 km |

Den Token tauschen, ohne die Integration zu entfernen: im Menü (⋮) der Integration **Neu konfigurieren**.

## Beispiele

Die komplette Montags-Automation mit Bestätigung per Push steht in [`beispiele/automation_montag.yaml`](beispiele/automation_montag.yaml).

Benachrichtigung nach jeder automatischen Meldung:

```yaml
triggers:
  - trigger: event
    event_type: avrios_mileage_reported
    event_data:
      source: auto
actions:
  - action: notify.mobile_app_dein_handy
    data:
      title: Avrios
      message: "{{ trigger.event.data.mileage }} km gemeldet (vorher {{ trigger.event.data.previous | int(0) }} km)."
```

Erinnerung, wenn seit 14 Tagen nichts gemeldet wurde (Entitäts-ID anpassen):

```yaml
triggers:
  - trigger: time
    at: "18:00:00"
conditions:
  - condition: template
    value_template: >
      {{ now() - states('sensor.avrios_tesla_model_y_gemeldet_am') | as_datetime(now()) > timedelta(days=14) }}
actions:
  - action: notify.mobile_app_dein_handy
    data:
      message: Seit zwei Wochen kein Kilometerstand an Avrios gemeldet.
```

## Bekannte Einschränkungen

- **Inoffizielle Schnittstelle:** Ändert Avrios die Web-App, kann die Integration ausfallen, bis sie angepasst ist.
- **Bot-Schutz:** Vor der API sitzt eine AWS-Bot-Erkennung. Blockiert sie Home Assistant, kann die Integration nicht arbeiten. Sie versucht nicht, die Erkennung zu umgehen.
- **Token aus dem Browser:** Eine Anmeldung mit Benutzername und Passwort gibt es nicht. Wer sich im Browser mit derselben Sitzung abmeldet, macht den Token ungültig.
- **Nur Kilometerstand:** Gedacht für Fahrzeuge, bei denen Avrios Kilometer erfasst. Fahrtenbuch-Funktionen gibt es nicht. Gemeldet wird in ganzen Kilometern, mindestens 15 km (wie im Web-Formular).
- **Keine Korrektur:** Ein zu hoch gemeldeter Wert lässt sich nur in Avrios bzw. über den Fuhrpark korrigieren. Dafür gibt es die Prüfung auf den max. Zuwachs.
- **Fahrzeugwechsel:** Ein neues Fahrzeug wird nicht automatisch erkannt. Die Integration dafür neu hinzufügen und das alte Gerät samt Integrationseintrag löschen.

## Fehlersuche

- **„Schutz vor automatisierten Zugriffen hat blockiert“:** siehe Bot-Schutz oben. Meist hilft nur abwarten; bleibt es dabei, funktioniert die Integration von diesem Anschluss aus nicht.
- **„Token abgelaufen“ / „Erneut authentifizieren“:** Einen neuen Token holen (siehe oben) und unter **Einstellungen** bei der Meldung „Erneut authentifizieren“ bzw. unter **Neu konfigurieren** eintragen.
- **„… liegt mehr als … km über dem gemeldeten Stand“:** Prüfen, ob der richtige Kilometerstand-Sensor gewählt ist und ob er in km liefert. Bei echten Langstrecken die Grenze in den Optionen anheben.
- **„… liefert gerade keinen gültigen Kilometerstand“:** Das Auto schläft oder seine Integration ist nicht verfügbar. Einen Button zum Aktualisieren hinterlegen oder die Wartezeit erhöhen.
- **Sensoren „nicht verfügbar“:** Avrios ist nicht erreichbar; die Integration versucht es beim nächsten Intervall erneut.
- **Diagnosedaten:** Im Gerät „Avrios …“ unter ⋮ → **Diagnose herunterladen**. Token, Kennzeichen und Fahrzeugname sind darin geschwärzt, von der Avrios-Antwort stehen nur Feldnamen und Typen drin. Die Datei kann man also weitergeben.
- **Ausführliches Log:**

  ```yaml
  logger:
    logs:
      custom_components.avrios: debug
  ```

## Fahrzeugwechsel

1. Die Integration für das neue Fahrzeug neu hinzufügen.
2. In der Montags-Automation die Variablen oben anpassen: `odometer`, `refresh_button`, `data_update`, `avrios_km`, `avrios_date`.
3. Den Eintrag des alten Fahrzeugs löschen.

Die Plausibilitätsprüfung fängt vergessene Umstellungen ab, und die Push-Nachricht zeigt das Kennzeichen bei Avrios und die Quelle des Kilometerstands.

## Entfernen

1. **Einstellungen → Geräte & Dienste → Avrios Kilometerstand** → ⋮ beim Fahrzeug → **Löschen**.
2. Automationen, die `avrios.report_mileage` oder die Avrios-Sensoren nutzen, löschen oder anpassen.
3. Optional den Ordner `/config/custom_components/avrios` löschen und Home Assistant neu starten.

Mit dem Eintrag löscht Home Assistant auch den gespeicherten Token und nutzt ihn nicht mehr. Bei Avrios läuft er danach von selbst ab.

## Tests

```
cd avrios-kilometerstand
pip install -r requirements-test.txt
pytest
mypy --strict --follow-imports=silent --ignore-missing-imports -p custom_components.avrios
```

Der Stand der Home-Assistant-Qualitätsregeln steht in [`custom_components/avrios/quality_scale.yaml`](custom_components/avrios/quality_scale.yaml).
