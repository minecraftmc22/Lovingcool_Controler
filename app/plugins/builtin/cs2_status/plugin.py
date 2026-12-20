"""Counter-Strike 2 状态检测插件。

1. 进程检测:psutil 轮询 `cs2.exe` 是否在运行(传感器 `plugin.cs2.running` + 状态画面)。
2. Game State Integration(可选,无需任何依赖):在本机 127.0.0.1:31990 接收 CS2 推送的状态
   JSON,读取地图、回合、比分、生命值、护甲、金钱、击杀/死亡。
   把同目录的 `gamestate_integration_llk_usb.cfg` 复制到 CS2 安装目录的
   `...\\Counter-Strike Global Offensive\\game\\csgo\\cfg\\`,重启游戏后生效。
   端口可用环境变量 `LLK_CS2_GSI_PORT` 覆盖(同时改 cfg 里的 uri)。
3. 画面源「CS2 状态」:把这状态画成一张卡片推到屏幕上(未运行 / 正在运行 / 对局数据三态)。
"""
from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import psutil
from PIL import Image, ImageDraw, ImageFont

log = logging.getLogger("llk_plugins.cs2_status")

DEFAULT_GSI_PORT = 31990
STALE_GIS = 30.0            # 超过这么久没收到 GSI 数据就当作过期(cfg 里 heartbeat 10 秒)

MAP_NAMES = {
    "de_dust2": "Dust II", "de_mirage": "Mirage", "de_inferno": "Inferno", "de_nuke": "Nuke",
    "de_overpass": "Overpass", "de_ancient": "Ancient", "de_anubis": "Anubis", "de_vertigo": "Vertigo",
    "de_train": "Train", "de_cache": "Cache", "de_cbble": "Cobblestone", "de_shortdust": "Short Dust",
    "de_lake": "Lake", "de_safehouse": "Safehouse", "de_stmarc": "St. Marc", "de_sugarcane": "Sugarcane",
    "de_bank": "Bank", "de_italy": "Italy", "de_office": "Office", "cs_office": "Office",
    "de_aztec": "Aztec", "de_dust": "Dust", "de_assault": "Assault", "de_militia": "Militia",
}
PHASE_NAMES = {
    "warmup": "热身", "live": "进行中", "freezetime": "购买阶段", "gameover": "对局结束",
    "intermission": "半场休息", "timeout": "暂停",
}

# 画面配色
BG = (12, 19, 34)
CARD = (22, 32, 52)
CARD_LINE = (36, 50, 76)
TEXT = (255, 255, 255)
SUB = (150, 164, 190)
DIM = (104, 118, 144)
GREEN = (108, 203, 95)
BLUE = (76, 194, 255)
ORANGE = (255, 179, 0)
RED = (255, 107, 107)


# --------------------------------------------------------------------------- 进程与状态
def _detect_cs2() -> bool:
    try:
        for p in psutil.process_iter(["name"]):
            try:
                name = p.info.get("name") or ""
            except psutil.Error:
                continue
            if str(name).lower() == "cs2.exe":
                return True
    except Exception as e:                      # 枚举进程失败:当作没运行,下轮再试
        log.debug("枚举进程失败: %s", e)
    return False


class Cs2State:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.running = False
        self.checked_at = 0.0
        self.gsi: dict = {}
        self.gsi_at = 0.0
        self.gsi_error: str | None = None
        self.port: int | None = None
        self.last_round: dict = {}          # 最近一个已结束回合的 {round, team, reason}
        self.last_round_mvp: dict = {}      # 最近一个回合的回合 MVP {round, name, team, mvps, key}
        self._mvp_baseline: dict[str, int] = {}   # 上一拍各玩家 match_stats.mvps(用于检测回合结束时的 +1)
        self.end_started_at: float | None = None   # 本局进入 gameover 的时刻(用于 MVP 弹窗动画)

    def is_running(self) -> bool:
        now = time.monotonic()
        with self.lock:
            if self.checked_at and now - self.checked_at < 0.5:
                return self.running
        running = _detect_cs2()
        with self.lock:
            self.running, self.checked_at = running, now
        return running

    def set_gsi(self, payload: dict) -> None:
        # 记下"最近一个已结束回合"的胜方与原因,供对局结束画面在没有 map.round_wins 时兜底
        phase = str(_dig(payload, "map", "phase") or "").lower()
        round_obj = payload.get("round")
        rphase = str(round_obj.get("phase") or "").lower() if isinstance(round_obj, dict) else ""
        round_no = _as_int(_dig(payload, "map", "round"))
        last = None
        if isinstance(round_obj, dict):
            win_team = round_obj.get("win_team")
            if win_team or rphase == "over":
                reason = None
                rw = _dig(payload, "map", "round_wins")
                if isinstance(rw, dict) and round_no is not None:
                    reason = rw.get(str(round_no))
                last = {"round": round_no, "team": str(win_team).upper() if win_team else None, "reason": reason}
        counts = _collect_mvp_counts(payload)
        with self.lock:
            prev_phase = str(_dig(self.gsi, "map", "phase") or "").lower()
            self.gsi, self.gsi_at = payload, time.time()
            if phase in ENDED_PHASES:
                if prev_phase not in ENDED_PHASES or self.end_started_at is None:
                    self.end_started_at = time.time()       # 刚开始结束:启动 MVP 渐显动画
            else:
                self.end_started_at = None
            if phase == "warmup":
                self.last_round = {}
            elif last is not None:
                self.last_round = last
            # ---- 每回合 MVP:对比玩家累计 match_stats.mvps 的增量
            baseline = self._mvp_baseline
            if phase in ENDED_PHASES or phase == "warmup" or (round_no is not None and round_no <= 0):
                self.last_round_mvp = {}
                self._mvp_baseline = {k: v["mvps"] for k, v in counts.items()}
            elif counts:
                if baseline:
                    best = None
                    for key, info in counts.items():
                        prev = baseline.get(key)
                        if prev is None:
                            continue
                        delta = info["mvps"] - prev
                        if delta > 0 and (best is None or delta > best[0]
                                          or (delta == best[0] and info["mvps"] > best[1]["mvps"])):
                            best = (delta, info)
                    if best is not None:
                        info = best[1]
                        event_round = round_no
                        if rphase != "over" and rphase == "freezetime" and round_no and round_no > 1:
                            event_round = round_no - 1
                        self.last_round_mvp = {
                            "round": event_round, "name": info["name"], "team": info["team"],
                            "mvps": info["mvps"],
                            "key": f"{event_round}|{info['name']}|{info['mvps']}",
                        }
                self._mvp_baseline = {k: v["mvps"] for k, v in counts.items()}

    def snapshot(self) -> dict:
        with self.lock:
            return {"gsi": self.gsi, "gsi_at": self.gsi_at, "gsi_error": self.gsi_error, "port": self.port,
                    "last_round": dict(self.last_round), "last_round_mvp": dict(self.last_round_mvp),
                    "end_started_at": self.end_started_at}


def _as_int(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        try:
            return int(float(v))
        except (TypeError, ValueError):
            return None


def _as_float(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _team_label(raw) -> str:
    if isinstance(raw, str):
        t = raw.strip().upper()
        return t if t in ("CT", "T") else ""
    if isinstance(raw, dict):
        t = str(raw.get("side") or "").strip().upper()
        return t if t in ("CT", "T") else ""
    return ""


def _collect_mvp_counts(gsi: dict) -> dict:
    """收集本机玩家与 allplayers 里各玩家的累计 match_stats.mvps。"""
    out: dict[str, dict] = {}
    if not isinstance(gsi, dict):
        return out
    p = gsi.get("player")
    if isinstance(p, dict):
        ms = p.get("match_stats")
        m = _as_int(ms.get("mvps")) if isinstance(ms, dict) else None
        if m is not None:
            name = str(p.get("name") or "").strip() or "本机玩家"
            key = str(p.get("steamid") or name)
            out[key] = {"name": name, "team": _team_label(p.get("team")), "mvps": m}
    allp = gsi.get("allplayers")
    if isinstance(allp, dict):
        for sid, ap in allp.items():
            if not isinstance(ap, dict):
                continue
            ms = ap.get("match_stats")
            m = _as_int(ms.get("mvps")) if isinstance(ms, dict) else None
            if m is None:
                continue
            name = str(ap.get("name") or sid).strip()
            out[str(sid)] = {"name": name, "team": _team_label(ap.get("team")), "mvps": m}
    return out


def _live_gsi_ctx(state: Cs2State):
    """返回 (gsi, snap, now);游戏没在跑 / 没有数据 / 数据过期时 gsi 为 None。"""
    now = time.time()
    if not state.is_running():
        return None, state.snapshot(), now
    snap = state.snapshot()
    gsi = snap["gsi"]
    if not gsi or (now - snap["gsi_at"]) > STALE_GIS:
        return None, snap, now
    return gsi, snap, now


def _live_gsi(state: Cs2State):
    """返回 (gsi, snap);游戏没在跑 / 没有数据 / 数据过期时 gsi 为 None。"""
    gsi, snap, _now = _live_gsi_ctx(state)
    return gsi, snap


def _gsi_value(state: Cs2State, *path, require_running: bool = True):
    """取 GSI 里的数值;游戏没在跑 / 没收到数据 / 数据过期 / 字段缺失都返回 None。"""
    if require_running:
        gsi, _ = _live_gsi(state)
    else:
        snap = state.snapshot()
        gsi = snap["gsi"] if snap["gsi"] and (time.time() - snap["gsi_at"]) <= STALE_GIS else None
    if not isinstance(gsi, dict):
        return None
    cur = gsi
    for key in path:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    if cur is None or isinstance(cur, bool):
        return None
    try:
        return float(cur)
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------- GSI HTTP 接收
def _gsi_port() -> int:
    raw = os.environ.get("LLK_CS2_GSI_PORT")
    if raw is None or raw == "":
        return DEFAULT_GSI_PORT
    try:
        port = int(raw)
        if 0 <= port <= 65535:
            return port
    except ValueError:
        pass
    log.warning("LLK_CS2_GSI_PORT=%r 无效,使用默认 %s", raw, DEFAULT_GSI_PORT)
    return DEFAULT_GSI_PORT


def _make_handler(state: Cs2State):
    class Handler(BaseHTTPRequestHandler):
        timeout = 5.0

        def log_message(self, fmt, *args):       # 静默:GSI 会频繁推送
            pass

        def log_error(self, fmt, *args):
            pass

        def _send(self, code: int, text: str = "ok") -> None:
            body = text.encode("utf-8")
            try:
                self.send_response(code)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass

        def do_POST(self):
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if length <= 0 or length > 256 * 1024:
                self._send(413, "bad length")
                return
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8", "replace"))
            except (OSError, ValueError):
                self._send(400, "bad json")
                return
            if not isinstance(payload, dict):
                self._send(400, "bad payload")
                return
            state.set_gsi(payload)
            self._send(200)

        def do_GET(self):
            self._send(200, "Lovingcool_Controler Counter-Strike 2 GSI endpoint")

    return Handler


def _start_gsi(state: Cs2State):
    port = _gsi_port()
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), _make_handler(state))
    except OSError as e:
        state.gsi_error = f"无法监听 127.0.0.1:{port}({e.strerror or e})"
        log.warning("CS2 GSI %s", state.gsi_error)
        return None
    server.daemon_threads = True
    state.port = server.server_address[1]
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.2},
                     name="llk-cs2-gsi", daemon=True).start()
    log.info("CS2 GSI 监听 http://127.0.0.1:%s/", state.port)
    return server


# --------------------------------------------------------------------------- 画面
_FONT_CACHE: dict[tuple[int, bool, bool], object] = {}


def _font(size: int, *, bold: bool = False, latin: bool = False):
    """中文字体用微软雅黑,纯拉丁/数字用 Segoe UI;缺失时退回 Pillow 默认字体。"""
    size = max(6, int(size))
    key = (size, bold, latin)
    hit = _FONT_CACHE.get(key)
    if hit is not None:
        return hit
    if latin:
        names = [r"C:\Windows\Fonts\seguisb.ttf" if bold else r"C:\Windows\Fonts\segoeui.ttf",
                 r"C:\Windows\Fonts\msyhbd.ttc" if bold else r"C:\Windows\Fonts\msyh.ttc"]
    else:
        names = [r"C:\Windows\Fonts\msyhbd.ttc" if bold else r"C:\Windows\Fonts\msyh.ttc",
                 r"C:\Windows\Fonts\simhei.ttf"]
    font = None
    for path in names:
        try:
            if os.path.isfile(path):
                font = ImageFont.truetype(path, size)
                break
        except OSError:
            continue
    if font is None:
        try:
            font = ImageFont.load_default(size=size)
        except TypeError:                       # 旧版 Pillow
            font = ImageFont.load_default()
    _FONT_CACHE[key] = font
    return font


def _dig(data, *path):
    cur = data
    for key in path:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    return cur


def _map_name(raw) -> str:
    if not raw:
        return "未知地图"
    key = str(raw).strip().replace("\\", "/")
    low = key.lower()
    if low in MAP_NAMES:
        return MAP_NAMES[low]
    if "/" in key:                              # 创意工坊:workshop/123/地图名
        key = key.rsplit("/", 1)[-1]
        if key.lower() in MAP_NAMES:
            return MAP_NAMES[key.lower()]
    low = key.lower()
    if low.startswith(("de_", "cs_", "ar_", "dz_")):
        key = key[3:]
    return key.replace("_", " ").title()


def _phase_name(raw) -> str:
    if not raw:
        return "对局中"
    key = str(raw).lower()
    return PHASE_NAMES.get(key, str(raw))


def _fmt(value, digits: int = 0) -> str:
    if value is None:
        return "--"
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return "--"


# --------------------------------------------------------------------------- 对局实时信息:地图 / 玩家 / 计时 / 炸弹 / 武器
WEAPON_NAMES = {
    "weapon_knife": "匕首", "weapon_knife_t": "匕首",
    "weapon_bayonet": "刺刀", "weapon_knife_karambit": "爪子刀", "weapon_knife_m9_bayonet": "M9 刺刀",
    "weapon_knife_flip": "折叠刀", "weapon_knife_gut": "穿肠刀", "weapon_knife_tactical": "猎杀者匕首",
    "weapon_knife_falchion": "弯刀", "weapon_knife_survival_bowie": "求生匕首", "weapon_knife_butterfly": "蝴蝶刀",
    "weapon_knife_push": "暗影双匕", "weapon_knife_ursus": "熊刀", "weapon_knife_gypsy_jackknife": "折刀",
    "weapon_knife_outdoor": "流浪者匕首", "weapon_knife_cord": "系绳匕首", "weapon_knife_canis": "求生匕首",
    "weapon_knife_skeleton": "骷髅匕首", "weapon_knife_kukri": "廓尔喀刀", "weapon_knife_stiletto": "短剑",
    "weapon_knife_widowmaker": "暗影双匕",
    "weapon_glock": "Glock-18", "weapon_usp_silencer": "USP-S", "weapon_hkp2000": "P2000",
    "weapon_p250": "P250", "weapon_fiveseven": "Five-SeveN", "weapon_tec9": "Tec-9",
    "weapon_cz75a": "CZ75-Auto", "weapon_deagle": "沙漠之鹰", "weapon_revolver": "R8 左轮",
    "weapon_elite": "双持贝瑞塔",
    "weapon_mp9": "MP9", "weapon_mac10": "MAC-10", "weapon_mp7": "MP7", "weapon_mp5sd": "MP5-SD",
    "weapon_ump45": "UMP-45", "weapon_p90": "P90", "weapon_bizon": "PP-野牛",
    "weapon_ak47": "AK-47", "weapon_m4a1": "M4A4", "weapon_m4a1_silencer": "M4A1-S",
    "weapon_famas": "FAMAS", "weapon_galilar": "Galil AR", "weapon_sg556": "SG 553", "weapon_aug": "AUG",
    "weapon_awp": "AWP", "weapon_ssg08": "SSG 08", "weapon_scar20": "SCAR-20", "weapon_g3sg1": "G3SG1",
    "weapon_nova": "Nova", "weapon_xm1014": "XM1014", "weapon_sawedoff": "截短霰弹枪", "weapon_mag7": "MAG-7",
    "weapon_m249": "M249", "weapon_negev": "内格夫", "weapon_taser": "宙斯 X27", "weapon_c4": "C4 炸弹",
    "weapon_flashbang": "闪光弹", "weapon_smokegrenade": "烟雾弹", "weapon_hegrenade": "高爆手雷",
    "weapon_molotov": "燃烧瓶", "weapon_incgrenade": "燃烧弹", "weapon_decoy": "诱饵弹",
    "weapon_healthshot": "医疗针", "weapon_shield": "防暴盾", "weapon_snowball": "雪球",
}
GRENADE_NAMES = {"weapon_flashbang", "weapon_smokegrenade", "weapon_hegrenade", "weapon_molotov",
                 "weapon_incgrenade", "weapon_decoy", "weapon_snowball"}
BOMB_STATE_NAMES = {
    "planted": "已下包", "planting": "正在下包", "defusing": "正在拆包",
    "defused": "已拆除", "exploded": "已爆炸", "dropped": "未下包(掉落)", "carried": "未下包",
}


def _weapon_label(raw) -> str | None:
    if raw is None:
        return None
    key = str(raw).strip().lower()
    if not key:
        return None
    if key in WEAPON_NAMES:
        return WEAPON_NAMES[key]
    if key.startswith("weapon_knife"):
        return "刀"
    name = key[len("weapon_"):] if key.startswith("weapon_") else key
    name = name.replace("_", " ").strip()
    if not name:
        return None
    return name.upper() if len(name) <= 4 else name.title()


def _weapon_entries(gsi):
    """解析 player.weapons(或 allplayers[steamid].weapons);没有 weapons 字段时返回 None。"""
    if not isinstance(gsi, dict):
        return None
    weapons = _dig(gsi, "player", "weapons")
    if not isinstance(weapons, dict):
        sid = _dig(gsi, "player", "steamid")
        if sid:
            weapons = _dig(gsi, "allplayers", str(sid), "weapons")
    if not isinstance(weapons, dict):
        return None
    rows = []
    for slot, item in weapons.items():
        if not isinstance(item, dict):
            continue
        raw = item.get("name")
        label = _weapon_label(raw)
        if not label:
            continue
        try:
            num = int(str(slot).rsplit("_", 1)[-1])
        except ValueError:
            num = 999
        rows.append((num, str(slot), {
            "name": str(raw).strip().lower(),
            "label": label,
            "type": str(item.get("type") or "").strip().lower(),
            "state": str(item.get("state") or "").strip().lower(),
            "ammo_clip": _as_int(item.get("ammo_clip")),
            "ammo_reserve": _as_int(item.get("ammo_reserve")),
        }))
    rows.sort(key=lambda r: (r[0], r[1]))
    return [r[2] for r in rows]


def _is_grenade(entry: dict) -> bool:
    return (entry.get("type") == "grenade" or entry.get("name") in GRENADE_NAMES
            or "grenade" in entry.get("name", ""))


def _grenade_counts(entries: list[dict]) -> tuple[list[str], dict[str, int]]:
    order: list[str] = []
    counts: dict[str, int] = {}
    for e in entries:
        if not _is_grenade(e):
            continue
        label = e["label"]
        if label not in counts:
            order.append(label)
            counts[label] = 0
        counts[label] += 1
    return order, counts


def _format_grenade_counts(order: list[str], counts: dict[str, int]) -> str:
    return "、".join(f"{label}×{counts[label]}" if counts[label] > 1 else label for label in order)


def _active_weapon_text(gsi) -> str | None:
    entries = _weapon_entries(gsi)
    if not entries:
        return None
    for e in entries:
        if e["state"] == "active":
            return e["label"]
    return None


def _grenades_text(gsi) -> str | None:
    entries = _weapon_entries(gsi)
    if entries is None:
        return None
    order, counts = _grenade_counts(entries)
    return _format_grenade_counts(order, counts) if order else "无道具"


def _weapons_text(gsi) -> str | None:
    entries = _weapon_entries(gsi)
    if entries is None:
        return None
    if not entries:
        return "无装备"
    parts = [e["label"] for e in entries if not _is_grenade(e)]
    order, counts = _grenade_counts(entries)
    if order:
        parts.append(_format_grenade_counts(order, counts))
    return " · ".join(parts) if parts else "无装备"


def _player_name(gsi) -> str | None:
    if not isinstance(gsi, dict):
        return None
    name = _dig(gsi, "player", "name")
    if not name:
        sid = _dig(gsi, "player", "steamid")
        if sid:
            name = _dig(gsi, "allplayers", str(sid), "name")
    if isinstance(name, str) and name.strip():
        return name.strip()
    return None


def _clock_text(seconds) -> str | None:
    if seconds is None:
        return None
    try:
        secs = max(0, int(math.ceil(float(seconds) - 1e-6)))
    except (TypeError, ValueError):
        return None
    return f"{secs // 60}:{secs % 60:02d}"


def _round_seconds(gsi, now: float, received_at: float) -> float | None:
    if not isinstance(gsi, dict):
        return None
    age = max(0.0, now - received_at) if received_at else 0.0
    pc = gsi.get("phase_countdowns")
    if isinstance(pc, dict):
        phase = str(pc.get("phase") or _dig(gsi, "round", "phase")
                    or _dig(gsi, "map", "phase") or "").lower()
        if phase in ("gameover", "over", "warmup", "intermission"):
            return None
        val = _as_float(pc.get("phase_ends_in"))
        if val is not None:
            return max(0.0, val - age)
    for path in (("round", "time_remaining"), ("round", "time_left"), ("round", "remaining"),
                 ("map", "round_time_remaining"), ("map", "time_remaining")):
        val = _as_float(_dig(gsi, *path))
        if val is not None:
            return max(0.0, val - age)
    return None


def _bomb_state(gsi) -> str | None:
    if not isinstance(gsi, dict):
        return None
    raw = _dig(gsi, "bomb", "state")
    if not raw or str(raw).lower() == "undefined":
        raw = _dig(gsi, "round", "bomb")
    if not raw:
        return None
    state = str(raw).strip().lower()
    return None if not state or state == "undefined" else state


def _bomb_status(gsi) -> str | None:
    if not isinstance(gsi, dict):
        return None
    state = _bomb_state(gsi)
    if state is None:
        return "未下包"
    return BOMB_STATE_NAMES.get(state, state)


def _bomb_seconds(gsi, now: float, received_at: float) -> float | None:
    if not isinstance(gsi, dict):
        return None
    state = _bomb_state(gsi)
    phase = str(_dig(gsi, "phase_countdowns", "phase") or "").lower()
    age = max(0.0, now - received_at) if received_at else 0.0
    if state in ("defused", "exploded"):
        return 0.0
    cd = _as_float(_dig(gsi, "bomb", "countdown"))
    if cd is None and phase in ("bomb", "defuse"):
        cd = _as_float(_dig(gsi, "phase_countdowns", "phase_ends_in"))
    if cd is None:
        return None
    if state not in ("planted", "planting", "defusing") and phase not in ("bomb", "defuse"):
        return None
    return max(0.0, cd - age)


def _bomb_summary(gsi, now: float, received_at: float) -> str | None:
    status = _bomb_status(gsi)
    if status is None:
        return None
    if _bomb_state(gsi) in ("planted", "planting", "defusing") or str(
            _dig(gsi, "phase_countdowns", "phase") or "").lower() in ("bomb", "defuse"):
        clock = _clock_text(_bomb_seconds(gsi, now, received_at))
        if clock:
            return f"{status} · {clock}"
    return status


def _map_name_value(state: Cs2State):
    gsi, _ = _live_gsi(state)
    if not isinstance(gsi, dict):
        return None
    raw = _dig(gsi, "map", "name")
    return _map_name(raw) if raw else None


def _player_name_value(state: Cs2State):
    gsi, _ = _live_gsi(state)
    return _player_name(gsi)


def _round_time_value(state: Cs2State):
    gsi, snap, now = _live_gsi_ctx(state)
    if gsi is None:
        return None
    return _round_seconds(gsi, now, snap.get("gsi_at") or 0.0)


def _round_time_text_value(state: Cs2State):
    return _clock_text(_round_time_value(state))


def _bomb_planted_value(state: Cs2State):
    gsi, _ = _live_gsi(state)
    if gsi is None:
        return None
    return 1.0 if _bomb_state(gsi) in ("planted", "planting", "defusing") else 0.0


def _bomb_time_value(state: Cs2State):
    gsi, snap, now = _live_gsi_ctx(state)
    if gsi is None:
        return None
    return _bomb_seconds(gsi, now, snap.get("gsi_at") or 0.0)


def _bomb_status_value(state: Cs2State):
    gsi, _ = _live_gsi(state)
    return _bomb_status(gsi)


def _bomb_time_text_value(state: Cs2State):
    return _clock_text(_bomb_time_value(state))


def _bomb_summary_value(state: Cs2State):
    gsi, snap, now = _live_gsi_ctx(state)
    if gsi is None:
        return None
    return _bomb_summary(gsi, now, snap.get("gsi_at") or 0.0)


def _weapon_active_value(state: Cs2State):
    gsi, _ = _live_gsi(state)
    return _active_weapon_text(gsi)


def _grenades_value(state: Cs2State):
    gsi, _ = _live_gsi(state)
    return _grenades_text(gsi)


def _weapons_value(state: Cs2State):
    gsi, _ = _live_gsi(state)
    return _weapons_text(gsi)


# --------------------------------------------------------------------------- 对局结束:胜方 / MVP / 原因
ENDED_PHASES = {"gameover", "over", "matchover", "postgame"}

# 对局结束时居中 MVP 弹窗的动画时序(秒)
POPUP_FADE_IN = 0.7
POPUP_HOLD = 3.6
POPUP_FADE_OUT = 0.8


def _popup_opacity(elapsed: float) -> float:
    """MVP 弹窗可见度 0~1:淡入 → 停留 → 淡出。"""
    if elapsed < 0:
        return 0.0
    if elapsed < POPUP_FADE_IN:
        return elapsed / POPUP_FADE_IN
    elapsed -= POPUP_FADE_IN
    if elapsed < POPUP_HOLD:
        return 1.0
    elapsed -= POPUP_HOLD
    if elapsed < POPUP_FADE_OUT:
        return 1.0 - elapsed / POPUP_FADE_OUT
    return 0.0


def _reason_text(code):
    """把 GSI 的回合结果代码(如 ct_win_defuse)翻成中文;不认识的原样返回。"""
    if not code:
        return None
    s = str(code).lower()
    if "defuse" in s:
        return "拆除炸弹"
    if "bomb" in s or "explode" in s:
        return "引爆炸弹"
    if "elimination" in s:
        return "歼灭对手"
    if "time" in s:
        return "耗尽时间"
    if "hostage" in s:
        return "解救人质"
    if "surrender" in s or "forfeit" in s:
        return "对手认输"
    return str(code)


def _music_kit_text(v):
    if isinstance(v, dict):
        for k in ("name", "music_kit_name", "id"):
            if v.get(k):
                return str(v[k])
        return None
    if isinstance(v, str) and v.strip():
        return v.strip()
    return None


def _pick_mvp(gsi: dict):
    """选本场 MVP:优先用 allplayers 里 match_stats.mvps 最多的玩家;没有 allplayers 时退回本机玩家。"""
    allp = gsi.get("allplayers") if isinstance(gsi, dict) else None
    cands = []
    if isinstance(allp, dict):
        for steamid, p in allp.items():
            if not isinstance(p, dict):
                continue
            ms = p.get("match_stats") if isinstance(p.get("match_stats"), dict) else {}
            mvps = _as_int(ms.get("mvps"))
            if mvps is None:
                continue
            cands.append({
                "name": str(p.get("name") or steamid),
                "mvps": mvps,
                "score": _as_int(ms.get("score")) or 0,
                "kills": _as_int(ms.get("kills")) or 0,
                "deaths": _as_int(ms.get("deaths")) or 0,
                "team": str(p.get("team") or ""),
                "music_kit": _music_kit_text(p.get("music_kit") or p.get("music_kit_name")),
                "source": "allplayers",
            })
    if cands:
        cands.sort(key=lambda c: (c["mvps"], c["score"], c["kills"], -c["deaths"]), reverse=True)
        best = cands[0]
        return best if best["mvps"] > 0 else None
    p = gsi.get("player") if isinstance(gsi, dict) else None
    if isinstance(p, dict):
        ms = p.get("match_stats") if isinstance(p.get("match_stats"), dict) else {}
        mvps = _as_int(ms.get("mvps"))
        if mvps is not None and mvps > 0:
            return {
                "name": str(p.get("name") or "本机玩家"),
                "mvps": mvps,
                "score": _as_int(ms.get("score")) or 0,
                "kills": _as_int(ms.get("kills")) or 0,
                "deaths": _as_int(ms.get("deaths")) or 0,
                "team": str(p.get("team") or ""),
                "music_kit": _music_kit_text(p.get("music_kit") or p.get("music_kit_name")),
                "source": "player",
            }
    return None


def _match_result(gsi: dict, last_round: dict | None = None):
    """对局结束(gameover)时返回 {winner, score_ct, score_t, mvp, reason, ...};否则返回 None。"""
    if not isinstance(gsi, dict):
        return None
    phase = str(_dig(gsi, "map", "phase") or "").lower()
    if phase not in ENDED_PHASES:
        return None
    ct = _as_int(_dig(gsi, "map", "team_ct", "score"))
    t = _as_int(_dig(gsi, "map", "team_t", "score"))
    winner = None
    if ct is not None and t is not None:
        winner = "CT" if ct > t else ("T" if t > ct else "DRAW")
    elif last_round and last_round.get("team") in ("CT", "T"):
        winner = last_round["team"]
    mvp = _pick_mvp(gsi)
    round_no = _as_int(_dig(gsi, "map", "round"))
    reason_code = None
    rw = _dig(gsi, "map", "round_wins")
    if isinstance(rw, dict):
        if round_no is not None and str(round_no) in rw:
            reason_code = rw.get(str(round_no))
        else:
            numbered = []
            for k, v in rw.items():
                try:
                    numbered.append((int(k), v))
                except (TypeError, ValueError):
                    continue
            if numbered:
                reason_code = max(numbered)[1]
    if not reason_code and last_round:
        reason_code = last_round.get("reason")
    reason = _reason_text(reason_code)
    if not reason and last_round and last_round.get("team") in ("CT", "T"):
        reason = f"{last_round['team']} 赢下最后一回合"
    return {"winner": winner, "score_ct": ct, "score_t": t, "mvp": mvp, "reason": reason,
            "reason_code": reason_code, "round": round_no if round_no is not None else (last_round or {}).get("round")}


def _match_info(state: Cs2State):
    gsi, snap = _live_gsi(state)
    if gsi is None:
        return None
    return _match_result(gsi, snap.get("last_round"))


def _match_over_value(state: Cs2State):
    gsi, snap = _live_gsi(state)
    if gsi is None:
        return None
    return 1.0 if _match_result(gsi, snap.get("last_round")) is not None else 0.0


def _winner_value(state: Cs2State):
    """0=未结束/未知,1=CT,2=T,3=平局;没有数据时返回 None。"""
    gsi, snap = _live_gsi(state)
    if gsi is None:
        return None
    res = _match_result(gsi, snap.get("last_round"))
    if res is None:
        return 0.0
    return {"CT": 1.0, "T": 2.0, "DRAW": 3.0}.get(res.get("winner"), 0.0)


def _winner_text_value(state: Cs2State):
    """文本版胜方:对局进行中 / CT 获胜 / T 获胜 / 平局;没有数据时 None。"""
    gsi, snap = _live_gsi(state)
    if gsi is None:
        return None
    res = _match_result(gsi, snap.get("last_round"))
    if res is None:
        return "对局进行中"
    return {"CT": "CT 获胜", "T": "T 获胜", "DRAW": "平局"}.get(res.get("winner"), "对局结束")


def _status_texts(state: Cs2State):
    """主题显示条件:(标题, 提示);对局数据可用时返回 (None, None) 让状态遮罩隐藏。"""
    if not state.is_running():
        return "CS2 未启动", "等待CS2连接"
    gsi, _snap, _now = _live_gsi_ctx(state)
    if gsi is None:
        return "等待CS2连接", "请确认已安装 GSI 配置并重启游戏"
    return None, None


def _status_title_value(state: Cs2State):
    return _status_texts(state)[0]


def _status_hint_value(state: Cs2State):
    return _status_texts(state)[1]


def _round_mvp_value(state: Cs2State, field: str):
    gsi, snap, _now = _live_gsi_ctx(state)
    if gsi is None:
        return None
    mvp = snap.get("last_round_mvp") or {}
    v = mvp.get(field)
    return v if v else None


def _round_mvp_info_value(state: Cs2State):
    gsi, snap, _now = _live_gsi_ctx(state)
    if gsi is None:
        return None
    mvp = snap.get("last_round_mvp") or {}
    if not mvp.get("name"):
        return None
    parts = []
    if mvp.get("team"):
        parts.append(str(mvp["team"]))
    if mvp.get("round") is not None:
        parts.append(f"第 {mvp['round']} 回合")
    if mvp.get("mvps") is not None:
        parts.append(f"第 {mvp['mvps']} 次 MVP")
    return " · ".join(parts) or None


def _mvp_text_value(state: Cs2State, field: str):
    res = _match_info(state)
    if not res or not res.get("mvp"):
        return None
    v = res["mvp"].get(field)
    return str(v) if v else None


def _mvp_reason_value(state: Cs2State):
    res = _match_info(state)
    if not res:
        return None
    return res.get("reason") or None


def _mvp_mvps_value(state: Cs2State):
    res = _match_info(state)
    if not res or not res.get("mvp"):
        return None
    try:
        return float(res["mvp"]["mvps"])
    except (KeyError, TypeError, ValueError):
        return None


def _fit(d, text, font, max_px: float, s: float) -> str:
    """超宽文本截断并加省略号(max_px 是 480 设计坐标)。"""
    text = str(text)
    limit = max_px * s
    if d.textlength(text, font=font) <= limit:
        return text
    ell = "…"
    while text and d.textlength(text + ell, font=font) > limit:
        text = text[:-1]
    return (text + ell) if text else "…"


def _draw(w: int, h: int, running: bool, gsi: dict, gsi_error: str | None, port: int | None,
          result: dict | None = None, popup_opacity: float = 0.0,
          received_at: float = 0.0) -> Image.Image:
    s = min(w, h) / 480.0
    cx, cy = w / 2.0, h / 2.0

    def px(x: float) -> float:
        return cx + (x - 240.0) * s

    def py(y: float) -> float:
        return cy + (y - 240.0) * s

    def sz(v: float) -> int:
        return max(1, int(round(v * s)))

    def box(x0, y0, x1, y1):
        return [px(x0), py(y0), px(x1), py(y1)]

    img = Image.new("RGB", (w, h), BG)
    d = ImageDraw.Draw(img)

    side = str(_dig(gsi, "player", "team", "side") or "").lower() if gsi else ""
    accent = ORANGE if side == "t" else BLUE
    if result:
        accent = BLUE if result.get("winner") == "CT" else ORANGE if result.get("winner") == "T" else SUB
    d.rectangle([0, 0, w, max(1, sz(5))], fill=accent)

    def pill(cx0: float, cy0: float, text: str, font, fg, bg, height: float = 26.0, pad: float = 12.0) -> None:
        tw = d.textlength(text, font=font) / s
        half = (tw + 2 * pad) / 2.0
        d.rounded_rectangle(box(cx0 - half, cy0 - height / 2, cx0 + half, cy0 + height / 2),
                            radius=sz(height / 2), fill=bg)
        d.text((px(cx0), py(cy0)), text, font=font, fill=fg, anchor="mm")

    # 顶部标题 + 状态徽章
    d.text((px(32), py(37)), "COUNTER-STRIKE 2", font=_font(sz(17), bold=True, latin=True), fill=TEXT, anchor="lm")
    if not running:
        pill(404, 37, "未运行", _font(sz(14), bold=True), SUB, (40, 50, 70))
    elif not gsi:
        pill(404, 37, "运行中", _font(sz(14), bold=True), GREEN, (24, 52, 36))
    elif result:
        pill(404, 37, "对局结束", _font(sz(14), bold=True), SUB, (44, 54, 74))
    else:
        pill(404, 37, "实时数据", _font(sz(14), bold=True), accent, (24, 40, 66))

    if not running:
        # ---- 状态一:没运行 ----
        d.ellipse(box(208, 118, 272, 182), outline=DIM, width=sz(3))
        d.text((px(240), py(150)), "CS2", font=_font(sz(22), bold=True, latin=True), fill=DIM, anchor="mm")
        d.text((px(240), py(244)), "CS2 未运行", font=_font(sz(40), bold=True), fill=TEXT, anchor="mm")
        d.text((px(240), py(300)), "启动游戏后自动检测", font=_font(sz(18)), fill=SUB, anchor="mm")
        d.line([px(60), py(348), px(420), py(348)], fill=CARD_LINE, width=sz(1))
        d.text((px(240), py(384)), "检测进程 cs2.exe · 无需其他配置", font=_font(sz(13)), fill=DIM, anchor="mm")

    elif not gsi:
        # ---- 状态二:运行中,但还没收到 GSI 数据 ----
        d.text((px(240), py(174)), "CS2 正在运行", font=_font(sz(38), bold=True), fill=TEXT, anchor="mm")
        d.text((px(240), py(226)), "进程 cs2.exe 已检测到", font=_font(sz(17)), fill=SUB, anchor="mm")
        d.rounded_rectangle(box(52, 268, 428, 448), radius=sz(14), fill=CARD, outline=CARD_LINE, width=sz(1))
        d.text((px(240), py(302)), "还没有收到游戏数据", font=_font(sz(16), bold=True), fill=TEXT, anchor="mm")
        d.text((px(240), py(340)), "把 gamestate_integration_llk_usb.cfg", font=_font(sz(13)), fill=SUB, anchor="mm")
        d.text((px(240), py(364)), "放进 game\\csgo\\cfg\\ 后重启游戏", font=_font(sz(13)), fill=SUB, anchor="mm")
        if gsi_error:
            d.text((px(240), py(404)), str(gsi_error)[:40], font=_font(sz(12)), fill=RED, anchor="mm")
        else:
            d.text((px(240), py(404)), f"GSI 监听 127.0.0.1:{port or DEFAULT_GSI_PORT}", font=_font(sz(12)), fill=DIM, anchor="mm")
        d.text((px(240), py(428)), "配置后这里会显示地图、比分与回合", font=_font(sz(12)), fill=DIM, anchor="mm")

    elif result:
        # ---- 状态四:对局结束 —— 胜方、最终比分、MVP、获选原因、音乐盒 ----
        winner = result.get("winner")
        ct, t = result.get("score_ct"), result.get("score_t")
        accent = BLUE if winner == "CT" else ORANGE if winner == "T" else SUB
        title = "CT 获胜" if winner == "CT" else ("T 获胜" if winner == "T" else ("平局" if winner == "DRAW" else "对局结束"))
        d.text((px(240), py(100)), title, font=_font(sz(38), bold=True), fill=accent, anchor="mm")
        d.text((px(190), py(148)), _fmt(ct), font=_font(sz(32), bold=True, latin=True),
               fill=BLUE if ct is not None else DIM, anchor="mm")
        d.text((px(240), py(148)), ":", font=_font(sz(26), bold=True, latin=True), fill=SUB, anchor="mm")
        d.text((px(290), py(148)), _fmt(t), font=_font(sz(32), bold=True, latin=True),
               fill=ORANGE if t is not None else DIM, anchor="mm")
        d.text((px(190), py(174)), "CT", font=_font(sz(11), bold=True, latin=True), fill=SUB, anchor="mm")
        d.text((px(290), py(174)), "T", font=_font(sz(11), bold=True, latin=True), fill=SUB, anchor="mm")

        mvp = result.get("mvp") or {}
        gold = (255, 200, 60)
        d.rounded_rectangle(box(40, 196, 440, 436), radius=sz(16), fill=CARD, outline=CARD_LINE, width=sz(1))
        d.rounded_rectangle(box(60, 215, 124, 241), radius=sz(13), fill=gold)
        d.text((px(92), py(228)), "MVP", font=_font(sz(13), bold=True, latin=True), fill=(24, 24, 24), anchor="mm")
        name_font = _font(sz(20), bold=True)
        d.text((px(138), py(228)), _fit(d, mvp.get("name") or "—", name_font, 282, s), font=name_font,
               fill=TEXT if mvp.get("name") else DIM, anchor="lm")
        rows = [
            ("MVP 次数", (f"× {mvp['mvps']}" if mvp.get("mvps") is not None else "—"), gold if mvp else DIM, True),
            ("获选原因", result.get("reason") or "—", TEXT if result.get("reason") else DIM, False),
            ("音乐盒", mvp.get("music_kit") or "—", TEXT if mvp.get("music_kit") else DIM, False),
        ]
        for i, (label, value, color, latin) in enumerate(rows):
            cy0 = 288 + i * 50
            if i > 0:
                d.line([px(60), py(cy0 - 25), px(420), py(cy0 - 25)], fill=CARD_LINE, width=sz(1))
            d.text((px(60), py(cy0)), label, font=_font(sz(12)), fill=SUB, anchor="lm")
            vf = _font(sz(16), bold=True, latin=latin) if latin else _font(sz(15), bold=True)
            d.text((px(420), py(cy0)), _fit(d, value, vf, 250, s), font=vf, fill=color, anchor="rm")

    else:
        # ---- 状态三:有实时对局数据 ----
        now = time.time()
        received = received_at or now
        map_name = _map_name(_dig(gsi, "map", "name"))
        phase = _phase_name(_dig(gsi, "round", "phase") or _dig(gsi, "map", "phase"))
        player_name = _player_name(gsi)
        round_clock = _clock_text(_round_seconds(gsi, now, received))
        bomb_summary = _bomb_summary(gsi, now, received)
        active_weapon = _active_weapon_text(gsi)
        weapons_line = _weapons_text(gsi)
        bomb_state = _bomb_state(gsi)

        # 地图 + 回合剩余
        map_font = _font(sz(29), bold=True, latin=True)
        d.text((px(32), py(92)), _fit(d, map_name, map_font, 270, s), font=map_font, fill=TEXT, anchor="lm")
        time_font = _font(sz(25), bold=True, latin=True)
        d.text((px(448), py(84)), round_clock or "--", font=time_font, fill=accent, anchor="rm")
        d.text((px(448), py(108)), "回合剩余", font=_font(sz(10)), fill=SUB, anchor="rm")

        # 玩家名 + 阶段
        d.text((px(32), py(138)), "玩家", font=_font(sz(11)), fill=DIM, anchor="lm")
        pf = _font(sz(16), bold=True)
        d.text((px(66), py(138)), _fit(d, player_name or "--", pf, 195, s), font=pf,
               fill=TEXT if player_name else DIM, anchor="lm")
        pill(384, 138, phase, _font(sz(12), bold=True), accent, (24, 40, 66), height=24)

        # 炸弹状态 + 爆炸倒计时
        if bomb_state in ("planted", "planting", "defusing"):
            bomb_fg, bomb_bg = (255, 214, 214), (88, 28, 36)
        elif bomb_state == "defused":
            bomb_fg, bomb_bg = (198, 245, 204), (24, 60, 38)
        elif bomb_state == "exploded":
            bomb_fg, bomb_bg = (255, 226, 178), (80, 48, 18)
        else:
            bomb_fg, bomb_bg = SUB, (30, 42, 64)
        pill(240, 172, f"炸弹 · {bomb_summary or '状态未知'}", _font(sz(13), bold=True),
             bomb_fg, bomb_bg, height=27)

        # 比分 + 回合
        d.rounded_rectangle(box(48, 190, 198, 300), radius=sz(14), fill=CARD, outline=CARD_LINE, width=sz(1))
        d.rounded_rectangle(box(282, 190, 432, 300), radius=sz(14), fill=CARD, outline=CARD_LINE, width=sz(1))
        d.rectangle([px(48), py(190), px(198), py(196)], fill=BLUE)
        d.rectangle([px(282), py(190), px(432), py(196)], fill=ORANGE)
        d.text((px(123), py(242)), _fmt(_dig(gsi, "map", "team_ct", "score")), font=_font(sz(54), bold=True, latin=True),
               fill=BLUE, anchor="mm")
        d.text((px(123), py(284)), "CT", font=_font(sz(13), bold=True, latin=True), fill=SUB, anchor="mm")
        d.text((px(357), py(242)), _fmt(_dig(gsi, "map", "team_t", "score")), font=_font(sz(54), bold=True, latin=True),
               fill=ORANGE, anchor="mm")
        d.text((px(357), py(284)), "T", font=_font(sz(13), bold=True, latin=True), fill=SUB, anchor="mm")
        d.text((px(240), py(234)), "回合", font=_font(sz(11)), fill=SUB, anchor="mm")
        d.text((px(240), py(258)), _fmt(_dig(gsi, "map", "round")), font=_font(sz(24), bold=True, latin=True),
               fill=TEXT, anchor="mm")

        # 生命 / 护甲 / K-D
        hp = _dig(gsi, "player", "state", "health")
        armor = _dig(gsi, "player", "state", "armor")
        kills = _dig(gsi, "player", "match_stats", "kills")
        deaths = _dig(gsi, "player", "match_stats", "deaths")
        hp_color = RED if (isinstance(hp, (int, float)) and hp <= 25) else (GREEN if hp is not None else DIM)
        stats = [
            ("生命", _fmt(hp), hp_color),
            ("护甲", _fmt(armor), BLUE if armor is not None else DIM),
            ("K / D", f"{_fmt(kills)}/{_fmt(deaths)}", TEXT if (kills is not None or deaths is not None) else DIM),
        ]
        for i, (label, value, color) in enumerate(stats):
            x0 = 32 + i * 142
            d.rounded_rectangle(box(x0, 310, x0 + 132, 384), radius=sz(12), fill=CARD, outline=CARD_LINE, width=sz(1))
            d.text((px(x0 + 66), py(337)), value, font=_font(sz(23), bold=True, latin=True), fill=color, anchor="mm")
            d.text((px(x0 + 66), py(368)), label, font=_font(sz(11)), fill=SUB, anchor="mm")

        # 武器装备(当前使用 + 全部携带)
        d.rounded_rectangle(box(26, 394, 454, 466), radius=sz(12), fill=CARD, outline=CARD_LINE, width=sz(1))
        d.text((px(40), py(413)), "当前武器", font=_font(sz(11)), fill=SUB, anchor="lm")
        wf = _font(sz(16), bold=True)
        d.text((px(124), py(413)), _fit(d, active_weapon or "--", wf, 300, s), font=wf,
               fill=accent if active_weapon else DIM, anchor="lm")
        d.line([px(40), py(431), px(440), py(431)], fill=CARD_LINE, width=sz(1))
        d.text((px(40), py(448)), "武器 / 道具", font=_font(sz(10)), fill=SUB, anchor="lm")
        ef = _font(sz(13), bold=True)
        d.text((px(124), py(448)), _fit(d, weapons_line or "--", ef, 300, s), font=ef,
               fill=TEXT if weapons_line else DIM, anchor="lm")

    d.rectangle([0, h - max(1, sz(4)), w, h], fill=accent)

    # ---- 对局结束后的居中 MVP 弹窗:淡入 → 停留 → 淡出,之后露出下方的战报画面 ----
    if result and popup_opacity > 0.003:
        a = max(0.0, min(1.0, popup_opacity))

        def ac(alpha: float) -> int:
            return max(0, min(255, int(round(alpha * a))))

        overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        od = ImageDraw.Draw(overlay)
        od.rectangle([0, 0, w, h], fill=(0, 0, 0, ac(168)))
        gold_rgb = (255, 200, 60)
        od.rounded_rectangle(box(52, 118, 428, 368), radius=sz(22), fill=(16, 27, 48, ac(245)),
                             outline=(*gold_rgb, ac(150)), width=sz(2))
        od.text((px(240), py(160)), "MVP", font=_font(sz(26), bold=True, latin=True),
                fill=(*gold_rgb, ac(255)), anchor="mm")
        mvp = result.get("mvp") or {}
        name = mvp.get("name") or "—"
        name_font = _font(sz(28), bold=True)
        name_rgb = TEXT if mvp.get("name") else DIM
        od.text((px(240), py(212)), _fit(d, name, name_font, 320, s), font=name_font,
                fill=(*name_rgb, ac(255)), anchor="mm")
        count_text = f"× {mvp['mvps']} 次 MVP" if mvp.get("mvps") is not None else "—"
        od.text((px(240), py(256)), count_text, font=_font(sz(14), bold=True),
                fill=(*gold_rgb, ac(255)), anchor="mm")
        od.line([px(92), py(282), px(388), py(282)], fill=(255, 255, 255, ac(40)), width=sz(1))
        reason = result.get("reason") or "—"
        rf = _font(sz(17), bold=True)
        od.text((px(240), py(306)), _fit(d, reason, rf, 320, s), font=rf,
                fill=(*(TEXT if result.get("reason") else DIM), ac(255)), anchor="mm")
        music = mvp.get("music_kit") or "—"
        mf = _font(sz(13), bold=True)
        od.text((px(240), py(338)), _fit(d, music, mf, 320, s), font=mf,
                fill=(*(TEXT if mvp.get("music_kit") else DIM), ac(255)), anchor="mm")
        base_rgba = img.convert("RGBA")
        base_rgba.alpha_composite(overlay)
        img = base_rgba.convert("RGB")
    return img


def _make_render(state: Cs2State):
    def render(ctx):
        w, h = ctx.size
        running = state.is_running()
        snap = state.snapshot()
        gsi = snap["gsi"] if (running and snap["gsi"] and (time.time() - snap["gsi_at"]) <= STALE_GIS) else {}
        result = _match_result(gsi, snap.get("last_round")) if gsi else None
        popup = 0.0
        if result is not None and snap.get("end_started_at") is not None:
            popup = _popup_opacity(time.time() - snap["end_started_at"])
        return _draw(w, h, running, gsi, snap.get("gsi_error"), snap.get("port"), result, popup,
                     float(snap.get("gsi_at") or 0.0))

    return render


# --------------------------------------------------------------------------- 注册
def setup(api):
    state = Cs2State()
    server = _start_gsi(state)

    def stop():
        if server is not None:
            try:
                server.shutdown()
            except Exception:
                pass
            try:
                server.server_close()
            except Exception:
                pass

    api.on_unload(stop)

    g = "plugin"
    api.add_sensor("plugin.cs2.running", "CS2 运行中", lambda: 1.0 if state.is_running() else 0.0,
                   unit="", group=g, minimum=0, maximum=1, percent=False, decimals=0)
    api.add_sensor("plugin.cs2.hp", "CS2 生命值", lambda: _gsi_value(state, "player", "state", "health"),
                   unit="", group=g, minimum=0, maximum=100, percent=True, decimals=0)
    api.add_sensor("plugin.cs2.armor", "CS2 护甲", lambda: _gsi_value(state, "player", "state", "armor"),
                   unit="", group=g, minimum=0, maximum=100, percent=True, decimals=0)
    api.add_sensor("plugin.cs2.money", "CS2 金钱", lambda: _gsi_value(state, "player", "state", "money"),
                   unit="$", group=g, minimum=0, maximum=16000, percent=False, decimals=0)
    api.add_sensor("plugin.cs2.round", "CS2 回合", lambda: _gsi_value(state, "map", "round"),
                   unit="", group=g, minimum=0, maximum=60, percent=False, decimals=0)
    api.add_sensor("plugin.cs2.score_ct", "CS2 CT 比分", lambda: _gsi_value(state, "map", "team_ct", "score"),
                   unit="", group=g, minimum=0, maximum=30, percent=False, decimals=0)
    api.add_sensor("plugin.cs2.score_t", "CS2 T 比分", lambda: _gsi_value(state, "map", "team_t", "score"),
                   unit="", group=g, minimum=0, maximum=30, percent=False, decimals=0)
    api.add_sensor("plugin.cs2.kills", "CS2 击杀", lambda: _gsi_value(state, "player", "match_stats", "kills"),
                   unit="", group=g, minimum=0, maximum=100, percent=False, decimals=0)
    api.add_sensor("plugin.cs2.deaths", "CS2 死亡", lambda: _gsi_value(state, "player", "match_stats", "deaths"),
                   unit="", group=g, minimum=0, maximum=100, percent=False, decimals=0)
    api.add_sensor("plugin.cs2.match_over", "CS2 对局结束", lambda: _match_over_value(state),
                   unit="", group=g, minimum=0, maximum=1, percent=False, decimals=0)
    api.add_sensor("plugin.cs2.winner", "CS2 胜方(1=CT 2=T 3=平局)", lambda: _winner_value(state),
                   unit="", group=g, minimum=0, maximum=3, percent=False, decimals=0)
    api.add_sensor("plugin.cs2.mvps", "CS2 本机 MVP 次数", lambda: _gsi_value(state, "player", "match_stats", "mvps"),
                   unit="", group=g, minimum=0, maximum=50, percent=False, decimals=0)
    api.add_sensor("plugin.cs2.mvp_mvps", "CS2 MVP 次数", lambda: _mvp_mvps_value(state),
                   unit="", group=g, minimum=0, maximum=50, percent=False, decimals=0)
    api.add_sensor("plugin.cs2.round_time", "CS2 回合剩余时间", lambda: _round_time_value(state),
                   unit="s", group=g, minimum=0, maximum=300, percent=False, decimals=0)
    api.add_sensor("plugin.cs2.bomb_planted", "CS2 炸弹已下包", lambda: _bomb_planted_value(state),
                   unit="", group=g, minimum=0, maximum=1, percent=False, decimals=0)
    api.add_sensor("plugin.cs2.bomb_time", "CS2 炸弹倒计时", lambda: _bomb_time_value(state),
                   unit="s", group=g, minimum=0, maximum=60, percent=False, decimals=1)

    # 文本传感器:供主题里的「传感器数值」控件显示(如内置主题「CS2 对局」的实时信息与战报栏)
    api.add_text_sensor("plugin.cs2.winner_text", "CS2 胜方", lambda: _winner_text_value(state), group=g)
    api.add_text_sensor("plugin.cs2.mvp_name", "CS2 MVP 玩家", lambda: _mvp_text_value(state, "name"), group=g)
    api.add_text_sensor("plugin.cs2.mvp_reason", "CS2 MVP 原因", lambda: _mvp_reason_value(state), group=g)
    api.add_text_sensor("plugin.cs2.music_kit", "CS2 音乐盒", lambda: _mvp_text_value(state, "music_kit"), group=g)
    api.add_text_sensor("plugin.cs2.map_name", "CS2 地图名", lambda: _map_name_value(state), group=g)
    api.add_text_sensor("plugin.cs2.player_name", "CS2 玩家名", lambda: _player_name_value(state), group=g)
    api.add_text_sensor("plugin.cs2.round_time_text", "CS2 回合剩余时间(文本)",
                        lambda: _round_time_text_value(state), group=g)
    api.add_text_sensor("plugin.cs2.bomb_status", "CS2 炸弹状态", lambda: _bomb_status_value(state), group=g)
    api.add_text_sensor("plugin.cs2.bomb_time_text", "CS2 炸弹倒计时(文本)",
                        lambda: _bomb_time_text_value(state), group=g)
    api.add_text_sensor("plugin.cs2.bomb_summary", "CS2 炸弹(状态+倒计时)",
                        lambda: _bomb_summary_value(state), group=g)
    api.add_text_sensor("plugin.cs2.weapon_active", "CS2 当前武器", lambda: _weapon_active_value(state), group=g)
    api.add_text_sensor("plugin.cs2.grenades", "CS2 道具", lambda: _grenades_value(state), group=g)
    api.add_text_sensor("plugin.cs2.weapons", "CS2 武器装备", lambda: _weapons_value(state), group=g)
    api.add_text_sensor("plugin.cs2.status_title", "CS2 连接状态标题", lambda: _status_title_value(state), group=g)
    api.add_text_sensor("plugin.cs2.status_hint", "CS2 连接状态提示", lambda: _status_hint_value(state), group=g)
    api.add_text_sensor("plugin.cs2.round_mvp_name", "CS2 回合 MVP 玩家",
                        lambda: _round_mvp_value(state, "name"), group=g)
    api.add_text_sensor("plugin.cs2.round_mvp_info", "CS2 回合 MVP 信息",
                        lambda: _round_mvp_info_value(state), group=g)
    api.add_text_sensor("plugin.cs2.round_mvp_key", "CS2 回合 MVP 触发键",
                        lambda: _round_mvp_value(state, "key"), group=g)

    api.add_scene("cs2_status", "CS2 状态", _make_render(state),
                  description="CS2 运行状态、地图、回合剩余、炸弹倒计时、玩家名、当前武器/道具、比分、生命值;对局结束时居中渐显 MVP 弹窗",
                  fps=10)
