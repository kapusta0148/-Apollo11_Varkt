#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Запись телеметрии полёта Apollo 11 в KSP через kRPC — параллельно с автопилотом saturn_v_apollo11.py.

Логгер подключается к игре отдельным клиентом kRPC и ничего не трогает в управлении, поэтому его можно
запускать до автопилота, во время полёта и останавливать в любой момент. Он всегда пишет активный корабль:
когда автопилот переключается между CSM и LM, логгер переключается вместе с ним.

Запуск (в отдельном окне терминала, ДО автопилота, ракета на стартовом столе):
    python ksp/ksp_logger.py
Только снимок ракеты и констант Кербина/Муны, без записи полёта:
    python ksp/ksp_logger.py --snapshot
Остановка: Ctrl+C (или сам остановится через 10 с после приводнения на Кербине).

Что получается в ksp/logs/<дата_время>/:
  telemetry.csv  — строка на каждые 0,1 с игрового времени, пока работает двигатель или корабль летит
                   в атмосфере, и на каждые 5 с на пассивных участках (при ускорении времени — реже);
  events.csv     — события: отрыв от стола, зажигание и выключение двигателей, отделение деталей,
                   смена активного корабля, переход в сферу влияния другого тела, смена фазы автопилота;
  vessel_start.json — снимок ракеты на старте: каждая деталь (масса, сухая масса, топливо, ступень),
                   двигатели (тяга, удельный импульс у земли и в пустоте) и константы Кербина и Муны
                   (μ, радиус, вращение, атмосфера по высотам) — из них берутся константы для модели;
  meta.json      — параметры записи.

Все величины в СИ: метры, секунды, килограммы, ньютоны, паскали; углы — в градусах.
Время: ut — игровое время KSP, met — время от отрыва от стола (как T+ в журнале автопилота).
Фаза автопилота берётся из saturn_v_state.json, который автопилот пишет рядом с собой.
"""
import argparse
import csv
import json
import math
import os
import sys
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_CANDIDATES = [
    os.path.join(HERE, "saturn_v_state.json"),
    os.path.join(HERE, "..", "auto_pilot&craft", "saturn_v_state.json"),
    os.path.join(os.getcwd(), "saturn_v_state.json"),
]
RESOURCES = ("LiquidFuel", "Oxidizer", "MonoPropellant")
BODIES = ("Kerbin", "Mun")
THRUST_ON = 1_000.0          # Н: двигатель считается работающим выше этой тяги
SIT_HOLD = 3.0          # с игрового времени: столько должно продержаться новое состояние (situation)
GROUND = ("pre_launch", "landed", "splashed")

COLUMNS = [
    "ut", "met", "phase", "vessel", "body", "situation", "stage", "warp",
    "mass", "dry_mass", "thrust", "available_thrust", "isp", "throttle",
    "altitude", "surface_altitude",
    "speed_surface", "vertical_speed", "horizontal_speed", "speed_orbital",
    "g_force", "dynamic_pressure", "static_pressure", "atmosphere_density", "mach", "drag",
    "pitch", "heading", "roll", "angle_of_attack",
    "apoapsis", "periapsis", "inclination", "eccentricity",
    "latitude", "longitude",
    "x", "y", "z", "vx", "vy", "vz",
    "liquid_fuel", "oxidizer", "monoprop",
]


# ------------------------------------------------------------------------------------------
def enum_name(value):
    """VesselSituation.flying -> 'flying'."""
    return str(value).split(".")[-1]


def fmt(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            return ""
        return f"{v:.10g}"
    return v


class Probe:
    """Потоки kRPC одного корабля у одного небесного тела.
    При смене активного корабля или тела создаётся заново (системы координат меняются)."""

    def __init__(self, conn, vessel):
        self.conn, self.vessel = conn, vessel
        self.streams, self.missing = {}, []
        self.body = vessel.orbit.body
        self.body_name = self.body.name
        try:                                    # космонавт вне корабля (EVA)
            self.eva = enum_name(vessel.type) == "eva"
        except Exception:
            self.eva = False
        self.has_atm = self.body.has_atmosphere
        self.atm_depth = self.body.atmosphere_depth if self.has_atm else 0.0
        inertial = self.body.non_rotating_reference_frame
        fl = vessel.flight()                                  # высота, углы, аэродинамика
        fs = vessel.flight(self.body.reference_frame)         # скорости относительно поверхности
        orb, ctrl, res = vessel.orbit, vessel.control, vessel.resources
        add = self._add
        for key in ("name", "situation", "mass", "dry_mass", "thrust", "available_thrust", "specific_impulse"):
            add(key, getattr, vessel, key)
        add("stage", getattr, ctrl, "current_stage")
        add("throttle", getattr, ctrl, "throttle")
        for key in ("mean_altitude", "surface_altitude", "g_force", "dynamic_pressure", "static_pressure",
                    "atmosphere_density", "mach", "pitch", "heading", "roll", "angle_of_attack",
                    "latitude", "longitude"):
            add(key, getattr, fl, key)
        for key in ("speed", "vertical_speed", "horizontal_speed", "drag"):
            add("s_" + key, getattr, fs, key)
        for key in ("speed", "apoapsis_altitude", "periapsis_altitude", "inclination", "eccentricity"):
            add("o_" + key, getattr, orb, key)
        add("pos", vessel.position, inertial)
        add("vel", vessel.velocity, inertial)
        for r in RESOURCES:
            add(r, res.amount, r)

    def _add(self, key, func, *args):
        try:
            self.streams[key] = self.conn.add_stream(func, *args)
        except Exception:                                    # старый kRPC без этого свойства — столбец пустой
            self.missing.append(key)

    def get(self, key):
        st = self.streams.get(key)
        return st() if st is not None else None

    def close(self):
        for st in self.streams.values():
            try:
                st.remove()
            except Exception:
                pass
        self.streams = {}


class StateFile:
    """Фаза и T0 из saturn_v_state.json автопилота (читается не чаще раза в секунду)."""

    def __init__(self, path):
        self.path = path
        self.data, self.mtime = {}, None

    def poll(self):
        if not self.path:
            return self.data
        try:
            m = os.path.getmtime(self.path)
            if m != self.mtime:
                with open(self.path, encoding="utf-8") as fh:
                    self.data = json.load(fh)
                self.mtime = m
        except (OSError, ValueError):
            pass
        return self.data


def find_state_file(explicit):
    """saturn_v_state.json лежит рядом с автопилотом. Файла может ещё не быть (автопилот создаст его при
    старте) — тогда берём путь в папке, где лежит автопилот."""
    if explicit:
        return explicit
    for p in STATE_CANDIDATES:
        if os.path.exists(p):
            return os.path.normpath(p)
    for p in STATE_CANDIDATES:
        if os.path.exists(os.path.join(os.path.dirname(p), "saturn_v_apollo11.py")):
            return os.path.normpath(p)
    return None


# ------------------------------------------------------------------------------------------
def body_constants(sc):
    """Константы Кербина и Муны прямо из игры — для модели в масштабе KSP."""
    out = {}
    for name in BODIES:
        try:
            b = sc.bodies[name]
        except Exception:
            continue
        d = dict(gravitational_parameter=b.gravitational_parameter, equatorial_radius=b.equatorial_radius,
                 surface_gravity=b.surface_gravity, rotational_period=b.rotational_period,
                 rotational_speed=b.rotational_speed, sphere_of_influence=b.sphere_of_influence,
                 has_atmosphere=b.has_atmosphere, atmosphere_depth=b.atmosphere_depth)
        try:
            o = b.orbit
            if o is not None and o.body.name != name:
                d.update(orbit_semi_major_axis=o.semi_major_axis, orbit_period=o.period,
                         orbit_inclination_deg=math.degrees(o.inclination))
        except Exception:
            pass
        if b.has_atmosphere:
            table = []
            for h in range(0, int(b.atmosphere_depth) + 1, 1_000):
                try:
                    table.append(dict(altitude=h, pressure=b.pressure_at(h), density=b.density_at(h)))
                except Exception:
                    table = None
                    break
            d["atmosphere_table"] = table
        out[name] = d
    return out


def vessel_snapshot(conn, vessel, path, print_table=True):
    """Все детали корабля, двигатели и группы отделения. Занимает 1–3 с (сотни запросов к игре)."""
    sc = conn.space_center
    parts = []
    for p in vessel.parts.all:
        d = dict(name=p.name, title=p.title, mass=p.mass, dry_mass=p.dry_mass,
                 stage=p.stage, decouple_stage=p.decouple_stage)
        res = {}
        for r in p.resources.all:
            res[r.name] = dict(amount=r.amount, max=r.max, density=r.density)
        if res:
            d["resources"] = res
        e = p.engine
        if e is not None:
            d["engine"] = dict(max_thrust_now=e.max_thrust, max_vacuum_thrust=e.max_vacuum_thrust,
                               isp_vacuum=e.vacuum_specific_impulse,
                               isp_sea_level=e.kerbin_sea_level_specific_impulse,
                               propellants=list(e.propellant_names))
        parts.append(d)

    groups = {}
    for d in parts:
        g = groups.setdefault(d["decouple_stage"], dict(parts=0, mass=0.0, dry_mass=0.0, propellant=0.0,
                                                        engines={}, names=set()))
        g["parts"] += 1
        g["mass"] += d["mass"]
        g["dry_mass"] += d["dry_mass"]
        g["names"].add(d["name"])
        for rn, r in d.get("resources", {}).items():
            if rn in ("LiquidFuel", "Oxidizer"):
                g["propellant"] += r["amount"] * r["density"]
        if "engine" in d:
            k = d["name"]
            e = d["engine"]
            g["engines"].setdefault(k, dict(count=0, vacuum_thrust=e["max_vacuum_thrust"],
                                            isp_vacuum=e["isp_vacuum"], isp_sea_level=e["isp_sea_level"]))
            g["engines"][k]["count"] += 1
    stage_table = []
    for ds in sorted(groups, reverse=True):
        g = groups[ds]
        stage_table.append(dict(decouple_stage=ds, parts=g["parts"], mass=g["mass"], dry_mass=g["dry_mass"],
                                propellant=g["propellant"], engines=g["engines"], part_names=sorted(g["names"])))

    snap = dict(vessel=vessel.name, ut=sc.ut, situation=enum_name(vessel.situation),
                total_mass=vessel.mass, total_dry_mass=vessel.dry_mass, parts_count=len(parts),
                stages=stage_table, parts=parts, bodies=body_constants(sc))
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(snap, fh, ensure_ascii=False, indent=1)

    if print_table:
        print(f"\nСнимок «{vessel.name}»: {len(parts)} деталей, масса {vessel.mass / 1000:.2f} т, "
              f"сухая {vessel.dry_mass / 1000:.2f} т -> {path}")
        print(f"{'группа':>6} {'деталей':>7} {'масса, т':>9} {'сухая, т':>9} {'топливо, т':>10}  двигатели")
        for g in stage_table:
            eng = "; ".join(f"{e['count']}×{n} {e['vacuum_thrust'] / 1000:.0f} кН, Iуд {e['isp_sea_level']:.0f}/"
                            f"{e['isp_vacuum']:.0f} с" for n, e in g["engines"].items())
            print(f"{g['decouple_stage']:>6} {g['parts']:>7} {g['mass'] / 1000:>9.3f} {g['dry_mass'] / 1000:>9.3f} "
                  f"{g['propellant'] / 1000:>10.3f}  {eng}")
        for name, b in snap["bodies"].items():
            print(f"{name}: μ = {b['gravitational_parameter']:.6g} м³/с², R = {b['equatorial_radius']:.0f} м, "
                  f"атмосфера до {b['atmosphere_depth']:.0f} м" if b["has_atmosphere"] else
                  f"{name}: μ = {b['gravitational_parameter']:.6g} м³/с², R = {b['equatorial_radius']:.0f} м")
    return snap


# ------------------------------------------------------------------------------------------
class Recorder:
    def __init__(self, conn, args, out_dir):
        self.conn, self.args, self.out = conn, args, out_dir
        self.sc = conn.space_center
        self.state = StateFile(find_state_file(args.state))
        self.tel_fh = open(os.path.join(out_dir, "telemetry.csv"), "w", newline="", encoding="utf-8")
        self.ev_fh = open(os.path.join(out_dir, "events.csv"), "w", newline="", encoding="utf-8")
        self.tel = csv.writer(self.tel_fh)
        self.ev = csv.writer(self.ev_fh)
        self.tel.writerow(COLUMNS)
        self.ev.writerow(["ut", "met", "phase", "vessel", "event", "details"])
        self.probe = None
        self.t0 = None                 # момент отрыва (игровое время)
        self.phase = ""
        self.rows = self.events = 0
        self.last_row_ut = -1e18
        self.last_row_real = 0.0
        self.last_ut = -1e18
        self.prev = {}                 # прошлые значения для событий
        self.home = None
        self.splash_ut = None
        self.max_q = (0.0, None)
        self.max_g = (0.0, None)
        self.start_ut = None

    # --- служебное ---
    def met(self, ut):
        return None if self.t0 is None else ut - self.t0

    def event(self, ut, name, details=""):
        vname = self.prev.get("vessel", "")
        self.ev.writerow([fmt(ut), fmt(self.met(ut)), self.phase, vname, name, details])
        self.events += 1
        m = self.met(ut)
        stamp = f"T+{m:9.1f} с" if m is not None else "  (до старта)"
        print(f"[{stamp}] {name}: {details}", flush=True)

    def attach(self, vessel, ut):
        if self.probe is not None:
            self.probe.close()
        self.probe = Probe(self.conn, vessel)
        if self.probe.missing and not self.prev.get("missing_told"):
            self.prev["missing_told"] = True
            print(f"  (в этой версии kRPC нет: {', '.join(self.probe.missing)} — столбцы будут пустыми)")
        name = self.probe.get("name")
        body = self.probe.body_name
        if self.home is None:
            self.home = body
        if self.prev.get("vessel") is not None and name != self.prev["vessel"]:
            self.event(ut, "vessel_switch", f"{self.prev['vessel']} -> {name}")
        if self.prev.get("body") is not None and body != self.prev["body"]:
            self.event(ut, "soi", f"{self.prev['body']} -> {body}")
        if self.prev.get("vessel_obj") is None or vessel != self.prev["vessel_obj"]:
            self.prev["parts"] = len(vessel.parts.all)   # другой корабль: счёт деталей заново
        # тот же корабль после сбоя связи: число деталей не трогаем — отделение заметит slow_checks
        self.prev.update(vessel=name, body=body, vessel_obj=vessel)

    def sync_state(self, ut, sit):
        d = self.state.poll()
        ph, ph_ut = d.get("phase"), d.get("phase_ut")
        if ph and ph != self.phase and ph_ut is not None and ph_ut <= ut + 1:
            stale = sit == "pre_launch" and self.start_ut is not None and ph_ut < self.start_ut
            if not stale:
                self.phase = ph
                self.event(ut, "phase", ph)
        t0 = d.get("T0")
        if t0 is not None and t0 <= ut + 1:
            if self.t0 is None and sit not in ("pre_launch",):
                self.t0 = t0                                          # логгер запущен посреди полёта
                self.event(ut, "t0", f"T0 из saturn_v_state.json = {t0:.2f}")
            elif self.t0 is not None and t0 != self.t0 and abs(t0 - self.t0) < 10:
                self.t0 = t0                                          # точный момент отпускания фиксаторов

    # --- основной цикл ---
    def run(self):
        sc, a = self.sc, self.args
        ut_s = self.conn.add_stream(getattr, sc, "ut")
        active_s = self.conn.add_stream(getattr, sc, "active_vessel")
        try:
            warp_s = self.conn.add_stream(getattr, sc, "warp_rate")
        except Exception:
            warp_s = None
        self.start_ut = ut_s()
        last_slow = 0.0
        last_flush = time.time()
        print(f"Запись в {self.out}. Остановить — Ctrl+C", flush=True)
        while True:
            try:
                v = active_s()
                ut = ut_s()
            except Exception:
                time.sleep(0.5)                                       # смена сцены, загрузка — ждём
                continue
            try:
                if self.probe is None or v != self.probe.vessel:
                    self.attach(v, ut)
                    if self.rows == 0 and not a.no_snapshot:
                        self.try_start_snapshot(v)
                p = self.probe
                sit = enum_name(p.get("situation"))
                now = time.time()

                if ut < self.last_ut - 1.0:                           # загрузили сохранение (F9)
                    self.event(ut, "time_reverse", f"{self.last_ut:.1f} -> {ut:.1f} (загружено сохранение?)")
                    self.last_row_ut = -1e18
                    if self.t0 is not None and ut < self.t0:
                        self.t0 = None                                 # вернулись на стол — ждём новый старт

                if now - last_slow >= 1.0:                             # медленные проверки — раз в секунду
                    last_slow = now
                    self.slow_checks(v, ut, sit)

                self.check_situation(ut, sit)

                thrust = p.get("thrust") or 0.0
                on = thrust > THRUST_ON
                if on != self.prev.get("engine_on", False):
                    self.event(ut, "engine_on" if on else "engine_off",
                               f"тяга {thrust / 1000:.1f} кН, масса {p.get('mass') / 1000:.3f} т")
                    self.prev["engine_on"] = on
                    self.last_row_ut = -1e18                           # строка точно в момент события

                alt = p.get("mean_altitude") or 0.0
                warp = warp_s() if warp_s is not None else 1.0
                in_air = p.has_atm and alt < p.atm_depth and sit not in GROUND
                busy = on or (in_air and warp <= 1.0)
                dt = a.dt_active if busy else a.dt_coast
                # при ускорении времени — не чаще 20 строк в секунду реального времени
                if ut - self.last_row_ut >= dt and (busy or now - self.last_row_real >= 0.05):
                    self.write_row(ut, sit, warp)
                    self.last_row_ut, self.last_row_real = ut, now

                self.last_ut = ut
                if self.autostop(ut, sit):
                    break
                if now - last_flush > 1.0:
                    self.tel_fh.flush()
                    self.ev_fh.flush()
                    last_flush = now
            except KeyboardInterrupt:
                raise
            except Exception as ex:                                    # корабль исчез (разрушен, отделён)
                print(f"  (переподключаюсь к активному кораблю: {type(ex).__name__}: {ex})", flush=True)
                if self.probe is not None:
                    self.probe.close()
                self.probe = None
                time.sleep(0.3)
                continue
            time.sleep(0.005)

    def check_situation(self, ut, sit):
        """Событие situation. Отрыв от стола пишется сразу; остальные смены - только если новое
        состояние держится SIT_HOLD с игрового времени (иначе подскоки посадочных опор и шаги
        космонавта по Муне дают сотни событий landed <-> sub_orbital). У космонавта в открытом
        космосе (EVA) смены состояния не пишутся вовсе."""
        prev_sit = self.prev.get("situation")
        if prev_sit is None or sit == prev_sit:
            self.prev["situation"], self.prev["sit_cand"] = sit, None
            return
        if prev_sit == "pre_launch":
            if self.t0 is None:
                self.t0 = ut
                self.event(ut, "liftoff", f"масса {self.probe.get('mass') / 1000:.3f} т")
            self.event(ut, "situation", f"{prev_sit} -> {sit}")
            self.prev["situation"], self.prev["sit_cand"] = sit, None
            return
        if self.prev.get("sit_cand") != sit:
            self.prev["sit_cand"], self.prev["sit_cand_ut"] = sit, ut
            return
        if ut - self.prev["sit_cand_ut"] >= SIT_HOLD:
            if not self.probe.eva:
                self.event(self.prev["sit_cand_ut"], "situation", f"{prev_sit} -> {sit}")
            self.prev["situation"], self.prev["sit_cand"] = sit, None

    def try_start_snapshot(self, v):
        p = self.probe
        if (p.get("thrust") or 0.0) > THRUST_ON:
            return                                                     # не тормозим запись на активном участке
        try:
            vessel_snapshot(self.conn, v, os.path.join(self.out, "vessel_start.json"))
        except Exception as ex:
            print(f"  (снимок ракеты не удался: {ex})")

    def slow_checks(self, v, ut, sit):
        p = self.probe
        self.sync_state(ut, sit)
        if v.orbit.body.name != p.body_name:
            self.attach(v, ut)                               # событие soi пишет attach
            p = self.probe
        n = len(v.parts.all)
        old = self.prev.get("parts")
        if old is not None and n != old:
            self.event(ut, "parts", f"{old} -> {n} деталей, масса {p.get('mass') / 1000:.3f} т")
            self.last_row_ut = -1e18
        self.prev["parts"] = n
        name = p.get("name")
        if name != self.prev.get("vessel"):
            self.event(ut, "rename", f"{self.prev.get('vessel')} -> {name}")
            self.prev["vessel"] = name

    def write_row(self, ut, sit, warp):
        p = self.probe
        pos = p.get("pos") or (None, None, None)
        vel = p.get("vel") or (None, None, None)
        drag = p.get("s_drag")
        inc = p.get("o_inclination")
        q, g = p.get("dynamic_pressure"), p.get("g_force")
        row = [ut, self.met(ut), self.phase, p.get("name"), p.body_name, sit, p.get("stage"), warp,
               p.get("mass"), p.get("dry_mass"), p.get("thrust"), p.get("available_thrust"),
               p.get("specific_impulse"), p.get("throttle"),
               p.get("mean_altitude"), p.get("surface_altitude"),
               p.get("s_speed"), p.get("s_vertical_speed"), p.get("s_horizontal_speed"), p.get("o_speed"),
               g, q, p.get("static_pressure"), p.get("atmosphere_density"), p.get("mach"),
               math.sqrt(sum(c * c for c in drag)) if drag is not None else None,
               p.get("pitch"), p.get("heading"), p.get("roll"), p.get("angle_of_attack"),
               p.get("o_apoapsis_altitude"), p.get("o_periapsis_altitude"),
               math.degrees(inc) if inc is not None else None, p.get("o_eccentricity"),
               p.get("latitude"), p.get("longitude"),
               pos[0], pos[1], pos[2], vel[0], vel[1], vel[2],
               p.get("LiquidFuel"), p.get("Oxidizer"), p.get("MonoPropellant")]
        self.tel.writerow([fmt(x) for x in row])
        self.rows += 1
        if q is not None and q > self.max_q[0]:
            self.max_q = (q, self.met(ut))
        if g is not None and g > self.max_g[0] and sit not in GROUND:
            self.max_g = (g, self.met(ut))

    def autostop(self, ut, sit):
        if self.args.no_autostop or self.t0 is None:
            return False
        if sit in ("splashed", "landed") and self.probe.body_name == self.home and ut - self.t0 > 300:
            if self.splash_ut is None:
                self.splash_ut = ut
                self.event(ut, "touchdown", f"{sit} на {self.home}")
            elif ut - self.splash_ut > 10:
                print("Корабль на Кербине — запись закончена", flush=True)
                return True
        else:
            self.splash_ut = None
        return False

    def close(self):
        if self.probe is not None:
            self.probe.close()
        for fh in (self.tel_fh, self.ev_fh):
            try:
                fh.flush()
                fh.close()
            except Exception:
                pass
        mq = f"{self.max_q[0] / 1000:.1f} кПа на T+{self.max_q[1]:.0f} с" if self.max_q[1] is not None else "—"
        mg = f"{self.max_g[0]:.2f} g на T+{self.max_g[1]:.0f} с" if self.max_g[1] is not None else "—"
        print(f"\nЗаписано строк: {self.rows}, событий: {self.events}. Макс. скоростной напор {mq}, "
              f"макс. перегрузка {mg}.\nФайлы: {self.out}")


# ------------------------------------------------------------------------------------------
def connect(args):
    import krpc
    base = dict(name="Apollo 11 logger", address=args.address)
    # у клиента kRPC 0.8 один порт (port), у 0.4-0.5 - rpc_port и stream_port: пробуем оба варианта
    variants = (dict(port=args.rpc_port), dict(rpc_port=args.rpc_port, stream_port=args.stream_port))
    for extra in variants:
        try:
            return krpc.connect(**base, **extra)
        except TypeError:
            continue
    return krpc.connect(**base)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Запись телеметрии KSP через kRPC (параллельно с автопилотом)")
    ap.add_argument("--snapshot", action="store_true", help="только снимок ракеты и констант, без записи полёта")
    ap.add_argument("--out", help="папка для записи (по умолчанию ksp/logs/<дата_время>)")
    ap.add_argument("--state", help="путь к saturn_v_state.json автопилота (обычно находится сам)")
    ap.add_argument("--dt-active", type=float, default=0.1,
                    help="шаг записи при работающем двигателе и в атмосфере, с игрового времени (0.1)")
    ap.add_argument("--dt-coast", type=float, default=5.0, help="шаг записи на пассивных участках, с (5)")
    ap.add_argument("--no-snapshot", action="store_true", help="не делать снимок ракеты в начале записи")
    ap.add_argument("--no-autostop", action="store_true", help="не останавливаться после приводнения")
    ap.add_argument("--address", default="127.0.0.1")
    ap.add_argument("--rpc-port", type=int, default=50000)
    ap.add_argument("--stream-port", type=int, default=50001)
    args = ap.parse_args(argv)

    out = args.out or os.path.join(HERE, "logs", datetime.now().strftime("%Y-%m-%d_%H-%M-%S"))
    os.makedirs(out, exist_ok=True)
    try:
        conn = connect(args)
    except Exception as ex:
        print(f"Не удалось подключиться к kRPC ({ex}). Запущен ли сервер kRPC в игре?")
        return 1
    sc = conn.space_center
    vessel = sc.active_vessel

    if args.snapshot:
        vessel_snapshot(conn, vessel, os.path.join(out, f"vessel_{datetime.now():%H-%M-%S}.json"))
        conn.close()
        return 0

    import krpc
    meta = dict(started=datetime.now().isoformat(timespec="seconds"), ut=sc.ut, vessel=vessel.name,
                krpc_client=getattr(krpc, "__version__", "?"), args=vars(args), columns=COLUMNS)
    with open(os.path.join(out, "meta.json"), "w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=1)

    rec = Recorder(conn, args, out)
    try:
        rec.run()
    except KeyboardInterrupt:
        print("\nОстановлено (Ctrl+C)")
    finally:
        rec.close()
        try:
            conn.close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
