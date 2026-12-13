# Security

**English** · [Deutsch](SECURITY.de.md)

## Reporting a vulnerability

Please do not describe a vulnerability in a public issue. Open an issue that
only asks for a private contact, without details, and we will agree on a
channel.

## Security model

Wasseruhr-CV runs locally, without cloud and without an LLM. It needs no
password of its own: in the add-on, the admin page is only reachable through
the Home Assistant sidebar (ingress), which requires a Home Assistant login.
HTTP and HTTPS in the local network are off by default. Browser requests from
foreign websites are refused (origin check), images and imports are limited in
size. The container itself is hardened as follows:

| Measure | Add-on | Docker Compose |
|---|---|---|
| Service without root (UID 10001, no capabilities, no-new-privileges) | yes | yes |
| Root only at start, to hand `/data` over to the service user | yes | yes |
| AppArmor profile: writes only to `/data`, `/tmp`, `/dev/shm`, only programs of the image | yes (`apparmor.txt`) | optional |
| Read-only file system of the image | via AppArmor | yes (`read_only`) |
| Capabilities | Docker default, used only before root is given up | only CHOWN, DAC_OVERRIDE, SETUID, SETGID, KILL |
| Limits for memory, CPU, processes, log size | not configurable in Home Assistant | yes |
| Access token | from the Supervisor | Docker secret (`HA_TOKEN_FILE`) |
| No setuid programs, no pip, no remote access in the image | yes | yes |
| Base image pinned to version and digest, weekly updates and scan | yes | yes |

Updates keep all data: on the first start of 2.1 only the owners in the data
folder change. `tests/upgrade.sh` checks for every version that the previous
version's data arrive byte for byte, including data of version 1.x, and that
going back to the previous version works.

## BSI IT-Grundschutz: SYS.1.6 Containerisierung

The module SYS.1.6 "Containerisierung" of the BSI IT-Grundschutz-Kompendium,
Edition 2023, is published in German; the titles below are translated. Its
requirements address whoever plans and runs containers. The table shows what
Wasseruhr-CV fulfils as a product, what it supports and what remains with you
as the operator. Levels: B basic, S standard, H elevated protection needs.

According to the BSI's draft mapping, only a few parts of this module have a
counterpart in the new Grundschutz++ (BSI-Standard 300-1) so far; the classic
module remains usable during the transition period.

| Requirement | Level | Status | How |
|---|---|---|---|
| A1 Planning the use of containers | B | operator | The purpose is documented here: one single-purpose service, disposable container, all state in `/data`. |
| A2 Planning the management of containers | B | product | Start, stop and monitoring only through the Supervisor or Docker Compose (watchdog, healthcheck). Updates replace the container. |
| A3 Secure use of containerised IT systems | B | product | Health check in the image, isolation through non-root and AppArmor, only the ports that are needed. |
| A4 Planning the provision and distribution of images | B | product | The image is built from this repository, on the device by the Supervisor or by Compose. Release process in the README. |
| A5 Separating administration and access networks | B | partly | Add-on: only the ingress port by default, HTTP/HTTPS off. Docker: bind to `127.0.0.1` behind a reverse proxy if needed. Networks of the host are up to the operator. |
| A6 Using secure images | B | product | Docker Official Image `python`, pinned to version and digest, maintained by Docker and Debian, not deprecated (Python 3.12 has security support until 10/2028). Python packages from PyPI, pinned. Dependabot proposes updates. Debian security updates released after the base image are installed during the build. The video backend ffmpeg bundled with OpenCV is switched off (`OPENCV_VIDEOIO_PRIORITY_FFMPEG=0`), because the service only decodes still images. |
| A7 Persisting log data | B | product | Logs go to stdout/stderr and are kept on the host: Supervisor journal or the Docker log driver (Compose: rotated, 3 × 10 MB). |
| A8 Storing credentials securely | B | product | No credentials in the image (`.dockerignore`, tests). Add-on: token from the Supervisor. Docker: `HA_TOKEN_FILE` with a Docker secret. A TLS key that only root may read is copied into memory (`/dev/shm`) for the service user only. Tokens are never logged or shown. |
| A9 Suitability for container operation | S | product | Stateless apart from `/data`. Unexpected stops are harmless: the meter reading is written atomically, templates are rebuilt from the training images on start. |
| A10 Policy for images and container operation | S | operator | |
| A11 Only one service per container | S | product | One process (Uvicorn) serves all ports of the same service. |
| A12 Distributing secure images | S | partly | Trusted sources: Docker Official Images, PyPI, GitHub. OCI labels describe the image. There are no signed images, because the image is built locally from Git. The base image is protected by its digest. |
| A13 Approval of images | S | product | Every change: unit tests, add-on linter, image build for amd64 and aarch64, run under the AppArmor profile, upgrade test, vulnerability scan. A version is published only when all of it passes. |
| A14 Updating images | S | product | Dependabot: base image weekly, Python packages monthly. A new version is offered by Home Assistant and replaces the container. A weekly scan fails on fixable high or critical vulnerabilities. Exceptions need a reason and apply to one package version only (`.github/grype.yaml`). |
| A15 Limiting resources per container | S | partly | Compose: 1.5 GB memory, 2 CPUs, 256 processes, 3 × 10 MB log. Above the memory limit the kernel ends the service, Docker restarts it, the data stay consistent. The add-on cannot set limits (Home Assistant offers none). The application limits images to 10 MB and 25 megapixels, imports to 300 MB. |
| A16 Administrative remote access to containers | S | product | No SSH or other remote maintenance in the image. Administration through the runtime (`docker exec`) or the admin page in the Home Assistant sidebar. |
| A17 Running containers without privileges | S | product | Service as UID 10001 without capabilities and with no-new-privileges, no setuid programs, no privileged options. Root only at start to hand over `/data`. If a step of giving up root fails, the service keeps running as root and logs it, so that the hardening never stops the service. A rootless container runtime is up to the operator. |
| A18 Accounts of application services | S | product | The service account has no rights on the host. Only `/data` is writable for it. |
| A19 Mounting data storage into containers | S | product | Add-on: `/data` (read/write) and `/ssl` (read-only). Compose: `./data` only. The service account owns `/data`, new files are created with 640/750. |
| A20 Protecting configuration data | S | product | `config.yaml`, `docker-compose.yml` and `apparmor.txt` are versioned in Git. Keep your own changes versioned too, without secrets. |
| A21 Extended security policies | H | partly | Add-on: AppArmor (mandatory access control) restricts file writes, programs, capabilities and network families. The Supervisor runs add-ons without seccomp, so system calls are not filtered there. Compose uses Docker's default seccomp profile and can load the AppArmor profile. Packet filters on the host are up to the operator. |
| A22 Preparing for investigations | H | operator | `docker export` or `docker commit` keep the state. Home Assistant backups contain `/data`. |
| A23 Immutability of containers | H | product | Compose: read-only file system. Add-on: AppArmor allows writing only to `/data`, `/tmp` and `/dev/shm`. |
| A24 Host-based intrusion detection | H | operator | AppArmor denials appear in the kernel log. |
| A25 High availability of containerised applications | H | operator | One instance by design: one camera, one meter. |
| A26 Further isolation and encapsulation of containers | H | operator | E.g. a dedicated host such as Home Assistant Green, or a virtual machine. |

## Open points

- **Signed images (A12):** publishing prebuilt images signed with Cosign would
  also shorten installation and updates. Today the Supervisor builds the image
  on the device.
- **seccomp in the add-on (A21):** the Supervisor disables seccomp for all
  add-ons. This is outside the add-on's control.
- **Resource limits in the add-on (A15):** Home Assistant offers no setting for
  them.
- **ffmpeg in the OpenCV wheel:** `opencv-python-headless` 5.1.0.95 bundles
  ffmpeg 9.0.2 with known vulnerabilities. The service cannot reach it (see A6),
  and the scan accepts exactly this version. A newer wheel replaces it.
