# Sicherheit

[English](SECURITY.md) · **Deutsch**

## Schwachstellen melden

Bitte keine Schwachstelle in einem öffentlichen Issue beschreiben. Lege ein
Issue an, das nur um einen privaten Kontakt bittet, ohne Details. Wir
vereinbaren dann einen Weg.

## Sicherheitsmodell

Wasseruhr-CV läuft lokal, ohne Cloud und ohne LLM. Es braucht kein eigenes
Passwort: Im Add-on ist die Verwaltung nur über die Seitenleiste von Home
Assistant erreichbar (Ingress), also nur mit Anmeldung bei Home Assistant. HTTP
und HTTPS im Heimnetz sind standardmäßig aus. Anfragen fremder Webseiten im
Browser werden abgewiesen (Ursprungsprüfung), Bilder und Importe sind in der
Größe begrenzt. Der Container selbst ist so gehärtet:

| Maßnahme | Add-on | Docker Compose |
|---|---|---|
| Dienst ohne Root (UID 10001, keine Capabilities, no-new-privileges) | ja | ja |
| Root nur beim Start, um `/data` an den Dienstbenutzer zu übergeben | ja | ja |
| AppArmor-Profil: schreibt nur nach `/data`, `/tmp`, `/dev/shm`, nur Programme des Images | ja (`apparmor.txt`) | optional |
| Schreibgeschütztes Dateisystem des Images | über AppArmor | ja (`read_only`) |
| Capabilities | Docker-Standard, nur vor der Abgabe von root genutzt | nur CHOWN, DAC_OVERRIDE, SETUID, SETGID, KILL |
| Grenzen für Speicher, CPU, Prozesse, Protokollgröße | in Home Assistant nicht einstellbar | ja |
| Zugriffstoken | vom Supervisor | Docker-Secret (`HA_TOKEN_FILE`) |
| Keine setuid-Programme, kein pip, kein Fernzugang im Image | ja | ja |
| Basis-Image auf Version und Digest festgelegt, wöchentliche Updates und Scans | ja | ja |

Updates erhalten alle Daten: Beim ersten Start von 2.1 ändern sich im
Datenordner nur die Eigentümer. `tests/upgrade.sh` prüft für jede Version, dass
die Daten der Vorversion Byte für Byte ankommen, auch Daten von Version 1.x,
und dass der Weg zurück zur Vorversion funktioniert.

## BSI-IT-Grundschutz: SYS.1.6 Containerisierung

Grundlage ist der Baustein SYS.1.6 Containerisierung des
IT-Grundschutz-Kompendiums, Edition 2023. Seine Anforderungen richten sich an
alle, die Container planen und betreiben. Die Tabelle zeigt, was Wasseruhr-CV
als Produkt erfüllt, was es unterstützt und was bei dir als Betreiber bleibt.
Stufen: B Basis, S Standard, H erhöhter Schutzbedarf.

Laut dem Entwurf der BSI-Zuordnung haben bisher nur wenige Teile dieses
Bausteins eine Entsprechung im neuen Grundschutz++ (BSI-Standard 300-1). Der
klassische Baustein bleibt in der Übergangszeit anwendbar.

| Anforderung | Stufe | Stand | Umsetzung |
|---|---|---|---|
| A1 Planung des Container-Einsatzes | B | Betreiber | Der Zweck ist hier dokumentiert: ein einzelner Dienst, Wegwerf-Container, aller Zustand in `/data`. |
| A2 Planung der Verwaltung von Containern | B | Produkt | Start, Stopp und Überwachung nur über den Supervisor oder Docker Compose (Watchdog, Healthcheck). Updates ersetzen den Container. |
| A3 Sicherer Einsatz containerisierter IT-Systeme | B | Produkt | Health Check im Image, Isolation durch Betrieb ohne Root und AppArmor, nur die nötigen Ports. |
| A4 Planung der Bereitstellung und Verteilung von Images | B | Produkt | Das Image entsteht aus diesem Repository, auf dem Gerät durch den Supervisor oder durch Compose. Ablauf einer neuen Version im README. |
| A5 Separierung der Administrations- und Zugangsnetze bei Containern | B | teilweise | Add-on: standardmäßig nur der Ingress-Port, HTTP/HTTPS aus. Docker: bei Bedarf nur an `127.0.0.1` hinter einem Reverse Proxy. Die Netze des Hosts liegen beim Betreiber. |
| A6 Verwendung sicherer Images | B | Produkt | Docker Official Image `python`, auf Version und Digest festgelegt, gepflegt von Docker und Debian, nicht abgekündigt (Python 3.12 erhält Sicherheitsupdates bis 10/2028). Python-Pakete von PyPI, mit fester Version. Dependabot schlägt Updates vor. Sicherheitsupdates von Debian, die nach dem Basis-Image erschienen sind, werden beim Bauen installiert. Das mit OpenCV gelieferte Video-Backend ffmpeg ist abgeschaltet (`OPENCV_VIDEOIO_PRIORITY_FFMPEG=0`), weil der Dienst nur Einzelbilder dekodiert. |
| A7 Persistenz von Protokollierungsdaten der Container | B | Produkt | Protokolle gehen nach stdout/stderr und bleiben auf dem Host: Journal des Supervisors oder Log-Treiber von Docker (Compose: rotiert, 3 × 10 MB). |
| A8 Sichere Speicherung von Zugangsdaten bei Containern | B | Produkt | Keine Zugangsdaten im Image (`.dockerignore`, Tests). Add-on: Token vom Supervisor. Docker: `HA_TOKEN_FILE` mit einem Docker-Secret. Ein TLS-Schlüssel, den nur root lesen darf, wird nur für den Dienstbenutzer in den Arbeitsspeicher kopiert (`/dev/shm`). Tokens erscheinen nie im Protokoll oder in der Verwaltung. |
| A9 Eignung für Container-Betrieb | S | Produkt | Zustandslos bis auf `/data`. Unerwartete Abbrüche schaden nicht: Der Zählerstand wird atomar geschrieben, die Vorlagen entstehen beim Start neu aus den Lernbildern. |
| A10 Richtlinie für Images und Container-Betrieb | S | Betreiber | |
| A11 Nur ein Dienst pro Container | S | Produkt | Ein Prozess (Uvicorn) bedient alle Ports desselben Dienstes. |
| A12 Verteilung sicherer Images | S | teilweise | Vertrauenswürdige Quellen: Docker Official Images, PyPI, GitHub. OCI-Labels beschreiben das Image. Signierte Images gibt es nicht, weil das Image lokal aus Git gebaut wird. Das Basis-Image ist über seinen Digest geschützt. |
| A13 Freigabe von Images | S | Produkt | Jede Änderung: Unit-Tests, Add-on-Linter, Image-Build für amd64 und aarch64, Lauf unter dem AppArmor-Profil, Upgrade-Test, Schwachstellen-Scan. Eine Version erscheint erst, wenn alles besteht. |
| A14 Aktualisierung von Images | S | Produkt | Dependabot: Basis-Image wöchentlich, Python-Pakete monatlich. Eine neue Version bietet Home Assistant an, sie ersetzt den Container. Ein wöchentlicher Scan schlägt bei behebbaren hohen oder kritischen Schwachstellen fehl. Ausnahmen brauchen eine Begründung und gelten nur für eine Paketversion (`.github/grype.yaml`). |
| A15 Limitierung der Ressourcen pro Container | S | teilweise | Compose: 1,5 GB Speicher, 2 CPUs, 256 Prozesse, 3 × 10 MB Protokoll. Über der Speichergrenze beendet der Kernel den Dienst, Docker startet ihn neu, die Daten bleiben stimmig. Im Add-on gibt es keine Grenzen (Home Assistant bietet keine an). Die Anwendung begrenzt Bilder auf 10 MB und 25 Megapixel, Importe auf 300 MB. |
| A16 Administrativer Fernzugriff auf Container | S | Produkt | Kein SSH und keine andere Fernwartung im Image. Verwaltung über die Laufzeitumgebung (`docker exec`) oder die Verwaltungsseite in der Seitenleiste von Home Assistant. |
| A17 Ausführung von Containern ohne Privilegien | S | Produkt | Dienst als UID 10001 ohne Capabilities und mit no-new-privileges, keine setuid-Programme, keine privilegierten Optionen. Root nur beim Start, um `/data` zu übergeben. Scheitert ein Schritt der Abgabe, läuft der Dienst als root weiter und meldet das, damit die Härtung den Dienst nie stoppt. Eine Container-Laufzeit ohne Root liegt beim Betreiber. |
| A18 Accounts der Anwendungsdienste | S | Produkt | Das Dienstkonto hat keine Rechte auf dem Host. Schreiben darf es nur in `/data`. |
| A19 Einbinden von Datenspeichern in Container | S | Produkt | Add-on: `/data` (lesen/schreiben) und `/ssl` (nur lesen). Compose: nur `./data`. `/data` gehört dem Dienstkonto, neue Dateien entstehen mit 640/750. |
| A20 Absicherung von Konfigurationsdaten | S | Produkt | `config.yaml`, `docker-compose.yml` und `apparmor.txt` sind in Git versioniert. Eigene Änderungen ebenfalls versionieren, ohne Geheimnisse. |
| A21 Erweiterte Sicherheitsrichtlinien | H | teilweise | Add-on: AppArmor (Mandatory Access Control) begrenzt Schreibzugriffe, Programme, Capabilities und Netzfamilien. Der Supervisor startet Add-ons ohne seccomp, Systemaufrufe werden dort also nicht gefiltert. Compose nutzt das seccomp-Standardprofil von Docker und kann das AppArmor-Profil laden. Paketfilter auf dem Host liegen beim Betreiber. |
| A22 Vorsorge für Untersuchungen | H | Betreiber | `docker export` oder `docker commit` sichern den Zustand. Sicherungen von Home Assistant enthalten `/data`. |
| A23 Unveränderlichkeit der Container | H | Produkt | Compose: schreibgeschütztes Dateisystem. Add-on: AppArmor erlaubt Schreiben nur nach `/data`, `/tmp` und `/dev/shm`. |
| A24 Hostbasierte Angriffserkennung | H | Betreiber | Verweigerungen von AppArmor stehen im Kernel-Protokoll. |
| A25 Hochverfügbarkeit von containerisierten Anwendungen | H | Betreiber | Bewusst eine Instanz: eine Kamera, eine Uhr. |
| A26 Weitergehende Isolation und Kapselung von Containern | H | Betreiber | Z. B. ein eigener Host wie der Home Assistant Green oder eine virtuelle Maschine. |

## Offene Punkte

- **Signierte Images (A12):** Fertige, mit Cosign signierte Images würden auch
  Installation und Updates verkürzen. Heute baut der Supervisor das Image auf
  dem Gerät.
- **seccomp im Add-on (A21):** Der Supervisor schaltet seccomp für alle Add-ons
  ab. Das liegt außerhalb des Add-ons.
- **Ressourcengrenzen im Add-on (A15):** Home Assistant bietet dafür keine
  Einstellung.
- **ffmpeg im OpenCV-Wheel:** `opencv-python-headless` 5.1.0.95 bringt ffmpeg
  9.0.2 mit bekannten Schwachstellen mit. Der Dienst kann es nicht erreichen
  (siehe A6), und der Scan akzeptiert genau diese Version. Ein neueres Wheel
  ersetzt es.
