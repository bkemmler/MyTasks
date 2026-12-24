# Anforderungen tasky – Umstieg der Oberfläche auf uikit

Entwurf vom 2026-12-20, abgeleitet aus FRAMEWORK-GAPS.md (Mapping) und Konzept_TaskApp.md.
Status: ⬜ offen · 🔧 implementiert · ✅ getestet. Gilt für die neue uikit-Oberfläche; Backend,
Worker und Datenbank bleiben.

## Rahmen

- 🔧 R1 Die React-Oberfläche wird vollständig durch eine uikit-Oberfläche ersetzt; FastAPI, Worker (LLM, Mail) und DB bleiben. *(1.0.0: `frontend/` und `backend/static/` entfernt, FastAPI liefert keine Oberfläche mehr; Browser-Klicktests der Phasen 2–7 offen)*
- 🔧 R2 Die uikit-App läuft im selben Python-Prozess wie das Backend und ruft Repositories/Services direkt auf (kein HTTP-Umweg). *(Phase 1: Start im Lifespan, DB-Brücke `app.ui.run`; Start über uvicorn geprüft)*
- ✅ R3 Anmeldung über die uikit-Anmeldeseite, geprüft gegen tasky's Nutzer-DB (`users=check`); keine Selbstregistrierung. *(Name ohne Groß/Klein, Sperre/Fehlzähler wie API)*
- 🔧 R4 Mandantentrennung: Jede Abfrage und jeder Handler arbeitet nur mit Daten von `app.user` (Konzept 5.4). *(`me.`, Sprache, Aufgabenzeilen und Aufgabenaktionen getrennt, getestet; bleibt 🔧 bis alle Phasen drin sind)*
- ✅ R5 Admin-Rolle über `me.role`; Admin-Handler prüfen die Rolle serverseitig, Ausblenden allein reicht nicht. *(`app.ui.handler(..., admin=True)`)*
- ✅ R6 Deaktivierte/gelöschte Nutzer werden sofort abgewiesen: jeder Handler prüft „Nutzer aktiv“. *(`app.ui.handler`, auch gesperrte Konten)*
- ✅ R6a Sitzungen enden sofort beim Deaktivieren, Löschen und Passwort-Reset durch den Admin; nach eigenem Passwortwechsel enden alle eigenen Sitzungen. *(1.1.0, `app.logout`; alle vier Fälle mit offenem Fenster getestet)*
- 🔧 R7 Android-App nur noch im Pangolin-SSO-Modus; Test hinter Pangolin, dass die uikit-WebSocket durchkommt. *(App 1.3.0: Token-Modus und `inject.js` entfernt, alte Tokens werden gelöscht; Build in Android Studio und Test hinter Pangolin offen)*
- 🔧 R8 Sprache DE/EN pro Nutzer, dauerhaft in `User.locale`; Filter und Erfassungstext nur im Speicher (`me.`), nach Neustart Standardwerte. *(Sprache getestet; Ansicht seit 1.1.0 dauerhaft, siehe R29)*
- 🔧 R9 uikit als feste Kopie unter `backend/vendor/uikit/`, Commit-Hash in `UIKIT_VERSION`; kein npm/Node mehr. *(Kopie 8bf1c89 = uikit 0.21.0 da, install/update kopieren `vendor/`; seit 1.0.0 kein Node/npm mehr in install/update)*
- 🔧 R9a Übergang: uikit-Oberfläche auf eigenem Port parallel zur React-Oberfläche; erst nach Abnahme zeigt Pangolin auf uikit, dann `frontend/` und npm-Teil aus `install.sh` entfernen. *(Auf Wunsch ohne Abnahme in 1.0.0 umgeschaltet; Pangolin auf 5001 stellt der Nutzer um)*
- 🔧 R9b `/api/v1` bleibt, lauscht nach dem Umstieg nur auf `127.0.0.1`; FastAPI bleibt Träger von Worker und Health. *(Default `bind_host` 127.0.0.1, install schreibt es, update stellt tasks.env und Unit um; Smoke: API 200 auf 127.0.0.1:5000, `/` 404)*

- 🔧 R9c uikit lauscht auf Port 5001 (alle Interfaces, einstellbar in `Settings`); nach dem Umstieg zeigt Pangolin auf 5001. *(`TASKS_UI_HOST`, `TASKS_UI_PORT`, `TASKS_UI_ENABLED`; lokal gestartet, Pangolin offen)*
- 🔧 R9d Oberflächentexte als `@key` in uikit-`de.json`/`en.json`, übernommen aus den React-Übersetzungen. *(je Phase die Texte der Phase)*
- 🔧 R9e Tests je Phase in `backend/tests/test_ui_*.py` mit WebSocket-Testclient: Mandantentrennung (A sieht nichts von B), Admin-Aktionen für Nicht-Admins abgewiesen, deaktivierter Nutzer abgewiesen, dazu die Abläufe der Phase. Klicktest im Browser durch den Nutzer am Phasenende.

Vorgehen: Branch `uikit-ui`, ein Commit je Phase samt REQUIREMENTS-Stand. Version 0.9.0 mit Phase 1, +Minor je Phase, 1.0.0 beim Umschalten; Changelog in README-Versionszeile und Commit-Nachricht.

Umsetzungsreihenfolge: R3–R6 → R10–R25 → R30–R31 → R40 → R60–R63 → R50–R52 → R70–R72 → R7 und Umschalten.

## Erfassen

Phase 2 (0.10.0): Serverseite in `tests/test_ui_tasks.py` getestet; 🔧 heißt hier „Browser-Klicktest offen“ (Tastenkürzel, Fokus, Darstellung).

- 🔧 R10 Erfassungsfeld (mehrzeilig, max. 5000 Zeichen, Zähler, Fehlertext), Absenden mit Button und Ctrl+Enter. *(Zähler, leer/zu lang, Anlage + LLM-Job getestet)*
- 🔧 R11 Ctrl+K öffnet den Erfassungsdialog mit Fokus im Feld; Escape schließt. *(nur Browser prüfbar)*

## Aufgabenliste

- 🔧 R20 Ansichten als Reiter: Heute, Morgen, Woche, Nächste, Eingang, Zur Prüfung, Alle (wie `Tasks.tsx:23-32`). *(Ansichtsregeln getestet)*
- 🔧 R21 Filter je Nutzer: Suche, Status, Priorität, Kategorie, „ohne Datum“, „Erledigte zeigen“. *(Suche, Status, Priorität, Erledigte getestet; Kategorie nicht; Sortierung seit 1.1.0 über die Spaltenköpfe, R28)*
- 🔧 R22 Seitenweise Tabelle (Row-Provider je `app.user`) mit Titel, Priorität (Badge), eigener Spalte „Prüfen“ (⚠), Hinweis-Badges (LLM läuft, Wiederholung), Fällig, Kategorie. *(Zeilen und Mandantentrennung getestet)*
- 🔧 R23 Erledigen über Kontrollkästchen, Kontextmenü und Alt+X (nur im Aufgaben-Reiter); 8 s Rückgängig. *(Erledigen per Zeile und Auswahl, Rückgängig, Ablauf getestet; Tasten nur Browser prüfbar)*
- 🔧 R24 Priorität (auch Alt+1…4), Prüfung bestätigen, Neu verarbeiten, Löschen (mit Bestätigung) über das Kontextmenü; Toolbar mit Details, Neu verarbeiten, Löschen, Rückgängig. *(alle Aktionen getestet; fremde Aufgabe → „nicht gefunden“)*
- ✅ R25 Live-Aktualisierung, wenn der Worker eine Aufgabe ändert (Ersatz für SSE). *(Ereignis `task.updated` lädt die Tabelle neu; derzeit für alle Fenster)*

1.1.0 (uikit 0.11.0): Serverseite in `tests/test_ui_list.py` getestet; Browser-Klicktest offen.

- 🔧 R26 Klicks in der Zeile: Kontrollkästchen erledigt und öffnet wieder, Klick auf die Priorität schaltet P1→…→P4→P1, Klick auf ⚠ bestätigt die Prüfung. *(Ereignisse, Doppelklick, Auswahl bleibt getestet)*
- ✅ R27 Wieder öffnen (Kästchen oder Rückgängig) entfernt den Folgetermin einer Serie, aber nur, wenn er noch offen und unverändert ist. *(unverändert → weg, bearbeitet → bleibt getestet; Änderungen in der ersten Sekunde nach dem Anlegen gelten als unverändert)*
- 🔧 R28 Sortieren über die Spaltenköpfe Titel, Priorität, Fällig, Kategorie; Standard Fälligkeit, Eingang neueste zuerst; leere Werte immer am Ende; „Sortierung zurücksetzen“ nur bei gewählter Sortierung sichtbar. *(Reihenfolgen und Zurücksetzen getestet)*
- 🔧 R29 Ansicht, Sortierung und Spaltenbreiten bleiben je Nutzer über einen Neustart erhalten (`ui-prefs.json` neben der Datenbank, nicht im Backup), Filter nicht. *(Neustart und Trennung der Nutzer getestet; Breiten ziehen nur Browser prüfbar)*

1.2.0 (uikit 0.21.0): Browser-Klicktest offen.

- 🔧 R22a Lange Titel in der Liste laufen über bis zu zwei Zeilen. *(Vorlage geprüft; Darstellung nur Browser prüfbar)*
- 🔧 R22b Kategorien erscheinen in der Aufgabenliste in ihrer Farbe. *(Farbzuordnung je Nutzer getestet; Darstellung nur Browser prüfbar)*

## Detailansicht

Phase 3 (0.11.0): Serverseite in `tests/test_ui_tasks.py` getestet; Browser-Klicktest offen.

- 🔧 R30 Detail-Dialog (Doppelklick oder Toolbar „Details“): Titel, Fälligkeit (Datum+Uhrzeit, +1/+2/+3 Tage, Datum entfernen), ursprüngliche Fälligkeit, Wiederholung, Kategorie, Status, Priorität, „wartet auf“, Beschreibung, Notizen. *(Laden, Verschieben, Speichern nur geänderter Felder, Erledigt → Folgetermin, fremde Aufgabe/Kategorie, ungültige Werte, deaktivierter Nutzer getestet)*
- 🔧 R30a Langer Titel im Detail-Dialog gut lesbar: Titelfeld mehrzeilig (2 Zeilen), Zeilenumbrüche werden beim Speichern zu Leerzeichen; Dialog 800 px breit, Beschreibung und Notizen 5 Zeilen. *(1.0.1, Breite und Zeilen 1.1.0; Umbruch beim Speichern getestet, Darstellung im Browser offen)*
- 🔧 R31 Unteraufgaben anzeigen; Rohtext ein-/ausklappbar. *(Daten getestet; Ausklappen nur Browser prüfbar)*

## Direkte Links

- 🔧 R32 Jede Ansicht, jeder Reiter und jede offene Aufgabe hat eine eigene Adresse (`/?view=week&task=<uuid>`), auch über die Anmeldung hinweg; Zurück/Vorwärts folgen. Fremde oder unbekannte Aufgaben → „nicht gefunden“, `admin` nur für Admins. *(1.2.0; Adresse, Zurück/Vorwärts, Link über die Anmeldung, fremde Aufgabe und Admin-Reiter in `tests/test_ui_links.py` getestet; echter Browser und Android-WebView offen)*

## Kategorien

Phase 4 (0.12.0): Serverseite in `tests/test_ui_categories.py` getestet; Browser-Klicktest offen.

- 🔧 R40 Kategorien anlegen, umbenennen, löschen (mit Bestätigung); Farbe frei wählbar (seit 1.2.0, vorher feste Liste). *(Anlegen, Sortierung, doppelter Name, ungültige Farbe, Umbenennen und Umfärben, Löschen entkoppelt Aufgaben und setzt den Filter zurück, fremde Kategorie, deaktivierter Nutzer getestet)*

## Reports

Phase 6 (0.14.0): Serverseite in `tests/test_ui_reports.py` getestet; Browser-Klicktest (Farbe der Kachel, Spalten-Sichtbarkeit, Download im Browser) offen.

- 🔧 R50 Kennzahl-Kacheln, „überfällig“ rot sobald > 0. *(Werte und Variante „danger“/„neutral“ getestet)*
- 🔧 R51 Offen/Erledigt, Suche, Status, Zeitraum 7/30/90/365 Tage; Tabelle, Spalte „Erledigt“ nur in Erledigt. *(Ansichten, Suche inkl. „wartet auf“, Status, gefälschter Status, Zeitraum, Nachladen beim Tab-Öffnen, Trennung zwischen Nutzern getestet)*
- 🔧 R52 Export CSV und JSON als Download. *(Inhalt nur eigene Aufgaben, Link für anderen Nutzer gesperrt getestet)*

## Einstellungen

Phase 5 (0.13.0): Serverseite in `tests/test_ui_settings.py` getestet (Ollama und SMTP gemockt); Browser-Klicktest und echter Mail-/Ollama-Test offen.

- 🔧 R60 Profil: Anzeigename, E-Mail, Zeitzone, tägliche Zusammenfassung mit Uhrzeit. *(Speichern, E-Mail leeren, ungültige E-Mail/Zeitzone/Uhrzeit abgelehnt, deaktivierter Nutzer getestet)*
- 🔧 R61 Eigenes Passwort ändern; der Dialog weist darauf hin, dass danach alle eigenen Sitzungen enden (R6a). *(Abweichende Wiederholung, zu kurz, falsches altes Passwort zählt zur Sperre, Erfolg mit Audit getestet)*
- 🔧 R62 LLM-Konfiguration: URL, Modell (Auswahl oder Freitext), testen, speichern, löschen. *(Ungültige URL, Test fehlgeschlagen/erfolgreich, aktiv/inaktiv speichern, löschen getestet)*
- 🔧 R63 Mail-Konfiguration: SMTP-Daten, Passwort als Secret, testen, speichern, löschen. *(Ungültige Absenderadresse/Port, leeres Passwort behält das gespeicherte, Test-Email, löschen, Passwort nicht im State getestet)*

## Admin

Phase 7 (0.15.0): Serverseite in `tests/test_ui_admin.py` getestet (Ollama, SMTP und Versand gemockt); Browser-Klicktest und echter Versand offen.

- 🔧 R70 Nutzer anlegen, Admin-Recht und Aktiv umschalten, deaktivieren, endgültig löschen, Passwort zurücksetzen. *(Zu kurzes Passwort, Name doppelt ohne Groß-/Kleinschreibung, Anlegen, Umschalten, eigenes Konto gesperrt, unbekannte ID, Passwort-Reset mit Abweichung/zu kurz/Erfolg, Deaktivieren, Löschen, Nachladen beim Tab-Öffnen, Audit, Nicht-Admin und deaktivierter Admin abgewiesen getestet)*
- ✅ R70a Endgültiges Löschen entfernt auch LLM-Einstellungen, LLM-Jobs, Korrekturen und Tags des Nutzers; ein neuer Nutzer mit wiederverwendeter ID erbt nichts, auch nicht von vor 1.2.0 gelöschten Nutzern. *(1.2.0; `tests/test_phase1.py`)*
- 🔧 R71 Systeminfo: Status, Version, Laufzeit, Ollama-Erreichbarkeit. *(Version getestet; Ollama über die eigene LLM-Konfiguration des Admins: nicht konfiguriert/nicht erreichbar/erreichbar getestet)*
- 🔧 R72 Mail: Testmail senden, Zusammenfassung jetzt senden, Vorschau anzeigen. *(Ungültige Adresse, Testmail, Versand an alle außer dem Admin, Vorschau als Text getestet)*
- 🔧 R73 Zusammenfassung an alle läuft im Hintergrund mit Fortschritt; alle Admins sehen den Lauf und können abbrechen (nach der aktuellen Mail); Ergebnis „gesendet/gesamt“, Fehlergründe nur im Log; kein Fortsetzen nach Neustart. *(1.1.0; Fehler bei einem Nutzer, Abbruch getestet mit gemocktem Versand; Anzeige und echter Versand offen)*

## Betrieb

Phase 8 (1.0.0): Umstieg. Tests, ruff, Smoke-Start und `bash -n` der Skripte gelaufen; Lauf von install/update auf dem LXC, Pangolin-Umstellung und Android-Build offen.

- ✅ R80 Health-Endpunkt ohne Anmeldung. *(`tests/test_api.py::test_health`)*
- 🔧 R81 Install-/Update-Skripte und README auf die neue Oberfläche umstellen. *(Node/npm und Frontend-Build raus, API 127.0.0.1, `TASKS_UI_HOST`/`TASKS_UI_PORT` in tasks.env, Smoke prüft UI auf 5001, nginx auf 5001 mit WebSocket, update entfernt `/opt/tasks/static` und warnt bei nginx auf 5000; Syntax geprüft, Lauf auf dem LXC offen)*
