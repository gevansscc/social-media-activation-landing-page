#!/usr/bin/env python3
"""GradWall host helper: the few jobs the app needs done by the server Pi itself.

The app runs unprivileged (a locked-down service, or a locked-down container), so it can't set the
clock, mount a USB stick or power the Pi off. Instead it leaves a small request in
/opt/gradwall/data/host/requests/; gradwall-host.path notices and runs this script as root.

  clock     set the Pi's clock from the moderation laptop (only if the Pi has no internet time)
  backup    copy the posts, photos, videos and voice messages to a USB stick
  shutdown  back up, then power off

Results go to /opt/gradwall/data/host/*.json for the admin page. The data folder belongs to the app, so
everything in it is treated as untrusted: no symlinks are followed, requests are short and strictly
parsed, and nothing but these three actions can be asked for.

  sudo python3 gradwall-host.py run      handle waiting requests (what the systemd unit does)
  sudo python3 gradwall-host.py backup   back up now, from a terminal
  sudo python3 gradwall-host.py status   just say "I'm here" to the admin page
"""
import datetime
import fcntl
import json
import os
import re
import secrets
import shutil
import socket
import stat
import subprocess
import sys
import time

DATA = os.environ.get("GRADWALL_DATA", "/opt/gradwall/data")
LOCK = os.environ.get("GRADWALL_HOST_LOCK", "/run/gradwall-host.lock")
MOUNT_AT = os.environ.get("GRADWALL_BACKUP_MOUNT", "/run/gradwall-backup")
DRY_RUN = os.environ.get("GRADWALL_HOST_DRY_RUN") == "1"   # tests: don't touch the clock or the power
# On a machine that also runs other things (docker/setup-shared.sh sets these in a systemd drop-in):
ALLOW_SHUTDOWN = os.environ.get("GRADWALL_ALLOW_SHUTDOWN", "1") == "1"    # 0: the admin page can't power it off
BACKUP_LABEL = os.environ.get("GRADWALL_BACKUP_LABEL", "").strip()        # set: only a drive with this label
VERSION = 1
FS_OK = {"vfat", "exfat", "ext4", "ext3", "ext2", "btrfs", "f2fs", "xfs"}
SPARE = 64 * 1024 * 1024        # leave this much free on the stick
MAX_REQUEST_AGE = {"clock": 600, "backup": 3600, "shutdown": 120}   # seconds; older requests are ignored
NOFOLLOW = os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def log(msg):
    print(msg, flush=True)


# ---------------------------------------------------------------- safe files in the app's folder

def open_dir(name, dir_fd=None, create_like=None):
    """Open a directory without following a symlink. create_like: an fd whose owner a new folder gets."""
    flags = os.O_RDONLY | os.O_DIRECTORY | NOFOLLOW
    try:
        return os.open(name, flags, dir_fd=dir_fd)
    except FileNotFoundError:
        if create_like is None:
            raise
        os.mkdir(name, 0o755, dir_fd=dir_fd)
        fd = os.open(name, flags, dir_fd=dir_fd)
        st = os.fstat(create_like)
        os.fchown(fd, st.st_uid, st.st_gid)   # the app must be able to write its requests here
        return fd


def write_json(dir_fd, name, obj):
    tmp = f".{name}.{secrets.token_hex(4)}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | NOFOLLOW, 0o644, dir_fd=dir_fd)
    with os.fdopen(fd, "w") as f:
        json.dump(obj, f)
    os.replace(tmp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)   # replaces a symlink, never writes through it


def take_requests(req_fd):
    """Read and remove every waiting request. Returns {action: parsed request}."""
    found = {}
    for name in os.listdir(req_fd):
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | NOFOLLOW, dir_fd=req_fd)
        except OSError:
            fd = None
        raw = b""
        if fd is not None:
            try:
                if stat.S_ISREG(os.fstat(fd).st_mode):
                    raw = os.read(fd, 512)
            finally:
                os.close(fd)
        try:
            os.unlink(name, dir_fd=req_fd)
        except IsADirectoryError:
            os.rmdir(name, dir_fd=req_fd)
        except OSError:
            pass
        if name not in MAX_REQUEST_AGE:
            continue
        try:
            req = json.loads(raw.decode("ascii"))
            rid, t = str(req["id"]), int(req["t"])
        except (ValueError, KeyError, TypeError, UnicodeDecodeError):
            log(f"ignored a malformed {name} request")
            continue
        if not re.fullmatch(r"[0-9a-f]{4,32}", rid):
            continue
        if abs(time.time() * 1000 - t) > MAX_REQUEST_AGE[name] * 1000:
            log(f"ignored an old {name} request")
            continue
        req["id"] = rid
        found[name] = req
    return found


# ---------------------------------------------------------------- clock

def internet_time():
    try:
        out = subprocess.run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
                             capture_output=True, text=True, timeout=5).stdout.strip()
        return out == "yes"
    except (OSError, subprocess.SubprocessError):
        return False


def human_offset(ms):
    s = abs(ms) / 1000
    if s < 90:
        txt = f"{s:.0f} seconds"
    elif s < 5400:
        txt = f"{s / 60:.0f} minutes"
    elif s < 172800:
        txt = f"{s / 3600:.1f} hours"
    else:
        txt = f"{s / 86400:.1f} days"
    return ("forward " if ms > 0 else "back ") + txt


def do_clock(req):
    out = {"id": req["id"], "at": now_iso(), "ok": False}
    try:
        offset = int(req["offset_ms"])
    except (KeyError, TypeError, ValueError):
        return {**out, "message": "The request had no time in it."}
    if internet_time():
        return {**out, "message": "The Pi sets its clock from the internet, so it was left alone. Check this laptop's clock instead."}
    target = time.time() + offset / 1000
    if not (1704067200 <= target <= 4102444800):          # 2024-01-01 .. 2100-01-01
        return {**out, "message": "That time doesn't look right, so the clock was left alone. Check this laptop's clock."}
    if not DRY_RUN:
        r = subprocess.run(["date", "-s", f"@{target:.3f}"], capture_output=True, text=True)
        if r.returncode:
            return {**out, "message": "Couldn't set the clock: " + (r.stderr.strip() or "date failed")[:200]}
        if shutil.which("fake-hwclock"):
            subprocess.run(["fake-hwclock", "save", "force"], capture_output=True)   # keep it over a restart
        if os.path.exists("/dev/rtc0") and shutil.which("hwclock"):
            subprocess.run(["hwclock", "--systohc"], capture_output=True)       # Pi 5 battery clock
    log(f"clock moved {human_offset(offset)}")
    return {**out, "ok": True, "offset_ms": offset, "message": f"Clock moved {human_offset(offset)}."}


# ---------------------------------------------------------------- USB stick backup

def find_stick():
    """The USB stick to back up to: a USB disk the Pi doesn't boot from, with a filesystem it can write.
    A stick labelled GRADWALL wins if there are several. Returns (partition, problem)."""
    try:
        r = subprocess.run(["lsblk", "-J", "-p", "-o", "NAME,TRAN,TYPE,FSTYPE,MOUNTPOINT,LABEL,SIZE"],
                           capture_output=True, text=True, timeout=10)
        disks = json.loads(r.stdout or "{}").get("blockdevices") or []
    except (OSError, ValueError, subprocess.SubprocessError):
        return None, "Couldn't list the USB drives."
    usable, unusable = [], []
    for d in disks:
        if d.get("tran") != "usb" or d.get("type") != "disk":
            continue
        parts = d.get("children") or [d]
        mounts = [p.get("mountpoint") or "" for p in parts]
        if any(m == "/" or m.startswith("/boot") or m == "[SWAP]" for m in mounts):
            continue                                   # the Pi runs from this drive
        for p in parts:
            (usable if p.get("fstype") in FS_OK else unusable).append(p)
    if BACKUP_LABEL:
        others = usable
        usable = [p for p in usable if (p.get("label") or "").upper() == BACKUP_LABEL.upper()]
        if not usable:
            if others:
                return None, (f"This machine only backs up to a USB stick named {BACKUP_LABEL}. "
                              f"Rename the stick to {BACKUP_LABEL} on a laptop (it keeps its files).")
            return None, f"No USB stick named {BACKUP_LABEL} plugged in."
    if not usable:
        if unusable:
            fs = unusable[0].get("fstype") or "no filesystem"
            return None, f"The USB stick can't be used ({fs}). Format it as exFAT on a laptop."
        return None, "No USB stick plugged into the server Pi."
    usable.sort(key=lambda p: (p.get("label") or "").upper() != "GRADWALL")
    return usable[0], None


def mount_stick(part):
    """Returns (mount point, we_mounted_it)."""
    if part.get("mountpoint"):
        return part["mountpoint"], False
    os.makedirs(MOUNT_AT, mode=0o700, exist_ok=True)
    if os.path.ismount(MOUNT_AT):
        subprocess.run(["umount", MOUNT_AT], capture_output=True)
    opts = "nosuid,nodev,noexec,noatime" + (",flush" if part.get("fstype") == "vfat" else "")
    r = subprocess.run(["mount", "-t", part["fstype"], "-o", opts, part["name"], MOUNT_AT], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError("Couldn't open the USB stick: " + (r.stderr.strip() or "mount failed")[:200])
    return MOUNT_AT, True


RESTORE_TXT = """GradWall backup
===============
gradwall.db   every post, setting and moderation decision (a copy taken just before the backup)
media/        the photos, videos, voice messages and waveforms
branding/     the show logo (if one was uploaded on the admin page)

To bring it back on a server Pi (after installing GradWall on it):
  sudo systemctl stop gradwall            (Docker edition: sudo docker stop gradwall)
  sudo cp gradwall.db /opt/gradwall/data/gradwall.db
  sudo rm -f /opt/gradwall/data/gradwall.db-wal /opt/gradwall/data/gradwall.db-shm
  sudo cp -r media/. /opt/gradwall/data/media/
  sudo cp -r branding /opt/gradwall/data/      (only if there is a branding folder)
  sudo chown -R gradwall:gradwall /opt/gradwall/data   (Docker edition: sudo chown -R 10001:10001 /opt/gradwall/data)
  sudo systemctl start gradwall           (Docker edition: sudo docker start gradwall)
"""


def copy_file(src_dir_fd, name, dest_dir, dest_name=None):
    """Copy one regular file (never through a symlink) into dest_dir, atomically."""
    dest_name = dest_name or name
    fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | NOFOLLOW, dir_fd=src_dir_fd)
    tmp = os.path.join(dest_dir, ".part-" + dest_name)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return False
        with os.fdopen(os.dup(fd), "rb") as src, open(tmp, "wb") as dst:
            shutil.copyfileobj(src, dst, 1024 * 1024)
        os.replace(tmp, os.path.join(dest_dir, dest_name))
        return True
    finally:
        os.close(fd)
        if os.path.exists(tmp):
            os.unlink(tmp)


def do_backup(data_fd, host_fd):
    started = time.time()
    out = {"at": now_iso(), "ok": False}
    part, problem = find_stick()
    if not part:
        return {**out, "message": problem, "stick": None}
    label = part.get("label") or part["name"]
    out["stick"] = label
    try:
        mnt, ours = mount_stick(part)
    except RuntimeError as e:
        return {**out, "message": str(e)}
    copied = total = nbytes = 0
    has_db = False
    try:
        dest = os.path.join(mnt, "GradWall-backup", re.sub(r"[^A-Za-z0-9._-]", "-", socket.gethostname()) or "gradwall")
        dest_media = os.path.join(dest, "media")
        os.makedirs(dest_media, exist_ok=True)
        if not os.path.exists(os.path.join(dest, "README.txt")):
            with open(os.path.join(dest, "README.txt"), "w") as f:
                f.write(RESTORE_TXT)

        def room_for(n):
            return shutil.disk_usage(dest).free > n + SPARE

        # the database: the app leaves a consistent copy (host/snapshot.db) just before asking
        try:
            snap = os.stat("snapshot.db", dir_fd=host_fd, follow_symlinks=False)
            if stat.S_ISREG(snap.st_mode):
                if not room_for(snap.st_size):
                    raise OSError(28, "full")
                has_db = copy_file(host_fd, "snapshot.db", dest, "gradwall.db")
                nbytes += snap.st_size
        except FileNotFoundError:
            pass

        # the show logo (small, so always copied); a problem with it never stops the backup
        try:
            brand_fd = open_dir("branding", dir_fd=data_fd)
            try:
                os.makedirs(os.path.join(dest, "branding"), exist_ok=True)
                copy_file(brand_fd, "logo.png", os.path.join(dest, "branding"))
            finally:
                os.close(brand_fd)
        except OSError as e:
            if e.errno == 28:
                raise

        # media: names are content hashes, so a file already there with the same size is the same file
        media_fd = open_dir("media", dir_fd=data_fd)
        try:
            for name in sorted(os.listdir(media_fd)):
                if name.startswith(".") or ".part" in name:
                    continue
                st = os.stat(name, dir_fd=media_fd, follow_symlinks=False)
                if not stat.S_ISREG(st.st_mode):
                    continue
                total += 1
                nbytes += st.st_size
                target = os.path.join(dest_media, name)
                try:
                    if os.stat(target).st_size == st.st_size:
                        continue
                except FileNotFoundError:
                    pass
                if not room_for(st.st_size):
                    raise OSError(28, "full")
                if copy_file(media_fd, name, dest_media):
                    copied += 1
        finally:
            os.close(media_fd)
        os.sync()
        free = shutil.disk_usage(dest).free
        took = time.time() - started
        msg = f"{total} media files{' and the database' if has_db else ''} are on the stick ({copied} new, {took:.0f} s)."
        return {**out, "ok": True, "message": msg, "copied": copied, "files": total, "bytes": nbytes, "free": free}
    except OSError as e:
        if e.errno == 28:
            return {**out, "message": f"The USB stick is full. {copied} new files were copied before it ran out; use a bigger stick.",
                    "copied": copied, "free": 0}
        return {**out, "message": f"The backup stopped: {e.strerror or e}"[:240], "copied": copied}
    finally:
        os.sync()
        if ours:
            subprocess.run(["umount", mnt], capture_output=True)   # so the stick can be pulled out between backups


# ---------------------------------------------------------------- main

def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd not in ("run", "backup", "status"):
        print(__doc__)
        return 2
    if os.geteuid() != 0 and not DRY_RUN:
        print("Run as root (sudo).")
        return 1
    with open(LOCK, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)              # one at a time: a backup and a clock request never overlap
        fds = []
        try:
            fds.append(open_dir(DATA))
            fds.append(open_dir("host", dir_fd=fds[0], create_like=fds[0]))
            fds.append(open_dir("requests", dir_fd=fds[1], create_like=fds[0]))
            return work(cmd, *fds)
        finally:
            for fd in fds:
                os.close(fd)


def helper_info():
    return {"version": VERSION, "seen": now_iso(), "shutdown": ALLOW_SHUTDOWN, "backup_label": BACKUP_LABEL}


def work(cmd, data_fd, host_fd, req_fd):
    write_json(host_fd, "helper.json", helper_info())
    if cmd == "status":
        return 0
    if cmd == "backup":
        res = do_backup(data_fd, host_fd)
        write_json(host_fd, "backup.json", res)
        print(res["message"])
        return 0 if res["ok"] else 1
    for _ in range(10):                       # requests that arrive while we work are handled too
        reqs = take_requests(req_fd)
        if not reqs:
            break
        if "clock" in reqs:
            write_json(host_fd, "clock.json", do_clock(reqs["clock"]))
        if "backup" in reqs or "shutdown" in reqs:
            res = do_backup(data_fd, host_fd)
            res["id"] = (reqs.get("shutdown") or reqs.get("backup"))["id"]
            write_json(host_fd, "backup.json", res)
            log("backup: " + res["message"])
        if "shutdown" in reqs and not ALLOW_SHUTDOWN:
            write_json(host_fd, "shutdown.json", {"id": reqs["shutdown"]["id"], "at": now_iso(), "ok": False,
                                                  "message": "This machine also runs other things, so it isn't shut down from here."})
            log("ignored a shut-down request: not allowed on this machine")
        elif "shutdown" in reqs:
            write_json(host_fd, "shutdown.json", {"id": reqs["shutdown"]["id"], "at": now_iso(), "ok": True})
            log("shutting down, as asked from the admin page")
            if not DRY_RUN:
                subprocess.run(["systemctl", "--no-block", "poweroff"])
            break
        write_json(host_fd, "helper.json", helper_info())
    return 0


if __name__ == "__main__":
    sys.exit(main())
