"""内置插件 cs2_status:CS2 进程检测、GSI 接收、传感器与状态画面。"""
from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from PIL import Image

from app.plugins import PluginManager
from app.plugins.api import SceneContext
from app.sensors.base import SENSORS, TEXT_SENSORS, Sample
from app.storage.settings_store import SettingsStore

BUILTIN = Path(__file__).resolve().parent.parent / "app" / "plugins" / "builtin"
CS2 = "cs2_status"
SENSOR_KEYS = {"plugin.cs2.running", "plugin.cs2.hp", "plugin.cs2.armor", "plugin.cs2.money", "plugin.cs2.round",
               "plugin.cs2.score_ct", "plugin.cs2.score_t", "plugin.cs2.kills", "plugin.cs2.deaths",
               "plugin.cs2.match_over", "plugin.cs2.winner", "plugin.cs2.mvps", "plugin.cs2.mvp_mvps",
               "plugin.cs2.round_time", "plugin.cs2.bomb_planted", "plugin.cs2.bomb_time"}
TEXT_KEYS = {"plugin.cs2.winner_text", "plugin.cs2.mvp_name", "plugin.cs2.mvp_reason", "plugin.cs2.music_kit",
             "plugin.cs2.map_name", "plugin.cs2.player_name", "plugin.cs2.round_time_text",
             "plugin.cs2.bomb_status", "plugin.cs2.bomb_time_text", "plugin.cs2.bomb_summary",
             "plugin.cs2.weapon_active", "plugin.cs2.grenades", "plugin.cs2.weapons"}

PAYLOAD = {
    "map": {"name": "de_dust2", "phase": "live", "round": 12,
            "team_ct": {"score": 7}, "team_t": {"score": 4}},
    "player": {"state": {"health": 87, "armor": 100, "money": 4150}, "team": {"side": "ct"},
               "match_stats": {"kills": 9, "deaths": 6}},
}


class FakeProc:
    def __init__(self, name):
        self.info = {"name": name}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _post(port: int, payload=None, raw: bytes | None = None) -> int:
    data = raw if raw is not None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(f"http://127.0.0.1:{port}/", data=data, headers={"Content-Type": "application/json"},
                                 method="POST")
    with urllib.request.urlopen(req, timeout=3) as r:
        return r.status


def _load(home, monkeypatch, port: int | None = None) -> tuple[PluginManager, int]:
    port = _free_port() if port is None else port
    monkeypatch.setenv("LLK_CS2_GSI_PORT", str(port))
    store = SettingsStore(home / "settings.json")
    manager = PluginManager(home / "plugins", BUILTIN, store, None, data_root=home / "plugin_data")
    manager.load_all()
    return manager, port


@pytest.fixture
def cs2(home, monkeypatch):
    monkeypatch.setattr("psutil.process_iter", lambda *a, **k: iter([]))       # 默认没有 CS2 进程
    manager, port = _load(home, monkeypatch)
    yield manager, port
    manager.unload_all()


def _ctx(size=(480, 480)):
    return SceneContext(size=size, now=0.0, sample=Sample.sample(), plugin_id=CS2)


def test_cs2_plugin_registers_sensors_and_scene(cs2):
    manager, port = cs2
    rec = next(p for p in manager.snapshot()["items"] if p["id"] == CS2)
    assert rec["loaded"] and rec["builtin"] and rec["error"] is None
    assert "gamestate_integration_llk_usb.cfg" in rec["usage"]            # 使用说明随清单输出到插件页
    assert SENSOR_KEYS <= {s["key"] for s in rec["sensors"]}
    assert SENSOR_KEYS <= set(SENSORS)
    assert TEXT_KEYS <= {s["key"] for s in rec["sensors"] if s.get("kind") == "text"}
    assert TEXT_KEYS <= set(TEXT_SENSORS)
    assert all(s["kind"] == "number" for s in rec["sensors"] if s["key"] in SENSOR_KEYS)
    assert SENSORS["plugin.cs2.hp"].percent and SENSORS["plugin.cs2.hp"].maximum == 100
    scene = manager.get_scene(CS2, "cs2_status")
    assert scene is not None and scene.name == "CS2 状态" and scene.fps == 10
    assert port > 0


def test_cs2_render_three_states_and_gsi_sensors(cs2, monkeypatch):
    manager, port = cs2
    scene = manager.get_scene(CS2, "cs2_status")
    sampler = dict(manager.sensor_samplers())
    assert sampler["plugin.cs2.running"]() == 0.0

    # 状态一:未运行
    img_stopped = scene.render(_ctx())
    assert isinstance(img_stopped, Image.Image) and img_stopped.size == (480, 480)

    # 状态二:运行中,还没收到 GSI(等过 is_running 的 0.5 秒缓存)
    monkeypatch.setattr("psutil.process_iter", lambda *a, **k: iter([FakeProc("explorer.exe"), FakeProc("cs2.exe")]))
    time.sleep(0.55)
    assert sampler["plugin.cs2.running"]() == 1.0
    assert sampler["plugin.cs2.hp"]() is None and sampler["plugin.cs2.round"]() is None
    img_running = scene.render(_ctx())
    assert img_running.tobytes() != img_stopped.tobytes()

    # 状态三:收到 GSI 数据
    assert _post(port, PAYLOAD) == 200
    assert sampler["plugin.cs2.hp"]() == 87.0
    assert sampler["plugin.cs2.armor"]() == 100.0
    assert sampler["plugin.cs2.money"]() == 4150.0
    assert sampler["plugin.cs2.round"]() == 12.0
    assert sampler["plugin.cs2.score_ct"]() == 7.0
    assert sampler["plugin.cs2.score_t"]() == 4.0
    assert sampler["plugin.cs2.kills"]() == 9.0 and sampler["plugin.cs2.deaths"]() == 6.0
    img_live = scene.render(_ctx())
    assert img_live.tobytes() != img_running.tobytes()
    # 其它尺寸也能画
    assert scene.render(_ctx((120, 120))).size == (120, 120)

    # 死亡 / T 方 / 创意工坊地图 / 热身阶段:不崩,0 血也能读出
    payload_t = {
        "map": {"name": "workshop/123456/awp_lego", "phase": "warmup", "round": 0,
                "team_ct": {"score": 0}, "team_t": {"score": 0}},
        "player": {"state": {"health": 0, "armor": 0}, "team": {"side": "t"}, "match_stats": {}},
    }
    assert _post(port, payload_t) == 200
    assert sampler["plugin.cs2.hp"]() == 0.0
    assert sampler["plugin.cs2.kills"]() is None and sampler["plugin.cs2.deaths"]() is None
    img_t = scene.render(_ctx())
    assert img_t.tobytes() != img_live.tobytes()
    assert img_t.tobytes() != img_running.tobytes()


def test_cs2_empty_process_data_and_map_names():
    """不依赖插件加载:直接测画面辅助函数。"""
    from app.plugins.builtin.cs2_status import plugin as mod  # noqa: F401  (确保源码可导入)

    assert mod._map_name("de_dust2") == "Dust II"
    assert mod._map_name("DE_MIRAGE") == "Mirage"
    assert mod._map_name("workshop/123/awp_lego") == "Awp Lego"
    assert mod._map_name("de_custom_map") == "Custom Map"
    assert mod._map_name(None) == "未知地图"
    assert mod._phase_name("live") == "进行中" and mod._phase_name("warmup") == "热身"
    assert mod._phase_name("weird") == "weird" and mod._phase_name(None) == "对局中"
    assert mod._fmt(None) == "--" and mod._fmt(87.0) == "87"


def test_cs2_live_info_helpers():
    """不依赖插件加载:地图 / 玩家 / 计时 / 炸弹 / 武器解析辅助函数。"""
    from app.plugins.builtin.cs2_status import plugin as mod

    gsi = {
        "map": {"name": "de_mirage", "phase": "live", "round": 12},
        "round": {"phase": "live", "bomb": "planted"},
        "bomb": {"state": "planted", "countdown": "35.2"},
        "phase_countdowns": {"phase": "live", "phase_ends_in": "83.4"},
        "player": {
            "steamid": "111", "name": "Minecraftmc22",
            "weapons": {
                "weapon_0": {"name": "weapon_knife_karambit", "type": "Knife", "state": "holstered"},
                "weapon_1": {"name": "weapon_ak47", "type": "Rifle", "state": "active"},
                "weapon_2": {"name": "weapon_usp_silencer", "type": "Pistol", "state": "holstered"},
                "weapon_3": {"name": "weapon_flashbang", "type": "Grenade", "state": "holstered"},
                "weapon_4": {"name": "weapon_smokegrenade", "type": "Grenade", "state": "holstered"},
            },
        },
    }
    assert mod._player_name(gsi) == "Minecraftmc22"
    assert mod._player_name({"player": {"steamid": "9"}, "allplayers": {"9": {"name": "Fallback"}}}) == "Fallback"
    assert mod._player_name(None) is None
    assert mod._active_weapon_text(gsi) == "AK-47"
    assert mod._grenades_text(gsi) == "闪光弹、烟雾弹"
    assert mod._weapons_text(gsi) == "爪子刀 · AK-47 · USP-S · 闪光弹、烟雾弹"
    assert mod._weapon_label("weapon_knife_karambit") == "爪子刀"
    assert mod._weapon_label("weapon_custom_gun") == "Custom Gun"
    assert mod._weapon_label(None) is None
    # 切换成刀 / 重复道具计数 / 空武器栏
    knife = {"player": {"weapons": {"weapon_0": {"name": "weapon_knife", "type": "Knife", "state": "active"},
                                    "weapon_1": {"name": "weapon_flashbang", "type": "Grenade", "state": "holstered"},
                                    "weapon_2": {"name": "weapon_flashbang", "type": "Grenade", "state": "holstered"}}}}
    assert mod._active_weapon_text(knife) == "匕首"
    assert mod._grenades_text(knife) == "闪光弹×2" and mod._weapons_text(knife) == "匕首 · 闪光弹×2"
    assert mod._active_weapon_text({"player": {"weapons": {}}}) is None
    assert mod._grenades_text({"player": {"weapons": {}}}) == "无道具"
    assert mod._weapons_text({"player": {"weapons": {}}}) == "无装备"
    assert mod._weapons_text({"player": {}}) is None

    now = 1000.0
    assert mod._round_seconds(gsi, now, now) == 83.4
    assert mod._round_seconds(gsi, now + 2, now) == 81.4
    assert mod._round_seconds(gsi, now + 200, now) == 0.0
    assert mod._round_seconds({"round": {"time_remaining": 45}}, now + 1, now) == 44.0
    assert mod._round_seconds({"phase_countdowns": {"phase": "warmup", "phase_ends_in": "10"}}, now, now) is None
    assert mod._round_seconds({"phase_countdowns": {"phase": "gameover", "phase_ends_in": "10"}}, now, now) is None
    assert mod._clock_text(83.4) == "1:24" and mod._clock_text(35.2) == "0:36"
    assert mod._clock_text(0) == "0:00" and mod._clock_text(None) is None

    assert mod._bomb_state(gsi) == "planted" and mod._bomb_status(gsi) == "已下包"
    assert mod._bomb_seconds(gsi, now + 2, now) == pytest.approx(33.2)
    assert mod._bomb_summary(gsi, now + 2, now) == "已下包 · 0:34"
    # 没有 bomb.countdown 时从 phase_countdowns 兜底(phase=bomb)
    g2 = {**gsi, "bomb": {"state": "planted"},
          "phase_countdowns": {"phase": "bomb", "phase_ends_in": "20.5"}}
    assert mod._bomb_seconds(g2, now + 1, now) == pytest.approx(19.5)
    # 没有顶层 bomb 时从 round.bomb 读取状态
    g3 = {**gsi, "bomb": {}, "round": {"phase": "live", "bomb": "planted"}}
    assert mod._bomb_state(g3) == "planted" and mod._bomb_status(g3) == "已下包"
    assert mod._bomb_summary(g3, now, now) == "已下包"
    assert mod._bomb_status({**gsi, "bomb": {"state": "defused"}}) == "已拆除"
    assert mod._bomb_status({**gsi, "bomb": {"state": "exploded"}}) == "已爆炸"
    assert mod._bomb_status({**gsi, "bomb": {"state": "dropped"}}) == "未下包(掉落)"
    assert mod._bomb_status({"round": {"phase": "live"}}) == "未下包"
    assert mod._bomb_seconds({**gsi, "bomb": {"state": "defused"}}, now, now) == 0.0
    assert mod._bomb_seconds({**gsi, "bomb": {"state": "carried", "countdown": "0"}}, now, now) is None


def test_cs2_live_info_sensors_and_scene(cs2, monkeypatch):
    manager, port = cs2
    scene = manager.get_scene(CS2, "cs2_status")
    sampler = dict(manager.sensor_samplers())
    tsa = dict(manager.text_sensor_samplers())
    monkeypatch.setattr("psutil.process_iter", lambda *a, **k: iter([FakeProc("cs2.exe")]))
    clock = {"now": 1_000_000.0}
    monkeypatch.setattr(time, "time", lambda: clock["now"])
    assert scene.render(_ctx()).size == (480, 480)

    payload = {
        "map": {"name": "de_mirage", "phase": "live", "round": 12,
                "team_ct": {"score": 7}, "team_t": {"score": 4}},
        "round": {"phase": "live", "bomb": "planted"},
        "bomb": {"state": "planted", "countdown": "35.2"},
        "phase_countdowns": {"phase": "live", "phase_ends_in": "83.4"},
        "player": {"steamid": "111", "name": "Minecraftmc22", "team": {"side": "ct"},
                   "state": {"health": 87, "armor": 100, "money": 4150},
                   "match_stats": {"kills": 9, "deaths": 6},
                   "weapons": {
                       "weapon_0": {"name": "weapon_knife_karambit", "type": "Knife", "state": "holstered"},
                       "weapon_1": {"name": "weapon_ak47", "type": "Rifle", "state": "active"},
                       "weapon_2": {"name": "weapon_usp_silencer", "type": "Pistol", "state": "holstered"},
                       "weapon_3": {"name": "weapon_flashbang", "type": "Grenade", "state": "holstered"},
                       "weapon_4": {"name": "weapon_smokegrenade", "type": "Grenade", "state": "holstered"},
                   }},
    }
    assert _post(port, payload) == 200
    assert sampler["plugin.cs2.round_time"]() == pytest.approx(83.4)
    assert sampler["plugin.cs2.bomb_planted"]() == 1.0
    assert sampler["plugin.cs2.bomb_time"]() == pytest.approx(35.2)
    assert tsa["plugin.cs2.map_name"]() == "Mirage"
    assert tsa["plugin.cs2.player_name"]() == "Minecraftmc22"
    assert tsa["plugin.cs2.round_time_text"]() == "1:24"
    assert tsa["plugin.cs2.bomb_status"]() == "已下包"
    assert tsa["plugin.cs2.bomb_time_text"]() == "0:36"
    assert tsa["plugin.cs2.bomb_summary"]() == "已下包 · 0:36"
    assert tsa["plugin.cs2.weapon_active"]() == "AK-47"
    assert tsa["plugin.cs2.grenades"]() == "闪光弹、烟雾弹"
    assert tsa["plugin.cs2.weapons"]() == "爪子刀 · AK-47 · USP-S · 闪光弹、烟雾弹"
    img_planted = scene.render(_ctx())
    assert img_planted.size == (480, 480)

    clock["now"] += 10.0                              # 本地时钟走 10 秒:倒计时跟着减
    assert sampler["plugin.cs2.round_time"]() == pytest.approx(73.4)
    assert sampler["plugin.cs2.bomb_time"]() == pytest.approx(25.2)
    assert tsa["plugin.cs2.round_time_text"]() == "1:14"
    assert tsa["plugin.cs2.bomb_summary"]() == "已下包 · 0:26"
    img_ticking = scene.render(_ctx())
    assert img_ticking.tobytes() != img_planted.tobytes()   # 时间数字变化 → 画面变化

    # 炸弹拆除 + 切换成刀 + 空道具栏
    payload2 = {**payload, "bomb": {"state": "defused", "countdown": "0"}, "round": {"phase": "over", "bomb": "defused"},
                "player": {**payload["player"], "weapons": {
                    "weapon_0": {"name": "weapon_knife_karambit", "type": "Knife", "state": "active"},
                    "weapon_1": {"name": "weapon_ak47", "type": "Rifle", "state": "holstered"},
                }}}
    assert _post(port, payload2) == 200
    assert sampler["plugin.cs2.bomb_planted"]() == 0.0
    assert sampler["plugin.cs2.bomb_time"]() == 0.0
    assert tsa["plugin.cs2.bomb_status"]() == "已拆除" and tsa["plugin.cs2.bomb_summary"]() == "已拆除"
    assert tsa["plugin.cs2.weapon_active"]() == "爪子刀"
    assert tsa["plugin.cs2.grenades"]() == "无道具"
    assert tsa["plugin.cs2.weapons"]() == "爪子刀 · AK-47"
    img_defused = scene.render(_ctx())
    assert img_defused.tobytes() != img_ticking.tobytes()
    assert scene.render(_ctx((240, 240))).size == (240, 240)


def test_cs2_connection_status_text_sensors(cs2, monkeypatch):
    _, port = cs2
    manager, _ = cs2
    tsa = dict(manager.text_sensor_samplers())
    assert tsa["plugin.cs2.status_title"]() == "CS2 未启动"
    assert tsa["plugin.cs2.status_hint"]() == "等待CS2连接"

    monkeypatch.setattr("psutil.process_iter", lambda *a, **k: iter([FakeProc("cs2.exe")]))
    time.sleep(0.55)
    assert tsa["plugin.cs2.status_title"]() == "等待CS2连接"
    assert tsa["plugin.cs2.status_hint"]()

    assert _post(port, PAYLOAD) == 200
    assert tsa["plugin.cs2.status_title"]() is None
    assert tsa["plugin.cs2.status_hint"]() is None


def _round_payload(round_no, rphase, me_mvps, alice_mvps, *, phase="live", with_alice=True):
    data = {
        "map": {"name": "de_mirage", "phase": phase, "round": round_no,
                "team_ct": {"score": 0}, "team_t": {"score": 0}},
        "round": {"phase": rphase, "win_team": "CT" if rphase == "over" else None},
        "player": {"steamid": "me", "name": "Me", "team": "CT", "match_stats": {"mvps": me_mvps},
                   "state": {"health": 100}},
        "allplayers": {"me": {"name": "Me", "team": "CT", "match_stats": {"mvps": me_mvps}}},
    }
    if with_alice:
        data["allplayers"]["alice"] = {"name": "Alice", "team": "T", "match_stats": {"mvps": alice_mvps}}
    return data


def test_cs2_round_mvp_tracks_increment(cs2, monkeypatch):
    manager, port = cs2
    tsa = dict(manager.text_sensor_samplers())
    monkeypatch.setattr("psutil.process_iter", lambda *a, **k: iter([FakeProc("cs2.exe")]))
    time.sleep(0.55)
    assert tsa["plugin.cs2.round_mvp_name"]() is None
    assert _post(port, _round_payload(12, "freezetime", 2, 3)) == 200
    assert tsa["plugin.cs2.round_mvp_name"]() is None
    assert _post(port, _round_payload(12, "live", 2, 3)) == 200
    assert tsa["plugin.cs2.round_mvp_name"]() is None

    assert _post(port, _round_payload(12, "over", 2, 4)) == 200      # Alice 本回合 MVP +1
    assert tsa["plugin.cs2.round_mvp_name"]() == "Alice"
    info = tsa["plugin.cs2.round_mvp_info"]()
    assert "T" in info and "第 12 回合" in info and "4 次 MVP" in info
    key1 = tsa["plugin.cs2.round_mvp_key"]()
    assert key1 and key1.startswith("12|") and "Alice" in key1
    assert _post(port, _round_payload(12, "over", 2, 4)) == 200      # 重复 over 不重复触发
    assert tsa["plugin.cs2.round_mvp_key"]() == key1

    assert _post(port, _round_payload(13, "live", 2, 4)) == 200
    assert _post(port, _round_payload(13, "over", 3, 4)) == 200      # 本机玩家 +1
    assert tsa["plugin.cs2.round_mvp_name"]() == "Me"
    key2 = tsa["plugin.cs2.round_mvp_key"]()
    assert key2 and key2 != key1 and key2.startswith("13|")

    end = _round_payload(13, "over", 3, 4, phase="gameover")
    assert _post(port, end) == 200
    assert tsa["plugin.cs2.round_mvp_name"]() is None
    assert tsa["plugin.cs2.round_mvp_key"]() is None


def test_cs2_round_mvp_local_only_without_allplayers(cs2, monkeypatch):
    manager, port = cs2
    tsa = dict(manager.text_sensor_samplers())
    monkeypatch.setattr("psutil.process_iter", lambda *a, **k: iter([FakeProc("cs2.exe")]))
    time.sleep(0.55)
    assert _post(port, _round_payload(5, "live", 1, 0, with_alice=False)) == 200
    assert tsa["plugin.cs2.round_mvp_name"]() is None
    assert _post(port, _round_payload(5, "over", 2, 0, with_alice=False)) == 200
    assert tsa["plugin.cs2.round_mvp_name"]() == "Me"
    assert "CT" in tsa["plugin.cs2.round_mvp_info"]() and "第 5 回合" in tsa["plugin.cs2.round_mvp_info"]()
    # 没有增量(而不是本机 MVP)时不产生新的回合 MVP
    assert _post(port, _round_payload(6, "live", 2, 0, with_alice=False)) == 200
    assert _post(port, _round_payload(6, "over", 2, 0, with_alice=False)) == 200
    assert tsa["plugin.cs2.round_mvp_key"]() .startswith("5|")


def test_cs2_gsi_rejects_bad_requests(cs2):
    _, port = cs2
    with pytest.raises(urllib.error.HTTPError) as ei:
        _post(port, raw=b"not json")
    assert ei.value.code == 400
    with pytest.raises(urllib.error.HTTPError) as ei:
        _post(port, payload=[1, 2, 3])
    assert ei.value.code == 400
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=3) as r:
        assert r.status == 200 and b"GSI" in r.read()


def test_cs2_unload_closes_gsi_port_and_scene(cs2):
    manager, port = cs2
    manager.unload_all()
    assert not (SENSOR_KEYS & set(SENSORS))
    assert manager.get_scene(CS2, "cs2_status") is None
    deadline = time.time() + 2.0
    closed = False
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                time.sleep(0.05)
        except OSError:
            closed = True
            break
    assert closed


def test_cs2_stale_gsi_ignored(cs2, monkeypatch):
    manager, port = cs2
    monkeypatch.setattr("psutil.process_iter", lambda *a, **k: iter([FakeProc("cs2.exe")]))
    time.sleep(0.55)
    sampler = dict(manager.sensor_samplers())
    assert _post(port, PAYLOAD) == 200
    assert sampler["plugin.cs2.hp"]() == 87.0
    # 让 GSI 数据过期(30 秒):传感器返回 None,画面退回"运行中"状态。
    # 插件模块是按路径加载的副本,改不了它的常量;把 time.time 往前拨来模拟过期。
    real_time = time.time
    monkeypatch.setattr(time, "time", lambda: real_time() + 60.0)
    assert sampler["plugin.cs2.hp"]() is None
    img = manager.get_scene(CS2, "cs2_status").render(_ctx())
    assert img.size == (480, 480)


def test_cs2_preset_theme_renders_with_plugin_sensors(cs2, tmp_path):
    from app.render.renderer import ThemeRenderer
    from app.storage.theme_store import ThemeStore

    store = ThemeStore(tmp_path / "themes")
    theme = store.get("builtin.cs2")
    assert theme.name == "CS2 对局" and (theme.width, theme.height) == (480, 480)
    sensor_keys = {w.key for w in theme.widgets if w.type == "sensor"}
    assert sensor_keys == {"plugin.cs2.hp", "plugin.cs2.armor", "plugin.cs2.money", "plugin.cs2.round",
                           "plugin.cs2.score_ct", "plugin.cs2.score_t", "plugin.cs2.kills", "plugin.cs2.deaths",
                           "plugin.cs2.mvp_mvps", "plugin.cs2.winner_text", "plugin.cs2.mvp_name",
                           "plugin.cs2.mvp_reason", "plugin.cs2.music_kit",
                           "plugin.cs2.map_name", "plugin.cs2.player_name", "plugin.cs2.round_time_text",
                           "plugin.cs2.bomb_summary", "plugin.cs2.weapon_active", "plugin.cs2.weapons",
                           "plugin.cs2.status_title", "plugin.cs2.status_hint",
                           "plugin.cs2.round_mvp_name", "plugin.cs2.round_mvp_info"}
    assert {w.animate.trigger for w in theme.widgets if w.animate} == {"plugin.cs2.mvp_name", "plugin.cs2.round_mvp_key"}
    assert {"plugin.cs2.winner_text", "plugin.cs2.mvp_name", "plugin.cs2.mvp_reason", "plugin.cs2.music_kit",
            "plugin.cs2.map_name", "plugin.cs2.player_name", "plugin.cs2.round_time_text",
            "plugin.cs2.bomb_summary", "plugin.cs2.weapon_active", "plugin.cs2.weapons",
            "plugin.cs2.status_title", "plugin.cs2.status_hint",
            "plugin.cs2.round_mvp_name", "plugin.cs2.round_mvp_info", "plugin.cs2.round_mvp_key"} <= TEXT_SENSORS.keys()
    vals = {"plugin.cs2.hp": 87.0, "plugin.cs2.armor": 100.0, "plugin.cs2.money": 4150.0, "plugin.cs2.round": 22.0,
            "plugin.cs2.score_ct": 13.0, "plugin.cs2.score_t": 9.0, "plugin.cs2.kills": 22.0, "plugin.cs2.deaths": 12.0,
            "plugin.cs2.mvp_mvps": 6.0}
    texts = {"plugin.cs2.winner_text": "CT 获胜", "plugin.cs2.mvp_name": "Alice",
             "plugin.cs2.mvp_reason": "拆除炸弹", "plugin.cs2.music_kit": "Hotline Miami",
             "plugin.cs2.map_name": "Mirage", "plugin.cs2.player_name": "Minecraftmc22",
             "plugin.cs2.round_time_text": "1:52", "plugin.cs2.bomb_summary": "已下包 · 0:35",
             "plugin.cs2.weapon_active": "AK-47",
             "plugin.cs2.weapons": "爪子刀 · AK-47 · USP-S · 闪光弹、烟雾弹"}
    live = Sample(values=vals, texts=texts, available=frozenset(set(vals) | set(texts)), index=1)
    live_only = Sample(values=vals, texts={"plugin.cs2.winner_text": "对局进行中"},
                       available=frozenset(set(vals) | {"plugin.cs2.winner_text"}), index=2)
    renderer = ThemeRenderer(None)
    hidden = renderer.render(theme, live, 1000.0)                     # 触发瞬间:弹窗不可见
    mid = renderer.render(theme, live, 1000.3)                        # 淡入一半
    full = renderer.render(theme, live, 1002.0)                       # 完全显示
    done = renderer.render(theme, live, 1007.0)                       # 5.4 秒后已淡出
    live_only_img = renderer.render(theme, live_only, 2000.0)
    blank = renderer.render(theme, Sample(index=1), 3000.0)
    assert hidden.size == (480, 480)
    assert mid.tobytes() != hidden.tobytes() and full.tobytes() != mid.tobytes()
    assert done.tobytes() == hidden.tobytes()                         # 弹窗结束后回到原本的比分板画面
    assert full.tobytes() != live_only_img.tobytes() and full.tobytes() != blank.tobytes()
    assert renderer.render_jpeg(theme, live, 1002.0, 85, None)[:2] == b"\xff\xd8"

    # change_key:动画进行中每拍要求重画,结束后稳定;触发文本清空后要求重画一次
    r2 = ThemeRenderer(None)
    k0 = r2.change_key(theme, live, 1000.0)
    k1 = r2.change_key(theme, live, 1000.2)
    assert k0 != k1
    k_done = r2.change_key(theme, live, 1007.0)
    assert k_done == r2.change_key(theme, live, 1008.0)
    cleared = Sample(values=vals, texts={"plugin.cs2.winner_text": "CT 获胜"},
                     available=frozenset(set(vals) | {"plugin.cs2.winner_text"}), index=2)
    assert r2.change_key(theme, cleared, 1008.0) != k_done

    # 每回合 MVP 弹窗:由 round_mvp_key 触发,淡入 → 停留 → 淡出后回到比分板
    round_texts = {"plugin.cs2.winner_text": "对局进行中", "plugin.cs2.round_mvp_name": "Alice",
                   "plugin.cs2.round_mvp_info": "CT · 第 12 回合 · 第 4 次 MVP",
                   "plugin.cs2.round_mvp_key": "12|Alice|4"}
    round_sample = Sample(values=vals, texts=round_texts,
                          available=frozenset(set(vals) | set(round_texts)), index=4)
    r3 = ThemeRenderer(None)
    t0 = 2000.0
    mb0 = r3.render(theme, round_sample, t0)
    mb_half = r3.render(theme, round_sample, t0 + 0.2)
    mb_full = r3.render(theme, round_sample, t0 + 1.0)
    mb_done = r3.render(theme, round_sample, t0 + 4.0)
    assert mb_half.tobytes() != mb0.tobytes() and mb_full.tobytes() != mb_half.tobytes()
    assert mb_done.tobytes() == mb0.tobytes()


MATCH_END = {
    "map": {"name": "de_mirage", "phase": "gameover", "round": 22,
            "team_ct": {"score": 13}, "team_t": {"score": 9},
            "round_wins": {"21": "t_win_bomb", "22": "ct_win_defuse"}},
    "player": {"name": "me", "team": {"side": "ct"}, "match_stats": {"kills": 18, "deaths": 14, "mvps": 4, "score": 60}},
    "allplayers": {
        "111": {"name": "Alice", "team": "CT", "match_stats": {"kills": 22, "deaths": 12, "mvps": 6, "score": 78},
                "music_kit": {"name": "Hotline Miami"}},
        "222": {"name": "Bob", "team": "T", "match_stats": {"kills": 20, "deaths": 15, "mvps": 5, "score": 71}},
    },
}


def test_cs2_match_result_helpers():
    from app.plugins.builtin.cs2_status import plugin as mod

    res = mod._match_result(MATCH_END, None)
    assert res["winner"] == "CT" and res["score_ct"] == 13 and res["score_t"] == 9
    assert res["mvp"]["name"] == "Alice" and res["mvp"]["mvps"] == 6 and res["mvp"]["source"] == "allplayers"
    assert res["mvp"]["music_kit"] == "Hotline Miami"
    assert res["reason"] == "拆除炸弹" and res["reason_code"] == "ct_win_defuse"

    assert mod._reason_text("t_win_bomb") == "引爆炸弹"
    assert mod._reason_text("ct_win_time") == "耗尽时间"
    assert mod._reason_text("t_win_elimination") == "歼灭对手"
    assert mod._reason_text("ct_win_hostage_rescue") == "解救人质"
    assert mod._reason_text(None) is None and mod._reason_text("weird_code") == "weird_code"

    live = {**MATCH_END, "map": {**MATCH_END["map"], "phase": "live"}}
    assert mod._match_result(live, None) is None

    t_win = {**MATCH_END, "map": {**MATCH_END["map"], "team_ct": {"score": 8}, "team_t": {"score": 13}}}
    assert mod._match_result(t_win, None)["winner"] == "T"
    draw = {**MATCH_END, "map": {**MATCH_END["map"], "team_ct": {"score": 12}, "team_t": {"score": 12}}}
    assert mod._match_result(draw, None)["winner"] == "DRAW"

    # 没有 allplayers:退回本机玩家
    local = {"map": MATCH_END["map"], "player": MATCH_END["player"]}
    res_local = mod._match_result(local, None)
    assert res_local["mvp"]["name"] == "me" and res_local["mvp"]["mvps"] == 4 and res_local["mvp"]["source"] == "player"
    assert res_local["mvp"]["music_kit"] is None

    # MVP 次数并列时按 score / kills / 更少死亡 排
    tie = {"map": MATCH_END["map"], "allplayers": {
        "a": {"name": "A", "match_stats": {"mvps": 5, "score": 60, "kills": 15, "deaths": 10}},
        "b": {"name": "B", "match_stats": {"mvps": 5, "score": 65, "kills": 14, "deaths": 12}},
    }}
    assert mod._match_result(tie, None)["mvp"]["name"] == "B"
    zero = {"map": MATCH_END["map"], "allplayers": {"a": {"name": "A", "match_stats": {"mvps": 0}}}}
    assert mod._match_result(zero, None)["mvp"] is None

    # 没有 round_wins:用 last_round 兜底
    no_rw = {**MATCH_END, "map": {k: v for k, v in MATCH_END["map"].items() if k != "round_wins"}}
    assert mod._match_result(no_rw, {"round": 22, "team": "CT", "reason": "ct_win_defuse"})["reason"] == "拆除炸弹"
    assert mod._match_result(no_rw, {"round": 22, "team": "CT", "reason": None})["reason"] == "CT 赢下最后一回合"


def test_cs2_match_end_sensors_and_scene(cs2, monkeypatch):
    manager, port = cs2
    scene = manager.get_scene(CS2, "cs2_status")
    sampler = dict(manager.sensor_samplers())
    monkeypatch.setattr("psutil.process_iter", lambda *a, **k: iter([FakeProc("cs2.exe")]))
    time.sleep(0.55)

    assert _post(port, PAYLOAD) == 200                       # 对局进行中
    tsa = dict(manager.text_sensor_samplers())
    assert sampler["plugin.cs2.match_over"]() == 0.0
    assert sampler["plugin.cs2.winner"]() == 0.0
    assert sampler["plugin.cs2.mvps"]() is None
    assert tsa["plugin.cs2.winner_text"]() == "对局进行中"
    assert tsa["plugin.cs2.mvp_name"]() is None and tsa["plugin.cs2.music_kit"]() is None
    live_img = scene.render(_ctx())

    assert _post(port, MATCH_END) == 200                     # 对局结束
    assert sampler["plugin.cs2.match_over"]() == 1.0
    assert sampler["plugin.cs2.winner"]() == 1.0
    assert sampler["plugin.cs2.mvps"]() == 4.0
    assert sampler["plugin.cs2.mvp_mvps"]() == 6.0
    assert tsa["plugin.cs2.winner_text"]() == "CT 获胜"
    assert tsa["plugin.cs2.mvp_name"]() == "Alice"
    assert tsa["plugin.cs2.mvp_reason"]() == "拆除炸弹"
    assert tsa["plugin.cs2.music_kit"]() == "Hotline Miami"
    # 文本传感器进入采集器快照与 /api/sensors 定义
    from app.sensors.collector import SensorCollector

    class _Store:
        settings = type("S", (), {"sensor_interval": 1.0, "nvidia_enabled": False})()

    snap = SensorCollector(_Store(), providers=[], plugin_manager=manager).tick()
    assert snap.texts["plugin.cs2.mvp_name"] == "Alice" and snap.texts["plugin.cs2.winner_text"] == "CT 获胜"
    assert "plugin.cs2.mvp_reason" in snap.available
    defs = {d["key"]: d for d in SensorCollector(_Store(), providers=[], plugin_manager=manager).definitions()}
    assert defs["plugin.cs2.mvp_name"]["kind"] == "text" and defs["plugin.cs2.hp"]["kind"] == "number"
    end_img = scene.render(_ctx())
    assert end_img.size == (480, 480) and end_img.tobytes() != live_img.tobytes()

    # T 胜 + 没有 allplayers / round_wins:走本机玩家 + last_round 兜底
    local_end = {"map": {"name": "de_nuke", "phase": "gameover", "round": 18,
                         "team_ct": {"score": 6}, "team_t": {"score": 13}},
                 "round": {"phase": "over", "win_team": "T"},
                 "player": {"name": "me", "team": {"side": "t"},
                            "match_stats": {"kills": 10, "deaths": 9, "mvps": 2, "score": 40}}}
    assert _post(port, local_end) == 200
    assert sampler["plugin.cs2.winner"]() == 2.0
    assert sampler["plugin.cs2.mvps"]() == 2.0
    assert sampler["plugin.cs2.mvp_mvps"]() == 2.0
    assert tsa["plugin.cs2.winner_text"]() == "T 获胜" and tsa["plugin.cs2.mvp_name"]() == "me"
    assert tsa["plugin.cs2.mvp_reason"]() == "T 赢下最后一回合" and tsa["plugin.cs2.music_kit"]() is None
    img_t = scene.render(_ctx())
    assert img_t.tobytes() != end_img.tobytes()
    assert scene.render(_ctx((120, 120))).size == (120, 120)


def test_cs2_popup_opacity_timeline():
    from app.plugins.builtin.cs2_status import plugin as mod

    assert mod._popup_opacity(-1.0) == 0.0
    assert mod._popup_opacity(0.0) == 0.0
    assert 0.0 < mod._popup_opacity(mod.POPUP_FADE_IN * 0.5) < 1.0
    assert mod._popup_opacity(mod.POPUP_FADE_IN) == 1.0
    assert mod._popup_opacity(mod.POPUP_FADE_IN + mod.POPUP_HOLD * 0.5) == 1.0
    mid_out = mod.POPUP_FADE_IN + mod.POPUP_HOLD + mod.POPUP_FADE_OUT * 0.5
    assert abs(mod._popup_opacity(mid_out) - 0.5) < 1e-6
    assert mod._popup_opacity(mod.POPUP_FADE_IN + mod.POPUP_HOLD + mod.POPUP_FADE_OUT + 0.1) == 0.0


def test_cs2_scene_mvp_popup_fades_in_and_out(cs2, monkeypatch):
    manager, port = cs2
    scene = manager.get_scene(CS2, "cs2_status")
    monkeypatch.setattr("psutil.process_iter", lambda *a, **k: iter([FakeProc("cs2.exe")]))
    clock = {"now": 2_000_000.0}
    monkeypatch.setattr(time, "time", lambda: clock["now"])
    assert scene.render(_ctx()).size == (480, 480)                     # 触发一次进程检测(运行中)
    assert _post(port, MATCH_END) == 200
    base = scene.render(_ctx())                                        # 刚结束:弹窗 opacity = 0
    clock["now"] += 1.5
    shown = scene.render(_ctx())                                       # 淡入完成、停留中
    clock["now"] += 10.0
    done = scene.render(_ctx())                                        # 淡出结束
    assert shown.tobytes() != base.tobytes()
    assert done.tobytes() == base.tobytes()                           # 回到战报画面
    # 下一局开始(phase 离开 gameover)后再结束,动画会重新播放
    live = {"map": {"name": "de_nuke", "phase": "live", "round": 1, "team_ct": {"score": 0}, "team_t": {"score": 0}}}
    assert _post(port, live) == 200
    clock["now"] += 1.0
    assert _post(port, MATCH_END) == 200
    clock["now"] += 1.5
    replayed = scene.render(_ctx())
    assert replayed.tobytes() == shown.tobytes()
