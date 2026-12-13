"""Container hardening along BSI IT-Grundschutz SYS.1.6 (see SECURITY.md).

The behaviour with real root privileges (hand-over of /data, dropping root,
AppArmor) is tested by the CI in the image and by tests/upgrade.sh; here the
logic and the configuration files are checked."""

import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

import start
from app import privileges
from app.config import Config, ConfigError
from app.privileges import User

ROOT = Path(__file__).parent.parent
ADDON = ROOT / "wasseruhr_cv"
DOCKERFILE = (ADDON / "Dockerfile").read_text()
COMPOSE = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]["wasseruhr-cv"]
APPARMOR = (ADDON / "apparmor.txt").read_text()
ME = User(os.getuid(), os.getgid())


# ---- Hand-over of the data folder ------------------------------------------------

@pytest.fixture
def chowns(monkeypatch):
    """Records chown calls instead of executing them (the tests do not run as root)."""
    calls = []
    monkeypatch.setattr(privileges.os, "chown", lambda path, uid, gid, **kw: calls.append((str(path), uid, gid, kw)))
    return calls


def test_hand_over_changes_owners_but_never_contents(tmp_path, chowns):
    (tmp_path / "images").mkdir()
    image = tmp_path / "images" / "20261109T172251000000Z_506.388.jpg"
    image.write_bytes(b"jpeg")
    (tmp_path / "meter_reading.json").write_text('{"value": 506.388}')
    other = User(ME.uid + 1, ME.gid + 1)
    assert privileges.hand_over(tmp_path, other) == 4  # folder, images/, image, meter_reading.json
    assert {c[0] for c in chowns} == {str(tmp_path), str(tmp_path / "images"), str(image), str(tmp_path / "meter_reading.json")}
    assert all(c[1:3] == (other.uid, other.gid) and c[3] == {"follow_symlinks": False} for c in chowns)
    assert image.read_bytes() == b"jpeg"


def test_hand_over_leaves_the_supervisor_file_and_follows_no_links(tmp_path, chowns):
    outside = tmp_path / "outside"
    (outside / "secret").mkdir(parents=True)
    data = tmp_path / "data"
    (data / "images").mkdir(parents=True)
    (data / "options.json").write_text("{}")  # Supervisor, top level only
    (data / "images" / "options.json").write_text("{}")  # an ordinary file further down
    (data / "link").symlink_to(outside)
    privileges.hand_over(data, User(ME.uid + 1, ME.gid))
    paths = {c[0] for c in chowns}
    assert str(data / "options.json") not in paths
    assert str(data / "images" / "options.json") in paths
    assert str(data / "link") in paths  # the link itself, with follow_symlinks=False
    assert not any(p.startswith(str(outside)) or p.startswith(str(data / "link") + os.sep) for p in paths)


def test_hand_over_without_changes_touches_nothing(tmp_path, chowns):
    (tmp_path / "images").mkdir()
    assert privileges.hand_over(tmp_path, ME) == 0 and chowns == []


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read every folder")
def test_hand_over_reports_unreadable_folders(tmp_path, chowns):
    locked = tmp_path / "locked"
    locked.mkdir()
    (locked / "file").write_text("x")
    locked.chmod(0)
    try:
        with pytest.raises(OSError):
            privileges.hand_over(tmp_path, User(ME.uid + 1, ME.gid))
    finally:
        locked.chmod(0o700)


def _as_root(monkeypatch):
    import pwd

    monkeypatch.setattr(privileges.os, "geteuid", lambda: 0)
    service = pwd.struct_passwd(("wasseruhr", "x", 10001, 10001, "", "/nonexistent", "/usr/sbin/nologin"))
    monkeypatch.setattr(pwd, "getpwnam", lambda name: service)


def test_target_user(tmp_path, monkeypatch):
    assert privileges.target_user(tmp_path) is None or os.geteuid() == 0  # not root: nothing to do
    _as_root(monkeypatch)
    assert privileges.target_user(tmp_path / "new") == User(10001, 10001)  # folder still missing
    assert privileges.target_user(tmp_path) == ME  # folder of a host user keeps its owner

    real_stat = os.stat

    def owned_by(uid, gid):
        def fake(path, *args, **kwargs):
            st = real_stat(path, *args, **kwargs)
            return os.stat_result((st.st_mode, st.st_ino, st.st_dev, st.st_nlink, uid, gid, *st[6:]))
        return fake

    monkeypatch.setattr(privileges.os, "stat", owned_by(0, 0))
    assert privileges.target_user(tmp_path) == User(10001, 10001)  # created by Docker/Supervisor for root
    monkeypatch.setattr(privileges.os, "stat", owned_by(1000, 0))
    assert privileges.target_user(tmp_path) == User(1000, 10001)  # never the group root


def test_private_copy_is_readable_for_the_user_only(tmp_path):
    key = tmp_path / "privkey.pem"
    key.write_text("KEY")
    copies = privileges.private_copy({"key.pem": key}, ME)
    try:
        assert copies["key.pem"].read_text() == "KEY"
        assert stat.S_IMODE(copies["key.pem"].stat().st_mode) == 0o600
        assert stat.S_IMODE(copies["key.pem"].parent.stat().st_mode) == 0o700
    finally:
        copies["key.pem"].unlink()
        copies["key.pem"].parent.rmdir()


def test_drop_gives_up_root_for_good(monkeypatch):
    calls = []
    ids = {"uid": 0, "gid": 0}
    monkeypatch.setattr(privileges.os, "setgroups", lambda groups: calls.append(("setgroups", groups)))

    def setgid(gid):
        calls.append(("setgid", gid))
        ids["gid"] = gid

    def setuid(uid):
        if ids["uid"] != 0 and uid == 0:
            raise PermissionError
        calls.append(("setuid", uid))
        ids["uid"] = uid

    monkeypatch.setattr(privileges.os, "setgid", setgid)
    monkeypatch.setattr(privileges.os, "setuid", setuid)
    for name, key in (("getuid", "uid"), ("geteuid", "uid"), ("getgid", "gid"), ("getegid", "gid")):
        monkeypatch.setattr(privileges.os, name, lambda key=key: ids[key])
    monkeypatch.setattr(privileges.os, "umask", lambda mask: calls.append(("umask", mask)))
    monkeypatch.setattr(privileges, "no_new_privileges", lambda: calls.append(("no_new_privileges",)))
    privileges.drop(User(10001, 10001))
    assert calls == [("setgroups", []), ("setgid", 10001), ("setuid", 10001), ("umask", 0o027), ("no_new_privileges",)]


def test_drop_refuses_to_continue_if_root_can_be_regained(monkeypatch):
    for name in ("setgroups", "setgid", "setuid"):
        monkeypatch.setattr(privileges.os, name, lambda *a: None)  # e.g. a broken runtime
    for name in ("getuid", "geteuid", "getgid", "getegid"):
        monkeypatch.setattr(privileges.os, name, lambda: 10001)
    with pytest.raises(RuntimeError):
        privileges.drop(User(10001, 10001))


# ---- start.py: order of the steps ------------------------------------------------

@pytest.fixture
def steps(monkeypatch):
    done = []
    monkeypatch.setattr(privileges, "target_user", lambda data_dir: User(10001, 10001))
    monkeypatch.setattr(privileges, "hand_over", lambda data_dir, user: done.append("hand_over") or 3)
    monkeypatch.setattr(privileges, "drop", lambda user: done.append("drop"))
    monkeypatch.setattr(start, "say", lambda text: None)
    return done


def test_leave_root_hands_over_before_dropping(tmp_path, steps):
    config = Config(data_dir=tmp_path)
    assert start.leave_root(config) == config
    assert steps == ["hand_over", "drop"]


def test_leave_root_stays_root_if_the_hand_over_fails(tmp_path, steps, monkeypatch):
    def refuse(data_dir, user):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(privileges, "hand_over", refuse)
    config = Config(data_dir=tmp_path)
    assert start.leave_root(config) == config
    assert steps == []  # no drop: as before, nothing becomes unreadable


def https_config(tmp_path, **env):
    ssl_dir = tmp_path / "ssl"
    ssl_dir.mkdir()
    (ssl_dir / "fullchain.pem").write_text("CERT")
    (ssl_dir / "privkey.pem").write_text("KEY")
    return Config.from_env({"DATA_DIR": str(tmp_path), "HTTPS": "true", "SSL_DIR": str(ssl_dir), **env})


def test_leave_root_stays_root_if_the_certificate_cannot_be_copied(tmp_path, steps, monkeypatch):
    def refuse(files, user):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(privileges, "private_copy", refuse)
    config = https_config(tmp_path)
    assert start.leave_root(config) == config
    assert steps == ["hand_over"]  # no drop: root can still read the key under /ssl


def test_leave_root_stays_root_if_root_cannot_be_given_up(tmp_path, steps, monkeypatch):
    def refuse(user):
        steps.append("drop")
        raise PermissionError(1, "Operation not permitted")

    copy = tmp_path / "copy"
    copy.mkdir()
    monkeypatch.setattr(privileges, "private_copy", lambda files, user: {
        "certificate.pem": copy / "certificate.pem", "key.pem": copy / "key.pem"})
    monkeypatch.setattr(privileges, "drop", refuse)
    monkeypatch.setattr(privileges, "is_root", lambda: True)
    said = []
    monkeypatch.setattr(start, "say", said.append)
    token = tmp_path / "ha_token"
    token.write_text("abc\n")
    monkeypatch.setenv("HA_TOKEN_FILE", str(token))
    monkeypatch.delenv("HA_TOKEN", raising=False)
    config = https_config(tmp_path, HA_TOKEN_FILE=str(token))
    assert start.leave_root(config) == config  # without the copy: root reads the original
    assert steps == ["hand_over", "drop"]
    assert (said[-1].key, said[-1].values) == ("start.drop_failed", {"error": "Operation not permitted"})
    assert not copy.exists()
    assert os.environ["HA_TOKEN_FILE"] == str(token) and "HA_TOKEN" not in os.environ


def test_leave_root_stops_if_root_is_lost_halfway(tmp_path, steps, monkeypatch):
    def lose_root(user):
        raise OSError(22, "Invalid argument")

    monkeypatch.setattr(privileges, "drop", lose_root)
    monkeypatch.setattr(privileges, "is_root", lambda: False)
    with pytest.raises(OSError):
        start.leave_root(Config(data_dir=tmp_path))


def test_leave_root_copies_the_certificate_and_passes_the_token_on(tmp_path, steps, monkeypatch):
    ssl_dir = tmp_path / "ssl"
    ssl_dir.mkdir()
    (ssl_dir / "fullchain.pem").write_text("CERT")
    (ssl_dir / "privkey.pem").write_text("KEY")
    copies = {}
    monkeypatch.setattr(privileges, "private_copy", lambda files, user: copies.update(files) or {
        "certificate.pem": tmp_path / "c", "key.pem": tmp_path / "k"})
    token = tmp_path / "ha_token"
    token.write_text("abc\n")
    monkeypatch.setenv("HA_TOKEN_FILE", str(token))
    monkeypatch.delenv("HA_TOKEN", raising=False)
    config = start.leave_root(Config.from_env({"DATA_DIR": str(tmp_path), "HTTPS": "true",
                                               "SSL_DIR": str(ssl_dir), "HA_TOKEN_FILE": str(token)}))
    assert copies == {"certificate.pem": ssl_dir / "fullchain.pem", "key.pem": ssl_dir / "privkey.pem"}
    assert config.tls_copy == (tmp_path / "c", tmp_path / "k")
    assert os.environ["HA_TOKEN"] == "abc" and "HA_TOKEN_FILE" not in os.environ
    assert steps == ["hand_over", "drop"]


def test_tls_uses_the_copy_but_names_the_original(tmp_path):
    import subprocess

    from app.server import tls_files

    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=t",
                    "-keyout", str(tmp_path / "k"), "-out", str(tmp_path / "c")], check=True, capture_output=True)
    config = Config(data_dir=tmp_path, ssl_dir=tmp_path / "ssl", tls_copy=(tmp_path / "c", tmp_path / "k"))
    certificate, key, description = tls_files(config)
    assert (certificate, key) == (tmp_path / "c", tmp_path / "k")
    assert "ssl/fullchain.pem" in str(description)


# ---- Access token from a file (Docker secret, SYS.1.6.A8) ------------------------

def test_token_from_file(tmp_path):
    token = tmp_path / "ha_token"
    token.write_text("  secret\n")
    assert Config.from_env({"HA_TOKEN_FILE": str(token), "HA_TOKEN": "other"}).ha_token == "secret"
    assert "secret" not in repr(Config.from_env({"HA_TOKEN_FILE": str(token)}))


def test_token_file_missing_or_empty(tmp_path):
    with pytest.raises(ConfigError, match="HA_TOKEN_FILE"):
        Config.from_env({"HA_TOKEN_FILE": str(tmp_path / "missing")})
    (tmp_path / "empty").write_text("\n")
    with pytest.raises(ConfigError, match="empty"):
        Config.from_env({"HA_TOKEN_FILE": str(tmp_path / "empty")})


# ---- Image, compose file and AppArmor profile -------------------------------------

def test_base_image_is_pinned_to_version_and_digest():
    base = re.search(r"^FROM (\S+)$", DOCKERFILE, re.M).group(1)
    assert re.fullmatch(r"python:3\.12\.\d+-slim-[a-z]+@sha256:[0-9a-f]{64}", base), base
    assert f'org.opencontainers.image.base.name="docker.io/library/{base.split("@")[0]}"' in DOCKERFILE


def test_image_has_no_setuid_programs_no_pip_and_no_shell_healthcheck():
    assert "chmod a-s" in DOCKERFILE and "pip uninstall --yes pip" in DOCKERFILE
    assert re.search(r"useradd --system --uid 10001 .*--shell /usr/sbin/nologin", DOCKERFILE, re.S)
    assert re.search(r'HEALTHCHECK [^\n]*\\\n\s+CMD \["python"', DOCKERFILE)
    assert "USER" not in re.findall(r"^\w+", DOCKERFILE, re.M)  # start.py gives up root itself


def test_image_installs_security_updates_and_switches_ffmpeg_off():
    run = DOCKERFILE[DOCKERFILE.index("RUN "):]
    assert run.index("apt-get upgrade --yes") < run.index("pip install")
    assert "rm -rf /var/lib/apt/lists/*" in run
    assert re.search(r"^\s+OPENCV_VIDEOIO_PRIORITY_FFMPEG=0$", DOCKERFILE, re.M)


def test_ffmpeg_backend_can_be_switched_off():
    probe = "import cv2; print([cv2.videoio_registry.getBackendName(b) for b in cv2.videoio_registry.getBackends()])"
    backends = subprocess.run([sys.executable, "-c", probe], check=True, capture_output=True, text=True,
                              env={**os.environ, "OPENCV_VIDEOIO_PRIORITY_FFMPEG": "0"}).stdout
    assert "FFMPEG" not in backends, backends


def test_scan_exceptions_are_narrow_and_justified():
    rules = yaml.safe_load((ROOT / ".github" / "grype.yaml").read_text())["ignore"]
    for rule in rules:
        assert rule["reason"].strip()
        package = rule["package"]
        assert package["name"] and package["version"] and package["location"].startswith("/usr/local/lib/")
    assert "config: .github/grype.yaml" in (ROOT / ".github" / "workflows" / "security-scan.yaml").read_text()


def test_no_secrets_reach_the_image():
    ignored = (ADDON / ".dockerignore").read_text().split()
    for pattern in ("**/.env", "**/secrets*", "**/*.pem", "**/*.key", "**/data", "**/*.zip"):
        assert pattern in ignored, pattern


def test_compose_file_is_hardened():
    assert COMPOSE["read_only"] is True and COMPOSE["init"] is True
    assert COMPOSE["cap_drop"] == ["ALL"]
    assert set(COMPOSE["cap_add"]) == {"CHOWN", "DAC_OVERRIDE", "SETUID", "SETGID", "KILL"}
    assert "no-new-privileges:true" in COMPOSE["security_opt"]
    assert COMPOSE["mem_limit"] and COMPOSE["cpus"] and COMPOSE["pids_limit"]
    assert COMPOSE["logging"]["options"]["max-size"]
    assert any(t.startswith("/tmp") for t in COMPOSE["tmpfs"])
    assert "HA_TOKEN" not in COMPOSE["environment"]  # tokens only as a secret or in .env


def test_apparmor_profile_fits_the_supervisor():
    profiles = re.findall(r"^profile ([^ ]+)", APPARMOR, re.M)
    assert profiles == ["wasseruhr_cv"]  # exactly one, the Supervisor renames it to the slug
    assert "flags=(attach_disconnected,mediate_deleted)" in APPARMOR


def test_apparmor_profile_is_restrictive():
    rules = [line.strip().rstrip(",") for line in APPARMOR.splitlines()
             if line.strip() and not line.strip().startswith(("#", "profile", "}"))]
    assert "file" not in rules and "capability" not in rules  # no blanket permissions
    capabilities = {r.split()[1] for r in rules if r.startswith("capability ")}
    assert capabilities == {"chown", "dac_override", "setgid", "setuid", "kill"}
    writable = [r.split()[0] for r in rules if r.startswith("/") and "w" in r.split()[-1]]
    assert all(re.match(r"/(data|tmp|dev/shm)/|/dev/(null|tty)$", path) for path in writable), writable
    assert not any(r.startswith(("mount", "ptrace", "pivot_root")) for r in rules)
