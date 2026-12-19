#!/usr/bin/env python3
"""Privileged helper for the fnwifi app.

Runs as root. Owns all writes to NetworkManager, dnsmasq and iptables.
The unprivileged web process talks to this helper over a root-owned Unix socket.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import logging
import os
import re
import secrets
import shlex
import shutil
import signal
import socketserver
import subprocess
import sys
import threading
import time
from pathlib import Path

PROFILE = "fnwifi-hotspot"
COMMENT = "fnwifi-hotspot"
DEFAULT_SSID = "fn-hotspot"
DEFAULT_SUBNET = "192.168.12.1/24"
DEFAULT_BAND = "bg"
DEFAULT_CHANNEL = 6
DEFAULT_AUTO_START = True

# Conservative fallbacks used only when the kernel/iw cannot describe the
# interface. Runtime probing below replaces these with the channels that this
# particular card may actually transmit on.
BAND_CHANNELS = {
    "bg": set(range(1, 14)),
    "a": {36, 40, 44, 48, 149, 153, 157, 161, 165},
}
BAND_LABEL = {"bg": "2.4GHz", "a": "5GHz"}

SYSTEM_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
DNSMASQ = "/usr/sbin/dnsmasq" if os.path.exists("/usr/sbin/dnsmasq") else "dnsmasq"
HOSTAPD = "/usr/sbin/hostapd" if os.path.exists("/usr/sbin/hostapd") else "hostapd"
HOSTAPD_CLI = "/usr/sbin/hostapd_cli" if os.path.exists("/usr/sbin/hostapd_cli") else "hostapd_cli"

LOG = logging.getLogger("fnwifi.helper")


class HotspotError(RuntimeError):
    pass


def _safe_name(value) -> str:
    text = "-" if value is None else str(value)
    return re.sub(r"[^A-Za-z0-9_.:-]", "_", text)[:120]


def _env() -> dict:
    env = os.environ.copy()
    env["PATH"] = SYSTEM_PATH
    env["LC_ALL"] = "C"
    return env


def run_cmd(args: list[str], timeout: int = 20):
    LOG.debug("exec: %s ...", " ".join(str(a) for a in args[:3]))
    try:
        return subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=_env(),
        )
    except subprocess.TimeoutExpired:
        raise HotspotError(f"命令执行超时：{_safe_name(args[0])}")
    except FileNotFoundError:
        raise HotspotError(f"系统缺少命令：{_safe_name(args[0])}")


def _clean(text: str | None) -> str:
    if not text:
        return ""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return " | ".join(lines)[:600]


def random_password(length: int = 14) -> str:
    alphabet = "abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(length))


class HotspotManager:
    def __init__(self, etc_dir: str, var_dir: str, uid: int | None = None, gid: int | None = None, create_config: bool = True):
        self.etc_dir = Path(etc_dir)
        self.var_dir = Path(var_dir)
        self.uid = uid
        self.gid = gid
        self.etc_dir.mkdir(parents=True, exist_ok=True)
        self.var_dir.mkdir(parents=True, exist_ok=True)

        self.config_path = self.etc_dir / "config.json"
        self.state_path = self.var_dir / "state.json"
        self.helper_socket = self.var_dir / "helper.sock"
        self.dnsmasq_conf = self.var_dir / "dnsmasq.conf"
        self.dnsmasq_pid = self.var_dir / "dnsmasq.pid"
        self.dnsmasq_leases = self.var_dir / "dnsmasq.leases"
        self.dnsmasq_log = self.var_dir / "dnsmasq.log"
        self.hostapd_conf = self.var_dir / "hostapd.conf"
        self.hostapd_pid = self.var_dir / "hostapd.pid"
        self.hostapd_log = self.var_dir / "hostapd.log"
        self.hostapd_ctrl = self.var_dir / "hostapd"

        self.lock = threading.RLock()
        self.stop_event = threading.Event()
        self.config = self._load_config(create_config)
        self.state = self._load_state()

    # ------------------------------------------------------------------ state / config
    def _default_config(self) -> dict:
        return {
            "ssid": DEFAULT_SSID,
            "password": random_password(),
            "band": DEFAULT_BAND,
            "channel": DEFAULT_CHANNEL,
            "subnet": DEFAULT_SUBNET,
            "iface": "",
            "auto_start": DEFAULT_AUTO_START,
        }

    def _load_config(self, create_if_missing: bool) -> dict:
        if not self.config_path.exists():
            cfg = self._default_config()
            if create_if_missing:
                self._save_json(self.config_path, cfg, 0o600)
            return cfg
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("config is not an object")
            cfg = self._default_config()
            cfg.update(data)
            # Never allow a bad subnet from an edited file to break the helper.
            cfg.setdefault("subnet", DEFAULT_SUBNET)
            return cfg
        except Exception as exc:
            LOG.error("invalid config.json (%s), using defaults", exc)
            cfg = self._default_config()
            if create_if_missing:
                self._save_json(self.config_path, cfg, 0o600)
            return cfg

    def _load_state(self) -> dict:
        if not self.state_path.exists():
            return {"active": False}
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {"active": False}
        except Exception:
            return {"active": False}

    @staticmethod
    def _save_json(path: Path, data: dict, mode: int):
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.chmod(tmp, mode)
        os.replace(tmp, path)

    def save_config(self, cfg: dict):
        self._save_json(self.config_path, cfg, 0o600)
        self.config = cfg

    def save_state(self):
        self._save_json(self.state_path, self.state, 0o600)

    def validate_config(self, raw: dict | None, base: dict | None = None) -> dict:
        cfg = dict(base or self.config)
        if raw is None:
            raw = {}
        if not isinstance(raw, dict):
            raise HotspotError("配置格式不正确")

        if "ssid" in raw:
            ssid = raw["ssid"]
            if not isinstance(ssid, str):
                raise HotspotError("SSID 必须是字符串")
            ssid = ssid.strip()
            if not ssid:
                raise HotspotError("SSID 不能为空")
            if len(ssid.encode("utf-8")) > 32:
                raise HotspotError("SSID 最长 32 字节")
            if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in ssid):
                raise HotspotError("SSID 包含不支持的控制字符")
            cfg["ssid"] = ssid

        if "password" in raw:
            password = raw["password"]
            if not isinstance(password, str):
                raise HotspotError("密码必须是字符串")
            if len(password) < 8 or len(password) > 63:
                raise HotspotError("Wi-Fi 密码长度需为 8–63 位")
            if any(ord(ch) < 0x20 or ord(ch) > 0x7E for ch in password):
                raise HotspotError("Wi-Fi 密码只能包含可打印 ASCII 字符")
            cfg["password"] = password

        if "band" in raw:
            band = str(raw["band"])
            if band not in BAND_CHANNELS:
                raise HotspotError("无线频段只能是 2.4GHz 或 5GHz")
            cfg["band"] = band
        else:
            band = cfg.get("band", DEFAULT_BAND)
            if band not in BAND_CHANNELS:
                raise HotspotError("无线频段无效")

        if "channel" in raw:
            try:
                channel = int(raw["channel"])
            except (TypeError, ValueError):
                raise HotspotError("信道必须是数字")
            if channel not in BAND_CHANNELS[cfg.get("band", band)]:
                raise HotspotError("当前频段不支持该信道")
            cfg["channel"] = channel
        else:
            try:
                channel = int(cfg.get("channel", DEFAULT_CHANNEL))
            except (TypeError, ValueError):
                raise HotspotError("信道配置无效")
            if channel not in BAND_CHANNELS[cfg.get("band", band)]:
                raise HotspotError("当前频段不支持该信道")
            cfg["channel"] = channel

        if "auto_start" in raw:
            cfg["auto_start"] = bool(raw["auto_start"])

        if "iface" in raw:
            iface_name = "" if raw["iface"] is None else str(raw["iface"]).strip()
            if iface_name:
                if not re.match(r"^[A-Za-z0-9_.:-]{1,32}$", iface_name):
                    raise HotspotError("无线网卡名称格式无效")
                iface_path = Path("/sys/class/net") / iface_name
                if not iface_path.exists():
                    raise HotspotError("指定的无线网卡不存在")
                if not ((iface_path / "wireless").exists() or (iface_path / "phy80211").exists()):
                    raise HotspotError("指定的设备不是无线网卡")
            cfg["iface"] = iface_name
        else:
            cfg.setdefault("iface", "")

        subnet = cfg.get("subnet", DEFAULT_SUBNET)
        try:
            iface_obj = ipaddress.ip_interface(str(subnet))
        except ValueError:
            raise HotspotError("热点网段格式无效")
        if iface_obj.version != 4 or str(iface_obj.network.prefixlen) != "24":
            raise HotspotError("热点网段必须是 IPv4 /24")
        if not iface_obj.ip.is_private:
            raise HotspotError("热点网段必须是私有地址")
        cfg["subnet"] = str(iface_obj)
        return cfg

    # ------------------------------------------------------------------ network discovery
    @staticmethod
    def _is_wireless(iface_path: Path) -> bool:
        return (iface_path / "wireless").exists() or (iface_path / "phy80211").exists()

    def list_wifi_ifaces(self) -> list[str]:
        """Return every wireless netdev, not just the one this machine happens to use."""
        net_root = Path("/sys/class/net")
        names: list[str] = []
        try:
            entries = sorted(net_root.iterdir())
        except OSError:
            return names
        for entry in entries:
            if entry.name == "lo":
                continue
            if self._is_wireless(entry):
                names.append(entry.name)
        return names

    def _iw_phy_caps(self, iface: str) -> dict | None:
        """Read AP/band/channel support from the kernel via iw.

        NetworkManager's 5GHZ property only says the radio can hear the band;
        it does not say the current regulatory domain permits an AP there. On
        an Intel self-managed card with country=00, iw reports every 5GHz
        channel as ``no IR`` while nmcli still says 5GHZ=yes. Advertising 5GHz
        from nmcli alone is therefore unsafe.
        """
        try:
            info = run_cmd(["iw", "dev", iface, "info"], timeout=10)
            if info.returncode != 0:
                return None
            match = re.search(r"\bwiphy\s+(\d+)", info.stdout or "")
            if not match:
                return None
            phy = f"phy{match.group(1)}"
            phy_info = run_cmd(["iw", "phy", phy, "info"], timeout=15)
        except HotspotError:
            return None
        if phy_info.returncode != 0:
            return None

        caps = {"ap": None, "channels": {"bg": set(), "a": set()}, "source": "iw"}
        band: str | None = None
        modes_seen = False
        for raw_line in phy_info.stdout.splitlines():
            line = raw_line.strip()
            if line.startswith("Supported interface modes:"):
                modes_seen = True
                continue
            if line == "* AP":
                caps["ap"] = True
            if line.startswith("Band 1:"):
                band = "bg"
                continue
            if line.startswith("Band 2:"):
                band = "a"
                continue
            if line.startswith("Band 3:") or line.startswith("Band 4:"):
                band = None
                continue
            if not band or not line.startswith("*"):
                continue
            match = re.search(r"MHz\s+\[(\d+)\]", line)
            if not match:
                continue
            channel = int(match.group(1))
            lowered = line.lower()
            # AP requires IR. DFS channels also need CAC/radar handling and
            # are intentionally left out of the selectable set for stability.
            if "no ir" in lowered or "disabled" in lowered or "radar detection" in lowered:
                continue
            caps["channels"][band].add(channel)
        if modes_seen and caps["ap"] is None:
            caps["ap"] = False
        return caps

    def wifi_caps(self, iface: str) -> dict:
        """Capabilities for one card, preferring kernel truth over nmcli hints."""
        caps = {
            "ap": None,
            "2ghz": None,
            "5ghz": None,
            "channels": {"bg": set(), "a": set()},
            "source": "nmcli",
        }

        iw_caps = self._iw_phy_caps(iface)
        if iw_caps is not None:
            caps.update({
                "ap": iw_caps["ap"],
                "channels": iw_caps["channels"],
                "source": "iw",
            })
            caps["2ghz"] = bool(caps["channels"]["bg"])
            caps["5ghz"] = bool(caps["channels"]["a"])

        r = run_cmd(
            [
                "nmcli", "-t", "-f",
                "WIFI-PROPERTIES.AP,WIFI-PROPERTIES.2GHZ,WIFI-PROPERTIES.5GHZ",
                "device", "show", iface,
            ],
            timeout=10,
        )
        nmcli_caps = {"ap": None, "2ghz": None, "5ghz": None}
        if r.returncode == 0:
            for line in r.stdout.splitlines():
                if ":" not in line:
                    continue
                key, val = line.split(":", 1)
                val = val.strip().lower()
                if key.endswith("AP"):
                    nmcli_caps["ap"] = val == "yes"
                elif key.endswith("2GHZ"):
                    nmcli_caps["2ghz"] = val == "yes"
                elif key.endswith("5GHZ"):
                    nmcli_caps["5ghz"] = val == "yes"

        if iw_caps is None:
            # iw is not guaranteed to be installed on every fnOS image.
            # Keep NM's answer, but use the conservative fallback channel map.
            caps.update(nmcli_caps)
            if nmcli_caps["2ghz"] is not False:
                caps["channels"]["bg"] = set(BAND_CHANNELS["bg"])
            if nmcli_caps["5ghz"] is True:
                caps["channels"]["a"] = set(BAND_CHANNELS["a"])
            caps["2ghz"] = bool(caps["channels"]["bg"])
            caps["5ghz"] = bool(caps["channels"]["a"])
        else:
            # nmcli AP is still useful when iw's phy text did not include the
            # mode list on an older kernel.
            if caps["ap"] is None:
                caps["ap"] = nmcli_caps["ap"]
        return caps

    def detect_wifi_iface(self, preferred: str | None = None) -> str:
        candidates: list[str] = []
        if preferred:
            path = Path("/sys/class/net") / preferred
            if path.exists() and self._is_wireless(path):
                candidates.append(preferred)
        for name in self.list_wifi_ifaces():
            if name not in candidates:
                candidates.append(name)

        for name in candidates:
            caps = self.wifi_caps(name)
            channels = caps.get("channels", {})
            if caps.get("ap") is not False and (channels.get("bg") or channels.get("a")):
                return name
        for name in candidates:
            if self.wifi_caps(name).get("ap") is not False:
                return name
        raise HotspotError("未找到支持 AP 模式的无线网卡")

    def get_uplink(self, exclude: str | None = None) -> dict | None:
        """Pick a default route that is not the AP interface.

        A stale default route pointing at wlp3s0 is common after NM has been
        handed the card to hostapd. It must not be used for MASQUERADE: that
        would send hotspot traffic back into the AP itself.
        """
        r = run_cmd(["ip", "-4", "route", "show", "default"], timeout=10)
        if r.returncode != 0:
            return None
        fallback = None
        for line in r.stdout.splitlines():
            match = re.search(r"\bvia\s+(\S+)\s+dev\s+(\S+)", line)
            if match:
                dev = match.group(2)
                candidate = {"gateway": match.group(1), "iface": dev}
            else:
                match = re.search(r"\bdev\s+(\S+)", line)
                if not match:
                    continue
                candidate = {"gateway": None, "iface": match.group(1)}
            if exclude and candidate["iface"] == exclude:
                continue
            if fallback is None:
                fallback = candidate
            if candidate["gateway"]:
                return candidate
        return fallback

    def nm_profile_active(self) -> bool:
        r = run_cmd(["nmcli", "-t", "-f", "NAME,TYPE,DEVICE,ACTIVE", "connection", "show"], timeout=10)
        if r.returncode != 0:
            return False
        for line in r.stdout.splitlines():
            parts = line.split(":")
            if len(parts) >= 4 and parts[0] == PROFILE and parts[3] == "yes":
                return True
        return False

    def nm_active_wifi_connections(self, iface: str) -> list[str]:
        r = run_cmd(["nmcli", "-t", "-f", "NAME,TYPE,DEVICE", "connection", "show", "--active"], timeout=15)
        if r.returncode != 0:
            return []
        names: list[str] = []
        for line in r.stdout.splitlines():
            parts = line.split(":")
            if len(parts) < 3:
                continue
            name, typ, dev = parts[0], parts[1], parts[2]
            if dev == iface and typ in ("wifi", "802-11-wireless") and name != PROFILE:
                names.append(name)
        return names

    # ------------------------------------------------------------------ process helpers
    def _dnsmasq_process_from_pid(self, pid: int) -> bool:
        if pid <= 1:
            return False
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        try:
            comm = Path(f"/proc/{pid}/comm").read_text(encoding="utf-8", errors="ignore").strip()
            return comm == "dnsmasq"
        except Exception:
            return False

    def own_dnsmasq_pid(self) -> int | None:
        if not self.dnsmasq_pid.exists():
            return None
        try:
            pid = int(self.dnsmasq_pid.read_text(encoding="utf-8").strip().splitlines()[0])
        except Exception:
            return None
        return pid if self._dnsmasq_process_from_pid(pid) else None

    def kill_pid(self, pid: int, timeout: float = 3.0):
        if not self._dnsmasq_process_from_pid(pid):
            return
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            return
        deadline = time.time() + timeout
        while time.time() < deadline:
            if not self._dnsmasq_process_from_pid(pid):
                return
            time.sleep(0.15)
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass

    def _hostapd_process_from_pid(self, pid: int) -> bool:
        if pid <= 1:
            return False
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        try:
            comm = Path(f"/proc/{pid}/comm").read_text(encoding="utf-8", errors="ignore").strip()
            return comm == "hostapd"
        except Exception:
            return False

    def own_hostapd_pid(self) -> int | None:
        if not self.hostapd_pid.exists():
            return None
        try:
            pid = int(self.hostapd_pid.read_text(encoding="utf-8").strip().splitlines()[0])
        except Exception:
            return None
        return pid if self._hostapd_process_from_pid(pid) else None

    def stop_own_hostapd(self):
        pid = self.own_hostapd_pid()
        if pid:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
            deadline = time.time() + 4
            while time.time() < deadline:
                if not self._hostapd_process_from_pid(pid):
                    break
                time.sleep(0.15)
            else:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
        try:
            self.hostapd_pid.unlink()
        except FileNotFoundError:
            pass

    def stop_own_dnsmasq(self):
        pid = self.own_dnsmasq_pid()
        if pid:
            self.kill_pid(pid)
        try:
            self.dnsmasq_pid.unlink()
        except FileNotFoundError:
            pass

    def stop_conflicting_dnsmasq(self, iface: str, ip: str):
        """Stop hotspot dnsmasq instances that would squat on this interface/subnet.

        We only touch dnsmasq processes whose config explicitly references our
        hotspot interface or address. This lets the newer app cleanly take over
        from older hotspot deployments without touching unrelated DHCP servers.
        """
        proc = Path("/proc")
        for entry in proc.iterdir():
            if not entry.name.isdigit():
                continue
            pid = int(entry.name)
            if pid == os.getpid():
                continue
            try:
                cmdline = (entry / "cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", "ignore")
            except Exception:
                continue
            if "dnsmasq" not in cmdline:
                continue
            conf_path = None
            try:
                parts = cmdline.split()
                for idx, token in enumerate(parts):
                    if token.startswith("--conf-file="):
                        conf_path = token.split("=", 1)[1]
                        break
                    if token == "--conf-file" and idx + 1 < len(parts):
                        conf_path = parts[idx + 1]
                        break
                if not conf_path:
                    continue
                conf_text = Path(conf_path).read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            referenced = False
            for line in conf_text.splitlines():
                line = line.strip()
                if line == f"interface={iface}" or line == f"listen-address={ip}":
                    referenced = True
                    break
            if referenced and self._dnsmasq_process_from_pid(pid):
                LOG.info("stopping conflicting dnsmasq pid=%s conf=%s", pid, conf_path)
                self.kill_pid(pid)
        try:
            self.dnsmasq_pid.unlink()
        except FileNotFoundError:
            pass

    # ------------------------------------------------------------------ nftables/iptables
    def purge_nat_rules(self):
        for table in ("nat", "filter"):
            r = run_cmd(["iptables", "-t", table, "-S"], timeout=15)
            if r.returncode != 0:
                continue
            for line in r.stdout.splitlines():
                if not line.startswith("-A "):
                    continue
                if f"--comment {COMMENT}" not in line and f'--comment "{COMMENT}"' not in line:
                    continue
                try:
                    args = shlex.split(line)
                except ValueError:
                    continue
                if not args:
                    continue
                args[0] = "-D"
                run_cmd(["iptables", "-t", table] + args, timeout=15)

    def nat_rules_present(self) -> bool:
        r = run_cmd(["iptables", "-t", "nat", "-S"], timeout=10)
        if r.returncode != 0:
            return False
        return any(f"--comment {COMMENT}" in line for line in r.stdout.splitlines())

    def add_nat_rules(self, iface: str, subnet: str, uplink_iface: str):
        r = run_cmd(["sysctl", "-w", "net.ipv4.ip_forward=1"], timeout=10)
        if r.returncode != 0:
            raise HotspotError("开启 IPv4 转发失败：" + self._redact(_clean(r.stderr or r.stdout)))

        commands = [
            ["iptables", "-t", "nat", "-A", "POSTROUTING", "-s", subnet, "-o", uplink_iface,
             "-m", "comment", "--comment", COMMENT, "-j", "MASQUERADE"],
            ["iptables", "-I", "FORWARD", "1", "-i", iface, "-o", uplink_iface,
             "-m", "comment", "--comment", COMMENT, "-j", "ACCEPT"],
            ["iptables", "-I", "FORWARD", "1", "-i", uplink_iface, "-o", iface,
             "-m", "conntrack", "--ctstate", "RELATED,ESTABLISHED",
             "-m", "comment", "--comment", COMMENT, "-j", "ACCEPT"],
        ]
        for cmd in commands:
            result = run_cmd(cmd, timeout=15)
            if result.returncode != 0:
                raise HotspotError("添加网络转发规则失败：" + self._redact(_clean(result.stderr or result.stdout)))

    # ------------------------------------------------------------------ hotspot lifecycle
    def _redact(self, text: str) -> str:
        password = (self.config or {}).get("password")
        if isinstance(password, str) and len(password) >= 4 and text:
            text = text.replace(password, "***")
        return text

    def _teardown_locked(self, remove_profile: bool = False):
        self.stop_own_hostapd()
        self.stop_own_dnsmasq()
        run_cmd(["nmcli", "connection", "down", PROFILE], timeout=25)
        self.purge_nat_rules()
        if remove_profile:
            run_cmd(["nmcli", "connection", "delete", PROFILE], timeout=25)
        iface = self.state.get("iface") or self.config.get("iface")
        if iface and Path(f"/sys/class/net/{iface}").exists():
            run_cmd(["nmcli", "device", "set", iface, "managed", "yes"], timeout=15)
            run_cmd(["systemctl", "start", "wpa_supplicant"], timeout=20)
        self.state = {"active": False}
        self.save_state()

    def stop(self, remove_profile: bool = False):
        with self.lock:
            LOG.info("stopping hotspot (remove_profile=%s)", remove_profile)
            self._teardown_locked(remove_profile=remove_profile)

    def cleanup(self, remove_profile: bool = True):
        with self.lock:
            self._teardown_locked(remove_profile=remove_profile)
            try:
                self.helper_socket.unlink()
            except FileNotFoundError:
                pass

    def _release_wifi_iface(self, iface: str):
        """Release the selected Wi-Fi netdev from NM/wpa_supplicant for hostapd."""
        self._stop_conflicting_connections(iface)
        run_cmd(["nmcli", "connection", "down", PROFILE], timeout=25)
        run_cmd(["nmcli", "connection", "delete", PROFILE], timeout=25)
        run_cmd(["nmcli", "device", "set", iface, "managed", "no"], timeout=15)
        # NetworkManager keeps wpa_supplicant alive even when the device is
        # unmanaged; hostapd needs exclusive control of the nl80211 interface.
        run_cmd(["systemctl", "stop", "wpa_supplicant"], timeout=20)

    def _start_hostapd(self, iface: str, cfg: dict):
        """Start a pure WPA2-PSK/AES AP.

        NetworkManager's AP mode on fnOS advertises WPA-PSK + WPA-PSK-SHA256
        + SAE in one RSN IE. iPhone and macOS clients try WPA3/SAE and never
        complete the handshake. hostapd with an explicit WPA-PSK-only config
        fixes that.
        """
        if not Path(HOSTAPD).exists():
            raise HotspotError("系统缺少 hostapd，无法启动 WPA2 热点")
        hw_mode = "g" if cfg["band"] == "bg" else "a"
        self.hostapd_ctrl.mkdir(parents=True, exist_ok=True)
        conf = "\n".join([
            f"interface={iface}",
            "driver=nl80211",
            f"ctrl_interface={self.hostapd_ctrl}",
            f"ssid={cfg['ssid']}",
            f"hw_mode={hw_mode}",
            f"channel={cfg['channel']}",
            "ieee80211n=1",
            "wpa=2",
            "wpa_key_mgmt=WPA-PSK",
            "wpa_pairwise=CCMP",
            "rsn_pairwise=CCMP",
            f"wpa_passphrase={cfg['password']}",
            "ieee80211w=0",
            "auth_algs=1",
            "wmm_enabled=1",
            "macaddr_acl=0",
            "ignore_broadcast_ssid=0",
            "beacon_int=100",
            "dtim_period=2",
            "",
        ])
        self.hostapd_conf.write_text(conf, encoding="utf-8")
        try:
            self.hostapd_conf.chmod(0o600)
        except OSError:
            pass
        for path in (self.hostapd_pid, self.hostapd_log):
            try:
                path.unlink()
            except FileNotFoundError:
                pass

        iface_obj = ipaddress.ip_interface(cfg["subnet"])
        run_cmd(["ip", "addr", "flush", "dev", iface], timeout=15)
        run_cmd(["ip", "addr", "add", str(iface_obj), "dev", iface], timeout=15)
        run_cmd(["ip", "link", "set", iface, "up"], timeout=15)

        result = run_cmd(
            [HOSTAPD, "-B", "-P", str(self.hostapd_pid), "-f", str(self.hostapd_log), str(self.hostapd_conf)],
            timeout=25,
        )
        if result.returncode != 0:
            detail = ""
            try:
                detail = _clean(self.hostapd_log.read_text(encoding="utf-8", errors="ignore"))
            except OSError:
                pass
            raise HotspotError("启动 hostapd 失败：" + self._redact(detail or _clean(result.stderr or result.stdout)))

        deadline = time.time() + 6
        while time.time() < deadline:
            if self.own_hostapd_pid():
                try:
                    log_text = self.hostapd_log.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    log_text = ""
                if "AP-ENABLED" in log_text:
                    LOG.info("hostapd AP enabled on %s (WPA2-PSK/AES)", iface)
                    return
            time.sleep(0.2)
        self.stop_own_hostapd()
        detail = ""
        try:
            detail = _clean(self.hostapd_log.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            pass
        raise HotspotError("hostapd 未能启用 AP：" + self._redact(detail or "无日志"))

    def _start_nm_ap(self, iface: str, cfg: dict):
        """Fallback for images without hostapd, using NetworkManager's AP mode.

        This is intentionally WPA2-PSK-only as well. It is a compatibility
        path, not the preferred path: some NetworkManager versions advertise
        WPA2/WPA3 transition in one RSN IE, so hostapd remains preferred.
        """
        iface_obj = ipaddress.ip_interface(cfg["subnet"])
        band = "bg" if cfg["band"] == "bg" else "a"
        run_cmd(["nmcli", "device", "set", iface, "managed", "yes"], timeout=15)
        run_cmd(["systemctl", "start", "wpa_supplicant"], timeout=20)
        run_cmd(["nmcli", "connection", "delete", PROFILE], timeout=20)
        add = run_cmd([
            "nmcli", "connection", "add",
            "type", "wifi",
            "ifname", iface,
            "con-name", PROFILE,
            "autoconnect", "no",
            "802-11-wireless.ssid", cfg["ssid"],
        ], timeout=20)
        if add.returncode != 0:
            raise HotspotError("创建兼容热点配置失败：" + self._redact(_clean(add.stderr or add.stdout)))

        modify = run_cmd([
            "nmcli", "connection", "modify", PROFILE,
            "802-11-wireless.mode", "ap",
            "802-11-wireless.band", band,
            "802-11-wireless.channel", str(cfg["channel"]),
            "802-11-wireless-security.key-mgmt", "wpa-psk",
            "802-11-wireless-security.proto", "rsn",
            "802-11-wireless-security.pairwise", "ccmp",
            "802-11-wireless-security.group", "ccmp",
            "802-11-wireless-security.pmf", "disable",
            "ipv4.method", "manual",
            "ipv4.addresses", str(iface_obj),
            "ipv6.method", "disabled",
            "connection.autoconnect", "no",
        ], timeout=20)
        if modify.returncode != 0:
            raise HotspotError("配置兼容热点失败：" + self._redact(_clean(modify.stderr or modify.stdout)))

        activate = run_cmd(["nmcli", "connection", "up", PROFILE], timeout=35)
        if activate.returncode != 0:
            detail = self._redact(_clean(activate.stderr or activate.stdout))
            raise HotspotError("NetworkManager 启用热点失败：" + detail)
        deadline = time.time() + 5
        while time.time() < deadline:
            if self.nm_profile_active():
                LOG.info("NetworkManager AP enabled on %s (WPA2-PSK/AES)", iface)
                return
            time.sleep(0.2)
        raise HotspotError("NetworkManager 热点未进入活动状态")

    def _start_dnsmasq(self, iface: str, cfg: dict, gateway: str | None):
        iface_obj = ipaddress.ip_interface(cfg["subnet"])
        network = iface_obj.network
        ip = str(iface_obj.ip)
        dns = gateway or "223.5.5.5"
        dhcp_start = str(network.network_address + 10)
        dhcp_end = str(network.broadcast_address - 1)
        netmask = "255.255.255.0"
        conf = "\n".join([
            "port=0",
            "bind-interfaces",
            "except-interface=lo",
            f"interface={iface}",
            f"listen-address={ip}",
            "dhcp-authoritative",
            f"dhcp-range={dhcp_start},{dhcp_end},{netmask},1h",
            f"dhcp-option=option:router,{ip}",
            f"dhcp-option=option:dns-server,{dns}",
            f"pid-file={self.dnsmasq_pid}",
            f"dhcp-leasefile={self.dnsmasq_leases}",
            f"log-facility={self.dnsmasq_log}",
            "",
        ])
        self.dnsmasq_conf.write_text(conf, encoding="utf-8")
        try:
            self.dnsmasq_pid.unlink()
        except FileNotFoundError:
            pass
        result = run_cmd([DNSMASQ, f"--conf-file={self.dnsmasq_conf}"], timeout=15)
        if result.returncode != 0:
            raise HotspotError("启动 DHCP 服务失败：" + self._redact(_clean(result.stderr or result.stdout)))
        deadline = time.time() + 3
        while time.time() < deadline:
            if self.own_dnsmasq_pid():
                LOG.info("dnsmasq started on %s (%s)", iface, ip)
                return ip
            time.sleep(0.15)
        raise HotspotError("DHCP 服务启动后未检测到进程")

    def _stop_conflicting_connections(self, iface: str):
        for name in self.nm_active_wifi_connections(iface):
            LOG.info("taking down existing Wi-Fi connection %s on %s", name, iface)
            run_cmd(["nmcli", "connection", "down", name], timeout=25)

    def start(self, raw: dict | None = None) -> dict:
        with self.lock:
            previous_cfg = dict(self.config)
            if raw is not None:
                cfg = self.validate_config(raw, self.config)
                self.save_config(cfg)
            else:
                cfg = self.validate_config(None, self.config)
            if not self.config_path.exists():
                self.save_config(cfg)

            LOG.info("starting hotspot ssid=%s band=%s channel=%s", cfg["ssid"], cfg["band"], cfg["channel"])

            iface = None
            try:
                # Start clean and remove anything we previously created.
                self._teardown_locked()
                iface = self.detect_wifi_iface(cfg.get("iface"))
                caps = self.wifi_caps(iface)
                if caps.get("ap") is False:
                    raise HotspotError(f"无线网卡 {iface} 不支持 AP 模式")

                available = set(caps.get("channels", {}).get(cfg["band"], set()))
                if not available:
                    label = BAND_LABEL.get(cfg["band"], cfg["band"])
                    raise HotspotError(f"无线网卡 {iface} 当前没有可用的 {label} AP 信道")

                # The channel offered by the UI may not exist after moving the
                # card between machines or changing the regulatory domain.
                if cfg["channel"] not in available:
                    cfg = dict(cfg)
                    cfg["channel"] = sorted(available)[0]
                    self.save_config(cfg)
                    LOG.info("channel %s unavailable on %s; selected %s", previous_cfg.get("channel"), iface, cfg["channel"])

                self._stop_conflicting_connections(iface)
                iface_obj = ipaddress.ip_interface(cfg["subnet"])
                hotspot_ip = str(iface_obj.ip)
                self.stop_conflicting_dnsmasq(iface, hotspot_ip)

                # hostapd gives us a deliberately narrow WPA2-PSK/AES RSN IE,
                # which is what older phones and macOS accept. It is preferred
                # when the image ships it, but not every fnOS image does.
                mode = "hostapd"
                if Path(HOSTAPD).exists():
                    self._release_wifi_iface(iface)
                    try:
                        self._start_hostapd(iface, cfg)
                    except Exception as exc:
                        detail = self._redact(str(exc))
                        LOG.error("hostapd start failed: %s", detail)
                        try:
                            self._start_nm_ap(iface, cfg)
                            mode = "networkmanager"
                            LOG.warning("hostapd unavailable for this card; using NetworkManager AP fallback")
                        except Exception as nm_exc:
                            if cfg["band"] == "a":
                                raise HotspotError("5 GHz 热点启动失败：当前网卡或系统监管配置不允许 5 GHz AP，请改用 2.4 GHz。")
                            raise HotspotError("启动 Wi-Fi 热点失败：" + detail + "；兼容模式也失败：" + self._redact(str(nm_exc)))
                else:
                    LOG.warning("hostapd not found; trying NetworkManager AP fallback")
                    self._start_nm_ap(iface, cfg)
                    mode = "networkmanager"

                uplink = self.get_uplink(exclude=iface)
                gateway = uplink["gateway"] if uplink else None

                self._start_dnsmasq(iface, cfg, gateway)

                if uplink:
                    self.add_nat_rules(iface, str(iface_obj.network), uplink["iface"])
                    LOG.info("internet sharing enabled via %s", uplink["iface"])
                else:
                    LOG.warning("no default uplink found; hotspot is local-only")

                self.state = {
                    "active": True,
                    "iface": iface,
                    "uplink": uplink["iface"] if uplink else None,
                    "gateway": gateway,
                    "ip": hotspot_ip,
                    "subnet": str(iface_obj.network),
                    "profile": mode,
                    "mode": mode,
                    "started_at": int(time.time()),
                }
                self.save_state()
                return self.status()
            except Exception:
                LOG.exception("hotspot start failed")
                # Clean up any partially created resources.
                try:
                    self._teardown_locked()
                except Exception:
                    LOG.exception("cleanup after failed start failed")
                if self.config != previous_cfg:
                    try:
                        self.save_config(previous_cfg)
                        LOG.info("restored previous config after failed start")
                    except Exception:
                        LOG.exception("failed to restore previous config")
                raise

    # ------------------------------------------------------------------ status
    def parse_clients(self) -> list[dict]:
        if not self.dnsmasq_leases.exists():
            return []
        clients = []
        now = time.time()
        try:
            lines = self.dnsmasq_leases.read_text(encoding="utf-8", errors="ignore").splitlines()
        except Exception:
            return []
        for line in lines:
            parts = line.split()
            if len(parts) < 3:
                continue
            try:
                expiry = int(parts[0])
            except ValueError:
                continue
            if expiry != 0 and expiry < now:
                continue
            host = parts[3] if len(parts) > 3 and parts[3] != "*" else ""
            clients.append({
                "mac": parts[1],
                "ip": parts[2],
                "hostname": host,
                "expiry": expiry,
            })
        clients.sort(key=lambda item: tuple(int(x) for x in item["ip"].split(".") if x.isdigit()))
        return clients

    def is_active(self) -> bool:
        if not self.state.get("active"):
            return False
        mode = self.state.get("mode") or self.state.get("profile") or "hostapd"
        if mode == "networkmanager":
            started = self.nm_profile_active()
        else:
            started = bool(self.own_hostapd_pid())
        return started and self.own_dnsmasq_pid() is not None

    def wifi_interfaces(self) -> list[dict]:
        result: list[dict] = []
        for name in self.list_wifi_ifaces():
            try:
                caps = self.wifi_caps(name)
            except Exception:
                caps = {"ap": None, "channels": {"bg": set(), "a": set()}}
            channels = caps.get("channels", {})
            supported = [b for b in ("bg", "a") if channels.get(b)]
            result.append({
                "name": name,
                "ap": caps.get("ap"),
                "supported_bands": supported,
                "channels": {band: sorted(channels.get(band, set())) for band in ("bg", "a")},
                "source": caps.get("source"),
            })
        return result

    def status_locked(self) -> dict:
        iface = None
        try:
            iface = self.state.get("iface") or self.detect_wifi_iface(self.config.get("iface"))
        except Exception:
            iface = self.state.get("iface") or self.config.get("iface") or ""
        caps = self.wifi_caps(iface) if iface else {"ap": None, "channels": {"bg": set(), "a": set()}}
        channels = caps.get("channels", {})
        active = self.is_active()
        uplink = self.get_uplink(exclude=iface if active else None)
        clients = self.parse_clients() if active else []
        internet = bool(active and uplink and self.nat_rules_present())
        cfg = self.config or self._default_config()
        supported_bands = [band for band in ("bg", "a") if channels.get(band)]

        return {
            "active": active,
            "ssid": cfg.get("ssid"),
            "password": cfg.get("password"),
            "band": cfg.get("band"),
            "channel": cfg.get("channel"),
            "auto_start": bool(cfg.get("auto_start")),
            "subnet": cfg.get("subnet", DEFAULT_SUBNET),
            "iface": iface,
            "iface_preferred": cfg.get("iface", ""),
            "interfaces": self.wifi_interfaces(),
            "uplink": uplink["iface"] if uplink else None,
            "gateway": uplink["gateway"] if uplink else None,
            "ip": str(ipaddress.ip_interface(cfg.get("subnet", DEFAULT_SUBNET)).ip),
            "internet": internet,
            "clients": clients,
            "client_count": len(clients),
            "supported_bands": supported_bands,
            "channels": {
                "bg": sorted(channels.get("bg", set())),
                "a": sorted(channels.get("a", set())),
            },
            "mode": self.state.get("mode") or self.state.get("profile") or "hostapd",
            "dependencies": {
                "hostapd": Path(HOSTAPD).exists(),
                "dnsmasq": Path(DNSMASQ).exists(),
                "nmcli": shutil.which("nmcli") is not None,
                "iptables": shutil.which("iptables") is not None,
                "iw": shutil.which("iw") is not None,
            },
            "service": "running" if active else "stopped",
            "started_at": self.state.get("started_at"),
        }

    def status(self) -> dict:
        with self.lock:
            try:
                return self.status_locked()
            except Exception as exc:
                LOG.exception("status failed")
                raise HotspotError("读取热点状态失败：" + self._redact(str(exc)))

    def save_config_from_ui(self, raw: dict) -> dict:
        with self.lock:
            if self.is_active():
                raise HotspotError("请先关闭热点，再修改配置")
            cfg = self.validate_config(raw, self.config)
            self.save_config(cfg)
            return {"saved": True, "message": "配置已保存"}

    def refresh_uplink(self):
        if not self.state.get("active"):
            return
        try:
            up = self.get_uplink(exclude=self.state.get("iface"))
        except Exception:
            return
        if not up or up["iface"] == self.state.get("iface"):
            return
        old = self.state.get("uplink")
        if old == up["iface"]:
            return
        LOG.info("uplink changed from %s to %s; updating NAT", old, up["iface"])
        self.purge_nat_rules()
        iface_obj = ipaddress.ip_interface(self.state.get("subnet") or self.config.get("subnet", DEFAULT_SUBNET))
        self.add_nat_rules(self.state.get("iface"), str(iface_obj.network), up["iface"])
        self.state["uplink"] = up["iface"]
        self.state["gateway"] = up.get("gateway")
        self.save_state()

    # ------------------------------------------------------------------ RPC dispatch
    def dispatch(self, action: str, params: dict):
        if action == "status":
            return {"ok": True, "data": self.status()}
        if action == "start":
            data = self.start(params)
            return {"ok": True, "data": data}
        if action == "stop":
            self.stop()
            return {"ok": True, "data": self.status()}
        if action == "save_config":
            data = self.save_config_from_ui(params)
            return {"ok": True, "data": data}
        raise HotspotError("未知操作")


class HelperRequestHandler(socketserver.StreamRequestHandler):
    manager: HotspotManager = None  # type: ignore

    def handle(self):
        line = self.rfile.readline(128 * 1024)
        if not line:
            return
        try:
            request = json.loads(line.decode("utf-8"))
            action = request.get("action", "")
            params = request.get("params") or {}
            response = self.manager.dispatch(action, params)
        except HotspotError as exc:
            response = {"ok": False, "error": str(exc)}
        except Exception as exc:
            LOG.exception("unexpected helper error")
            response = {"ok": False, "error": "内部错误：" + _safe_name(exc)}
        try:
            self.wfile.write((json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8"))
            self.wfile.flush()
        except Exception:
            pass


class ThreadingUnixServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True


def start_background_workers(manager: HotspotManager):
    def auto_start_worker():
        if not manager.config.get("auto_start"):
            return
        if manager.stop_event.wait(2.0):
            return
        try:
            with manager.lock:
                if manager.stop_event.is_set() or manager.is_active():
                    return
                if not manager.config.get("auto_start"):
                    return
                LOG.info("auto-starting hotspot")
                manager.start(None)
        except Exception:
            LOG.exception("auto-start failed")

    def monitor_worker():
        while not manager.stop_event.wait(10.0):
            try:
                with manager.lock:
                    if not manager.state.get("active"):
                        continue
                    manager.refresh_uplink()
            except Exception:
                LOG.exception("monitor failed")

    threading.Thread(target=auto_start_worker, daemon=True, name="auto-start").start()
    threading.Thread(target=monitor_worker, daemon=True, name="uplink-monitor").start()


def main():
    parser = argparse.ArgumentParser(description="fnwifi privileged helper")
    parser.add_argument("--etc", required=True)
    parser.add_argument("--var", required=True)
    parser.add_argument("--uid", type=int, default=None)
    parser.add_argument("--gid", type=int, default=None)
    parser.add_argument("--cleanup", action="store_true")
    parser.add_argument("--remove-profile", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stderr,
    )

    manager = HotspotManager(
        args.etc,
        args.var,
        uid=args.uid,
        gid=args.gid,
        create_config=not args.cleanup,
    )

    if args.cleanup:
        manager.cleanup(remove_profile=args.remove_profile)
        return 0

    HelperRequestHandler.manager = manager

    try:
        manager.helper_socket.unlink()
    except FileNotFoundError:
        pass

    server = ThreadingUnixServer(str(manager.helper_socket), HelperRequestHandler)
    os.chmod(manager.helper_socket, 0o660)
    if args.uid is not None and args.gid is not None:
        os.chown(manager.helper_socket, args.uid, args.gid)
    LOG.info("helper listening on %s", manager.helper_socket)

    thread = threading.Thread(target=server.serve_forever, daemon=True, name="rpc-server")
    thread.start()

    def request_stop(signum, frame):
        LOG.info("received signal %s, shutting down", signum)
        manager.stop_event.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    start_background_workers(manager)

    while not manager.stop_event.wait(0.5):
        pass

    try:
        server.shutdown()
    except Exception:
        pass
    try:
        server.server_close()
    except Exception:
        pass
    try:
        manager.stop_event.set()
        manager.stop(remove_profile=False)
    except Exception:
        LOG.exception("shutdown cleanup failed")
    try:
        os.chmod(manager.state_path, 0o600)
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
