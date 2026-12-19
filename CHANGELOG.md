# Änderungen

## 0.1.4

- Automatische Abrufe ausschließlich täglich um 13:00 Uhr; keine AGES-Abfrage beim Start und keine kurzfristigen Wiederholungen bei Ausfällen.
- Letzte erfolgreiche Messdaten bleiben bei Ausfällen sichtbar und werden nach einem Neustart wiederhergestellt. `data_stale` und `last_successful_update` kennzeichnen ihren Abrufstand.
- Vorhandene Messdaten älterer Versionen werden einmalig aus der Recorder-Historie übernommen, soweit dort vollständige Daten erhalten sind.

## 0.1.3

- Täglicher gemeinsamer Abruf um 13:00 Uhr in der Home-Assistant-Zeitzone, einschließlich Sommer- und Winterzeit.
- Sofortiger Abruf beim Start und manuelle Aktualisierungen bleiben erhalten; sie verschieben den täglichen Termin nicht.

## 0.1.2

- Die aktuelle Trendwoche stammt aus der offiziellen AGES-Trendtabelle. Eine veraltete historische Datumsauswahl blockiert neue Messungen nicht mehr.
- Regression für eine veraltete Datumsauswahl bei neuen Proben sowie widersprüchliche und unvollständige Trendtabellen.

## 0.1.1

- Reguläre SockJS-Sitzungskennungen, Cache-Buster und Sequenzbestätigungen für aufeinanderfolgende Abrufe mit derselben Home-Assistant-HTTP-Sitzung.

## 0.1.0

- SARS-CoV-2-Abwassermonitoring aller von AGES verfügbaren österreichischen Kläranlagen.
- Vier Sensoren pro Anlage: Viruslast, tatsächliches Probedatum, offizieller Trend und Messstatus.
- Täglicher gemeinsamer Abruf, UI-Einrichtung und automatische Aufnahme neuer Anlagen.
- NG/BG-Kennzeichnungen, fehlende aktuelle Proben und Abruffehler werden getrennt behandelt.
- HACS-/Marketplace-kompatible Struktur, deutsches und englisches UI, lokales Integrationsicon.
- Regressionstests für Datenqualität und Zuordnung mehrerer Proben innerhalb einer Woche.
