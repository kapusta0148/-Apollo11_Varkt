"""Автопилот миссии «Аполлон-11» для ракеты Saturn-V.craft (KSP 1.12 + Making History + kRPC).

От старта до посадки на Муну:   python saturn_v_apollo11.py
С любой фазы:                   python saturn_v_apollo11.py --phase transposition
Фазы: launch, tli, transposition, mcc, loi, descent

Ступени: S-IC (5 × Mastodon), S-II (5 × Skiff), S-IVB (Skiff), LM (посадочная ступень Terrier,
взлётная Spark), CSM (Wolfhound). Перевод экипажа из CM в LM kRPC не поддерживает:
скрипт останавливается и ждёт Enter. Состояние миссии — в saturn_v_state.json.
"""

import argparse
import json
import math
import os
import time
import traceback

import krpc

# Конфигурация
PARKING_ALT = 100_000      # парковочная орбита Kerbin, м (Аполлон-11: 191×189 км; Kerbin ~в 10 раз меньше)
LAUNCH_AZ = 90.0           # азимут пуска (Муна в экваториальной плоскости)
TOWER_CLEAR = 150.0        # высота прохода башни, м
TURN_START_SPEED = 40.0    # скорость начала программы тангажа, м/с
TURN_END_ALT = 60_000.0    # программа тангажа: к этой высоте нос ложится до TURN_END_PITCH
TURN_END_PITCH = 0.0       # (градусы над горизонтом)
TURN_EXP = 0.5             # форма программы: 90 − 90·(h/TURN_END_ALT)^TURN_EXP
AOA_SCALE = 2.0            # множитель допустимого угла атаки в плотных слоях (4° на макс. напоре)
MIN_TIME_TO_APO = 40.0     # не давать траектории «лечь» в атмосфере: время до апоцентра (с) выше 30 км
MAX_G_ASCENT = 4.0         # ограничение перегрузки на выведении (у «Сатурна-5» ~4 g)
CECO_G = 3.0               # отсечка центрального «Мастодонта» при такой перегрузке
CECO_TIME = 1e9            # (по времени не отсекаем: S-IC этой ракеты работает ~65 с)
S2_CECO_FRAC = 0.17        # отсечка центрального двигателя S-II при таком остатке топлива (Аполлон: T+7:40)
INTERSTAGE_DELAY = 30.0    # сброс межступенчатого обтекателя через столько секунд работы S-II (как у Аполлона)
SEP_COAST = 1.5            # пауза между отделением ступени и зажиганием следующей — не меньше, с
SEP_MIN_DIST = 4.0         # ...или пока отделённая ступень не отойдёт на столько метров,
SEP_MAX = 3.0              # ...но не дольше этого (на выведении пауза стоит скорости), с
LES_JETTISON_ALT = 45_000  # сброс САС: выше этой высоты...
LES_JETTISON_Q = 2_000     # ...и при скоростном напоре ниже этого, Па
TLI_MAX_ACCEL = 15.0       # м/с² — ограничение ускорения S-IVB на TLI

LUNAR_ALT = 30_000         # орбита CSM у Муны, м (у Аполлона-11: ~110 км над Луной ≈ 6 % её радиуса)
LOI1_APO = 150_000         # апоцентр после LOI-1, если SPS хватает на всё, м
SPS_RESERVE = 60.0         # м/с — запас SPS сверх TEI (коррекции на обратном пути)
DPS_LOI2 = True            # разрешить довыведение на круговую посадочным двигателем LM (если мало SPS)
INC_WEIGHT = 1.0           # «цена» 1° наклона орбиты у Муны (к экватору), м/с
PE_WEIGHT = 0.05           # небольшая добавка за 1 км ошибки перицентра (сама цена LOI её уже учитывает), м/с
FREE_RETURN_PENALTY = 25.0 # насколько хуже траектория без свободного возврата, м/с (мягкое предпочтение)
ENC_APO_MARGIN = 600_000.0 # апоцентр перелёта должен заходить за орбиту Муны хотя бы на столько, м
MCC1_MAX_DV = 150.0        # больше этого на поиск встречи после перестроения не тратится, м/с
DOI_PERI = 12_000          # наибольший перицентр после DOI, м (горы Муны до ~7 км)
DOI_PERI_MIN = 6_000       # наименьший перицентр после DOI, м
DOI_TERRAIN_MARGIN = 3_000 # запас над самым высоким рельефом на участке торможения, м
LM_BUDGET_CHECK = True     # не расстыковываться, если LM по оценке не хватит на посадку и взлёт
LM_ORBIT_ALT = 15_000      # орбита взлётной ступени LM, м
LAND_LON = None            # долгота посадки, ° (None — площадку выбирает скрипт)
AUTO_SITE = True           # выбирать место посадки: днём по местному времени Муны и на ровном месте
SUN_MIN_ELEV = 15.0        # Солнце над горизонтом в месте посадки не ниже этого (при посадке и при взлёте), °
PREFER_NEAR_SIDE = True    # при прочих равных — на стороне Муны, обращённой к Kerbin
MAX_SLOPE = 6.0            # допустимый уклон площадки, ° (опоры LM держат примерно до 10°)
SITE_REACH = 900.0         # на сколько метров LM может сместиться к площадке после торможения
H_APPROACH = 350.0         # высота над грунтом, на которой заканчивается торможение, м
H_FINAL = 60.0             # высота зависания над площадкой перед вертикальным снижением, м
V_APPROACH = 25.0          # наибольшая скорость горизонтального перелёта к площадке, м/с
SURFACE_STAY = 2 * 3600    # стоянка на Муне, с (Аполлон-11: 21 ч 36 мин)
CREW_PROMPTS = True        # просить перевести экипаж между CM и LM
FREE_RETURN = True         # TLI на траекторию свободного возврата (как у Аполлона-11)
WAIT_FOR_WINDOW = True     # ждать окно пуска на площадке
MORNING_LAUNCH = True      # стартовать утром по местному времени космодрома
LAUNCH_SUN_ELEV = 25.0     # высота Солнца над восточным горизонтом в момент старта, °
COAST_ORBITS = 1.5         # витков на парковочной орбите до TLI (Аполлон-11: ~1,5)
LAUNCH_DURATION = 300.0    # от старта до довыведения в апоцентре, с
DOWNRANGE_DEG = 25.0       # инерциальная дуга от старта до довыведения, градусы (модель)
LEG_CLEARANCE = 1.2        # запасное значение «ЦМ LM → низ опор», м (обычно мерится по габаритам)

PORT_MAX_FORCE = 25_000.0  # Н — предельная сила через стыковочный узел Clamp-O-Tron Jr
S4_LOI = True              # S-IVB остаётся в связке и выполняет LOI (топлива SPS не хватает на LOI и TEI)
RCS_ULLAGE = False         # осаждение топлива РСУ перед включением двигателя
RCS_ROT_MASS = 50_000.0    # корабли легче этого с маховиками поворачиваются только маховиками (CSM, CSM+LM, связка с S-IVB)
S4_LOI_MIN_DV = 420.0      # оставлять S-IVB, если у неё в связке хотя бы столько, м/с
REQUIRE_LM = True             # не лететь дальше TD&E без пристыкованного LM
TDE_STANDOFF = 15.0           # отход CSM от LM перед разворотом (между узлами), м
DOCK_ENTRY = 8.0              # точка входа на ось стыковки, м
DOCK_SAFE_R = 8.0             # безопасный боковой отступ при облёте, м
CSM_NAME = "Columbia"         # имена CSM и LM после расстыковки
LM_NAME = "Eagle"

G0 = 9.80665

# Имена деталей из Saturn-V.craft
S1_ENGINE = "LiquidEngineKE-1"            # 5 шт., S-IC
S1_TANKS = ["Size4.Tank.04", "Size4.EngineAdapter.01"]
S1_SEP = "EnginePlate4"                   # её развязыватель отделяет S-IC
SKIFF = "LiquidEngineRE-I2"               # 5 шт. на S-II (под EnginePlate4) и 1 на S-IVB (под EnginePlate3)
S2_TANKS = ["Size4.Tank.03"]
S2_SEP = "EnginePlate3"                   # её развязыватель отделяет S-II
INTERSTAGE = "fairingSize4"               # межступенчатый обтекатель S-II (замкнут на баке S-IVB)
S4_TANKS = ["Size3MediumTank"]
SLA_FAIRING = "fairingSize3"              # панели SLA вокруг LM
LM_SEP = "Decoupler.1"                    # LM ↔ S-IVB
ASC_SEP = "Decoupler.0"                   # взлётная ↔ посадочная ступень LM
SPS_ENGINE = "LiquidEngineRE-J10"         # «Wolfhound», SPS
CSM_TANKS = ["fuelTank"]
SM_SEP = "Decoupler.2"                    # CM ↔ SM
DESC_ENGINE = "liquidEngine3.v2"          # «Terrier», посадочный двигатель LM
DESC_TANKS = ["fuelTankSmallFlat", "miniFuelTank"]
ASC_ENGINE = "liquidEngineMini.v2"        # «Spark», взлётный двигатель LM
ASC_TANKS = ["MEMLander"]
LM_CAB = "MEMLander"
LM_PROP_PARTS = ["MEMLander"]             # баки взлётной ступени (их видят SPS и РСУ CSM через узел)
CM = "mk1-3pod"
NOSE = "Size1to0ServiceModule"            # переходник на носу CM (в нём парашюты, на нём носовой узел)
BPC = "fairingSize1"                      # перевёрнутый обтекатель — защитный кожух CM под САС
HEATSHIELD = "HeatShield2"
PORT = "dockingPort3"
LES = "LaunchEscapeSystem"
CLAMP = "launchClamp1"
MAIN_CHUTE = "parachuteRadial"            # 3 шт. в носовом переходнике (тормозных нет)

# Времена Аполлона-11 (для сравнения в логе)
HIST = {
    "liftoff": "0:00:00", "maxq": "0:01:06", "ceco1": "0:02:15", "oeco": "0:02:41",
    "s2ign": "0:02:44", "interstage": "0:03:12", "les": "0:03:18", "ceco2": "0:07:40",
    "s2cut": "0:09:08", "s4ign": "0:09:12", "orbit": "0:11:39", "tli": "2:44:16",
    "sep": "3:17:05", "dock1": "3:24:04", "extract": "4:17:03", "evasive": "4:40:01",
    "mcc2": "26:44:58", "loi1": "75:49:50", "loi2": "80:11:36", "undock": "100:12:00",
    "doi": "101:36:14", "pdi": "102:33:05", "land": "102:45:40", "eva": "109:24:15",
    "liftoff_lm": "124:22:01", "lm_orbit": "124:29:16", "dock2": "128:03:00",
    "lmjet": "130:09:31", "tei": "135:23:42", "mcc5": "150:29:57", "cmsm": "194:49:13",
    "ei": "195:03:06", "main": "195:13:00", "splash": "195:18:35",
}

conn = None
sc = None
KERBIN = None
MUN = None
V = None       # управляемый корабль
T0 = None      # момент старта (UT), сохраняется между запусками
STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "saturn_v_state.json")
STATE = {}


def connect():
    global conn, sc, KERBIN, MUN
    conn = krpc.connect(name="Saturn V Apollo 11")
    sc = conn.space_center
    KERBIN = sc.bodies["Kerbin"]
    MUN = sc.bodies["Mun"]


def load_state():
    global STATE, T0
    try:
        with open(STATE_FILE, encoding="utf-8") as fh:
            STATE = json.load(fh)
    except Exception:
        STATE = {}
    T0 = STATE.get("T0")


def save_state(**kw):
    STATE.update(kw)
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as fh:
            json.dump(STATE, fh, ensure_ascii=False, indent=1)
    except Exception as ex:
        print(f"  (не удалось сохранить состояние: {ex})")


# Векторы
def dot(a, b): return sum(x * y for x, y in zip(a, b))
def norm(a): return math.sqrt(dot(a, a))
def sub(a, b): return tuple(x - y for x, y in zip(a, b))
def add(a, b): return tuple(x + y for x, y in zip(a, b))
def mul(a, k): return tuple(x * k for x in a)


def unit(a):
    n = norm(a)
    return mul(a, 1.0 / n) if n > 0 else a


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def clamp(x, lo, hi): return max(lo, min(hi, x))


def any_perp(d):
    t = (1.0, 0.0, 0.0) if abs(d[0]) < 0.9 else (0.0, 1.0, 0.0)
    return unit(cross(d, t))


def angle_between(a, b):
    return math.acos(clamp(dot(unit(a), unit(b)), -1.0, 1.0))


# Лог и служебное
def met_str():
    met = (sc.ut - T0) if (T0 is not None and sc is not None) else 0.0
    sign = "-" if met < 0 else "+"
    met = abs(met)
    return f"T{sign}{int(met // 3600):03d}:{int(met % 3600 // 60):02d}:{int(met % 60):02d}"


def log(msg, hist=None):
    extra = f"   (Аполлон-11: T+{HIST[hist]})" if hist else ""
    print(f"[{met_str()}] {msg}{extra}", flush=True)


_last_status = [0.0]


def status(tag=""):
    """Раз в 15 с реального времени печатает состояние корабля и следит за электричеством."""
    if time.time() - _last_status[0] < 15:
        return
    _last_status[0] = time.time()
    try:
        power_check()
        o = V.orbit
        msg = (f"[{tag}] высота {V.flight(o.body.reference_frame).mean_altitude / 1000:.1f} км, "
               f"орбита {o.periapsis_altitude / 1000:.0f}×{o.apoapsis_altitude / 1000:.0f} км, "
               f"тяга {V.thrust / 1000:.0f} кН, дроссель {V.control.throttle:.2f}")
        try:
            msg += f", ошибка ориентации {V.auto_pilot.error:.1f}°"
        except Exception:
            pass
        log(msg)
    except Exception:
        pass


def sleep(dt=0.1): time.sleep(dt)


def ask(msg):
    """Просит игрока сделать то, чего kRPC не умеет, и ждёт Enter."""
    print("\n" + "=" * 70)
    print(msg)
    print("=" * 70, flush=True)
    try:
        input("Нажмите Enter, когда будет готово... ")
    except EOFError:
        print("(нет ввода с клавиатуры — продолжаю)")


_ap = {"vessel": None}


def use(vessel):
    global V
    if vessel is None:
        raise RuntimeError("Не найден нужный корабль (CSM/LM) — проверьте, что он рядом, и запустите фазу ещё раз")
    if sc.active_vessel != vessel:
        sc.active_vessel = vessel                 # далёкий корабль игра сначала загрузит
        t0 = time.time()
        while time.time() - t0 < 30:
            try:
                if sc.active_vessel == vessel:
                    break
            except Exception:
                pass
            time.sleep(0.5)
        time.sleep(2.0)
    V = vessel
    _ap["vessel"] = None
    rcs_rotation(True)                              # для лёгких кораблей с маховиками — выключит


def ensure_active():
    """Игра могла сменить активный корабль (например, после ускорения времени) — возвращаемся."""
    try:
        act = sc.active_vessel
        if act != V:
            log(f"Активным стал «{act.name}», а управляется «{V.name}» — возвращаюсь")
            sc.active_vessel = V
            _ap["vessel"] = None
            time.sleep(2.0)
    except Exception as ex:
        print(f"  (не удалось вернуть управляемый корабль: {ex})")


def body(): return V.orbit.body
def inertial(): return body().non_rotating_reference_frame
def flight(): return V.flight(body().reference_frame)


def warp_to(ut):
    try:
        V.control.throttle = 0.0
    except Exception:
        pass
    if ut - sc.ut > 20:
        sc.warp_to(ut)
        sleep(1.0)
    ensure_active()


# Детали
def parts_named(name, vessel=None):
    return (vessel or V).parts.with_name(name)


def has_part(name, vessel=None):
    return len(parts_named(name, vessel)) > 0


def engines_named(name, vessel=None):
    return [p.engine for p in parts_named(name, vessel) if p.engine is not None]


def neighbors(p):
    out = list(p.children)
    par = p.parent
    if par is not None:
        out.append(par)
    return out


def subtree(part):
    out, stack = [], [part]
    while stack:
        p = stack.pop()
        out.append(p)
        stack.extend(p.children)
    return out


def prop_kg(part):
    r = part.resources
    return 5.0 * (r.amount("LiquidFuel") + r.amount("Oxidizer"))


def tanks_prop(names, vessel=None):
    return sum(prop_kg(p) for n in names for p in parts_named(n, vessel))


def only_engines(group):
    """Включает только двигатели из group, остальные глушит."""
    want_ids = [g.part for g in group]
    for e in V.parts.engines:
        want = any(e.part == g for g in want_ids)
        if e.part.name == LES:
            continue
        if e.active != want:
            try:
                e.active = want
            except Exception as ex:
                print("  (не удалось переключить двигатель:", ex, ")")
    sleep(0.3)


def has_fuel(group):
    try:
        return any(e.has_fuel for e in group)
    except Exception:
        return False


def cutoff(group):
    for e in group:
        try:
            if e.active:
                e.active = False
        except Exception:
            pass


def centre_engine(group):
    """Центральный двигатель кластера = ближайший к центроиду."""
    ref = V.reference_frame
    pos = [e.part.position(ref) for e in group]
    c = tuple(sum(p[i] for p in pos) / len(pos) for i in range(3))
    return min(group, key=lambda e: norm(sub(e.part.position(ref), c)))


def group_isp(engines):
    f = sum(e.max_vacuum_thrust for e in engines)
    den = sum(e.max_vacuum_thrust / max(e.vacuum_specific_impulse, 1.0) for e in engines)
    return f / den if den > 0 else 0.0


def engines_under(plate_name, vessel=None):
    """Двигатели «Skiff», висящие на плите plate_name (S-II — EnginePlate4, S-IVB — EnginePlate3)."""
    out = []
    for p in parts_named(SKIFF, vessel):
        try:
            if p.engine is not None and any(n.name == plate_name for n in neighbors(p)):
                out.append(p.engine)
        except Exception:
            continue
    return out


def s1_engines():
    return engines_named(S1_ENGINE)


def s2_engines():
    return engines_under(S1_SEP)


def s4_engines():
    return engines_under(S2_SEP)


def port_on(vessel, neighbour_name):
    """Стыковочный узел, прикреплённый к детали neighbour_name (CM — нос CSM, MEMLander — верх LM)."""
    for dp in vessel.parts.docking_ports:
        try:
            if dp.part.name == PORT and neighbour_name in {q.name for q in neighbors(dp.part)}:
                return dp
        except Exception:
            continue
    return None


def control_from(part):
    """«Управлять отсюда»: ось «вперёд» корабля = ось этой детали."""
    try:
        if V.parts.controlling == part:
            return
    except Exception:
        pass
    try:
        V.parts.controlling = part
    except Exception as ex:
        print(f"  (не удалось сменить точку управления: {ex})")
    _rcs["signs"] = None                         # оси корабля сменились — РСУ откалибруем заново
    sleep(0.3)


def module_events(m, include_hidden=False):
    """[(имя, подпись, вызвать)] событий модуля детали — для старого и нового API kRPC."""
    out = []
    try:
        lst = m.event_list                          # kRPC ≥ 0.7
    except AttributeError:
        lst = None
    if lst is not None:
        for ev in lst:
            try:
                if include_hidden or (ev.visible and ev.active):
                    out.append((ev.name, ev.gui_name, ev.trigger))
            except Exception:
                continue
        return out
    try:
        for name in m.events:                       # kRPC ≤ 0.6: подписи видимых событий
            out.append((name, name, (lambda n=name: m.trigger_event(n))))
    except Exception:
        pass
    return out


def trigger_event(part, module_name, words, include_hidden=False, all_modules=False):
    """Вызывает событие модуля, в имени или подписи которого есть одно из слов."""
    fired = False
    for m in part.modules:
        if m.name != module_name:
            continue
        evs = module_events(m, include_hidden)
        done = False
        for w in words:
            for name, gui, fire in evs:
                if w.lower() in name.lower() or w.lower() in gui.lower():
                    try:
                        fire()
                        done = True
                        break
                    except Exception as ex:
                        print(f"  (событие «{gui}» не сработало: {ex})")
            if done:
                break
        if done:
            fired = True
            if not all_modules:
                return True
        else:
            print(f"  (события {module_name}: {[g for _, g, _ in evs]})")
    return fired


def trigger_action(part, module_name, words, all_modules=False):
    """То же для действий: kRPC ≥ 0.7 — action_list, до 0.7 — set_action."""
    fired = False
    for m in part.modules:
        if m.name != module_name:
            continue
        try:
            lst = m.action_list
        except AttributeError:
            lst = None
        if lst is not None:
            for a in lst:
                try:
                    if any(w.lower() in a.name.lower() or w.lower() in a.gui_name.lower() for w in words):
                        a.activated = True
                        fired = True
                        break
                except Exception:
                    continue
        else:
            try:
                for name in m.actions:
                    if any(w.lower() in name.lower() for w in words):
                        m.set_action(name, True)
                        fired = True
                        break
            except Exception:
                pass
        if fired and not all_modules:
            return True
    return fired


def jettison_fairing(name, label):
    """Сбрасывает обтекатель и проверяет, что он отделился."""
    ok = True
    for p in parts_named(name):
        f = p.fairing
        if f is None:
            continue
        for attempt in range(3):
            try:
                if f.jettisoned:
                    break
            except Exception:
                break
            if attempt == 0:
                try:
                    f.jettison()
                except Exception as ex:
                    print(f"  ({label}: {ex})")
            elif attempt == 1:
                trigger_event(p, "ModuleProceduralFairing", ["DeployFairing", "Deploy"], include_hidden=True)
            else:
                trigger_action(p, "ModuleProceduralFairing", ["Deploy"])
            sleep(0.6)
        try:
            if not f.jettisoned:
                ok = False
        except Exception:
            pass
    log(f"{label}: " + ("сброшен" if ok else "НЕ СБРОСИЛСЯ"))
    return ok


def nearest_with(name, exclude=(), max_dist=2_000):
    f = inertial()
    me = V.position(f)
    best, bd = None, 1e18
    for x in sc.vessels:
        if x == V or any(x == e for e in exclude):
            continue
        try:
            if x.orbit.body != body():
                continue
            d = norm(sub(x.position(f), me))
            if d > max_dist or d >= bd or not has_part(name, x):
                continue
        except Exception:
            continue
        best, bd = x, d
    return best, bd


def separate_stage(label, sep_part_name, old_engines, still_attached, departed_marker,
                   fairing=None, next_engines=None, ullage=True):
    """Разделение ступеней: выключение двигателей, развязыватель, проверка отделения."""
    ctrl = V.control
    if fairing and not jettison_fairing(fairing, "Межступенчатый обтекатель"):
        raise RuntimeError(f"{label}: обтекатель {fairing} не сбрасывается — разделение отменено, иначе "
                           "следующая ступень сожжёт эту. Сбросьте его вручную (ПКМ → Deploy) и продолжите.")
    cutoff(old_engines)
    ctrl.throttle = 0.0
    t0 = time.time()
    while V.thrust > 1_000 and time.time() - t0 < 3:
        sleep(0.1)
    fired = False
    for p in parts_named(sep_part_name):
        if p.decoupler is None:
            continue
        try:
            p.decoupler.decouple()
            fired = True
        except Exception as ex:
            print(f"  ({sep_part_name}: {ex})")
    sleep(0.5)
    if still_attached():
        for p in parts_named(sep_part_name):
            trigger_event(p, "ModuleDecouple", ["Decouple"], include_hidden=True)
        sleep(0.8)
    if still_attached():
        raise RuntimeError(f"{label}: ступень не отделилась ({sep_part_name} "
                           f"{'сработал' if fired else 'не сработал'}). Двигатель следующей ступени НЕ включён.")
    if not has_part(CM):
        use(vessel_with_cm())
        ctrl = V.control
    log(f"{label}: ступень отделилась")
    if ullage and RCS_ULLAGE:
        ctrl.rcs = True
        ctrl.forward = 1.0
    old_stage, d0 = nearest_with(departed_marker, max_dist=500)
    t0 = time.time()
    while time.time() - t0 < SEP_MAX:              # ждём, пока ступень отойдёт (но не дольше SEP_MAX)
        if time.time() - t0 >= SEP_COAST:
            if old_stage is None:
                break
            try:
                d = norm(sub(old_stage.position(inertial()), V.position(inertial())))
            except Exception:
                break
            if d - d0 >= SEP_MIN_DIST:
                break
        sleep(0.1)
    if next_engines:
        only_engines(next_engines)
        ctrl.throttle = 0.3
        sleep(1.0)
    ctrl.forward = 0.0


def decouple_port(port):
    """Расцепляет узел, закреплённый в ангаре («Decouple Node»), либо расстыковывает."""
    if trigger_event(port.part, "ModuleDockingNode", ["Decouple"]):
        return True
    try:
        port.undock()
        return True
    except Exception as ex:
        print(f"  (расстыковка не сработала: {ex})")
    return False


def lm_attached(vessel=None):
    return has_part(CM, vessel) and has_part(LM_CAB, vessel)


def lm_prop_lock(lock, vessel=None):
    """Закрывает баки LM, пока он пристыкован к CSM."""
    v = vessel or V
    if lock and not has_part(CM, v):
        return
    n = 0
    for name in LM_PROP_PARTS:
        for p in parts_named(name, v):
            for r in p.resources.all:
                if r.name in ("LiquidFuel", "Oxidizer", "MonoPropellant") and r.enabled == lock:
                    try:
                        r.enabled = not lock
                        n += 1
                    except Exception:
                        pass
    if n:
        log("Баки LM " + ("закрыты (LM пристыкован)" if lock else "открыты"))


def power_check():
    """Топливные элементы SM включаются при разряде батарей и выключаются при заряде (как на Аполлоне)."""
    try:
        r = V.resources
        mx = r.max("ElectricCharge")
        if mx <= 0:
            return
        frac = r.amount("ElectricCharge") / mx
        for p in parts_named("FuelCellArray"):
            rc = p.resource_converter
            if rc is None:
                continue
            on = rc.active(0)
            if frac < 0.10 and not on:
                rc.start(0)
                log("Батареи разряжены — включены топливные элементы (они расходуют топливо SPS!)")
            elif frac > 0.45 and on:
                rc.stop(0)
    except Exception:
        pass


# Ориентация
def _ap_engage(ap, on):
    """kRPC ≥ 0.6: свойство AutoPilot.engaged; kRPC ≤ 0.5: методы engage()/disengage()."""
    if hasattr(type(ap), "engaged"):
        ap.engaged = on
    elif on:
        ap.engage()
    else:
        ap.disengage()


def ap_on():
    """Включает автопилот kRPC (только при смене корабля, чтобы не сбрасывать его регуляторы)."""
    if _ap["vessel"] is None or _ap["vessel"] != V:
        _ap_engage(V.auto_pilot, True)
        _ap["vessel"] = V


def ap_off():
    try:
        _ap_engage(V.auto_pilot, False)
    except Exception:
        pass
    _ap["vessel"] = None


def ap_error():
    try:
        return V.auto_pilot.error
    except Exception:
        return 180.0


def hold_stability():
    ap_off()
    V.control.sas = True
    try:
        V.control.sas_mode = sc.SASMode.stability_assist
    except Exception:
        pass


def aim(direction, frame):
    ap = V.auto_pilot
    V.control.sas = False
    ap.reference_frame = frame
    ap.target_direction = direction
    ap_on()


def aim_pitch_heading(pitch, heading):
    ap = V.auto_pilot
    V.control.sas = False
    ap.reference_frame = V.surface_reference_frame
    ap.target_pitch_and_heading(pitch, heading)
    ap_on()


def wait_aim(tol=3.0, timeout=120):
    t = time.time()
    while ap_error() > tol and time.time() - t < timeout:
        status("ориентация")
        sleep(0.2)


# РСУ: калибровка и трансляция
_rcs = {"signs": None, "working": 3}


def rel_vel(tgt):
    f = inertial()
    return sub(V.velocity(f), tgt.velocity(f))


def rcs_calibrate(ref_vessel, pulse=0.6):
    """Определяет короткими импульсами, куда толкают РСУ по осям right/forward/up."""
    ctrl = V.control
    ctrl.rcs = True
    signs = [1.0, 1.0, -1.0]                     # ожидаемо: right→+x, forward→+y, up→−z
    _rcs["working"] = 0
    for axis, attr in ((0, "right"), (1, "forward"), (2, "up")):
        def vv():
            return sc.transform_direction(rel_vel(ref_vessel), inertial(), V.reference_frame)
        t_a, v_a = time.time(), vv()                # сначала — «фон»: взаимный дрейф кораблей на орбите
        sleep(0.4)
        t_b, v0 = time.time(), vv()
        drift = mul(sub(v0, v_a), 1.0 / max(t_b - t_a, 0.05))
        setattr(ctrl, attr, 1.0)
        sleep(pulse)
        setattr(ctrl, attr, 0.0)
        sleep(0.3)
        dv = sub(sub(vv(), v0), mul(drift, time.time() - t_b))
        k = max(range(3), key=lambda i: abs(dv[i]))
        if abs(dv[k]) > 0.004 and k == axis:
            signs[axis] = 1.0 if dv[axis] > 0 else -1.0
            _rcs["working"] += 1
        else:
            print(f"  (калибровка РСУ «{attr}»: отклик {tuple(round(x, 3) for x in dv)} — оставляю по умолчанию)")
        setattr(ctrl, attr, -1.0)                 # гасим набранную скорость
        sleep(pulse)
        setattr(ctrl, attr, 0.0)
        sleep(0.2)
    _rcs["signs"] = signs
    return signs


def rcs_translate(delta_inertial, gain=3.0):
    """Нужное изменение скорости (в инерциальной СК) → команды трансляции РСУ."""
    s = _rcs["signs"] or [1.0, 1.0, -1.0]
    d = sc.transform_direction(delta_inertial, inertial(), V.reference_frame)
    c = V.control
    c.right = clamp(gain * d[0] * s[0], -1, 1)
    c.forward = clamp(gain * d[1] * s[1], -1, 1)
    c.up = clamp(gain * d[2] * s[2], -1, 1)


def rcs_stop():
    c = V.control
    c.right = c.forward = c.up = 0.0


def null_rel_velocity(tgt, tol=0.03, timeout=90):
    t0 = time.time()
    while time.time() - t0 < timeout:
        v = rel_vel(tgt)
        if norm(v) < tol:
            break
        rcs_translate(mul(v, -1), gain=4.0)
        sleep(0.1)
    rcs_stop()


def move_away(tgt, speed, dist, timeout=180):
    """Отходит от корабля tgt со скоростью speed до расстояния dist (по ЦМ)."""
    f = inertial()
    t0 = time.time()
    while time.time() - t0 < timeout:
        rel = sub(V.position(f), tgt.position(f))
        if norm(rel) >= dist:
            break
        rcs_translate(sub(mul(unit(rel), speed), rel_vel(tgt)))
        sleep(0.1)
    rcs_stop()


# Манёвры
def make_node(ut, prograde=0.0, normal=0.0, radial=0.0):
    ensure_active()
    return V.control.add_node(ut, prograde=prograde, normal=normal, radial=radial)


def burn_time(dv, max_accel=None):
    f = V.available_thrust
    if max_accel:
        f = min(f, max_accel * V.mass)
    isp = V.specific_impulse * G0
    if f <= 0 or isp <= 0:
        return 0.0
    return isp * V.mass * (1 - math.exp(-abs(dv) / isp)) / f


def staged_burn_time(dv, stages, cap=None, m0=None):
    """Время работы для Δv по цепочке ступеней (с ограничением ускорения) и недостающий остаток Δv."""
    m = m0 if m0 is not None else V.mass
    t, rem = 0.0, dv
    for st in stages:
        F = sum(e.max_vacuum_thrust for e in st["engines"])
        ve = group_isp(st["engines"]) * G0
        prop = st["prop"] if st["prop"] is not None else 0.98 * m
        if F <= 0 or ve <= 0 or prop <= 0:
            continue
        dv_st = ve * math.log(m / max(m - prop, 1.0))
        use_dv = min(rem, dv_st)
        n = 60
        step = use_dv / n
        for _ in range(n):
            a = F / m
            if cap:
                a = min(a, cap)
            t += step / a
            m *= math.exp(-step / ve)
        rem -= use_dv
        if rem <= 1e-3:
            return t, 0.0
        if st.get("drop"):
            m -= st["drop"]
    return t, rem


def section_mass(top_name):
    """Масса детали top_name и всего, что под ней висит (дерево деталей идёт от CM вниз)."""
    ps = parts_named(top_name)
    if not ps:
        return 0.0
    try:
        return sum(p.mass for p in subtree(ps[0]))
    except Exception:
        return 0.0


def booster_stages():
    """Ступени-ускорители, ещё оставшиеся на корабле: S-IC, S-II, S-IVB (в порядке работы)."""
    st = []
    s1, s2, s4 = s1_engines(), s2_engines(), s4_engines()
    m_s1 = section_mass(S1_TANKS[0]) if s1 else 0.0
    if s1:
        prop = tanks_prop(S1_TANKS)
        st.append(dict(name="S-IC", engines=s1, prop=prop, drop=max(m_s1 - prop, 0.0), sep=jettison_s1))
    if s2:
        prop = tanks_prop(S2_TANKS)
        m_s2 = section_mass(INTERSTAGE) - m_s1
        st.append(dict(name="S-II", engines=s2, prop=prop, drop=max(m_s2 - prop, 0.0), sep=jettison_s2))
    if s4:
        st.append(dict(name="S-IVB", engines=s4, prop=tanks_prop(S4_TANKS), drop=None, sep=None))
    return st


def jettison_s1():
    separate_stage("S-IC", S1_SEP, s1_engines(), lambda: bool(s1_engines()), S1_TANKS[0],
                   next_engines=s2_engines())


def jettison_s2():
    separate_stage("S-II", S2_SEP, s2_engines(), lambda: bool(s2_engines()), S2_TANKS[0],
                   fairing=INTERSTAGE, next_engines=s4_engines())


def lm_on_sps():
    """True, пока верхний узел LM ещё прикреплён к соплу SPS (до перестроения)."""
    port = port_on(V, LM_CAB)
    if port is None:
        return False
    try:
        return SPS_ENGINE in {q.name for q in neighbors(port.part)}
    except Exception:
        return True


def sps_blocked():
    """SPS нельзя включать, пока к его соплу прикреплён LM (до перестроения)."""
    return has_part(SPS_ENGINE) and lm_on_sps()


def execute_node(node, engines=None, stages=None, ullage=False, max_accel=None, control_part=None):
    """Исполняет узел манёвра; stages — ступени, сменяющие друг друга по выработке топлива."""
    ensure_active()
    ctrl = V.control
    if control_part is not None:
        control_from(control_part)
    if stages is None:
        stages = [dict(name="двигатель", engines=engines, prop=None, drop=None, sep=None)]
    eng = stages[0]["engines"]
    if any(e.part.name == SPS_ENGINE for e in eng) and sps_blocked():
        node.remove()
        raise RuntimeError("К соплу SPS прикреплён LM. Сначала перестроение (--phase transposition).")
    only_engines(eng)
    cap = max_accel
    pc = port_accel_cap(eng)
    if pc is not None:                          # связка держится на узле Clamp-O-Tron Jr
        cap = pc if cap is None else min(cap, pc)
    dv = node.delta_v
    if stages[0]["prop"] is not None:
        t_half, _ = staged_burn_time(dv / 2, stages, cap)
        bt, short = staged_burn_time(dv, stages, cap)
    else:
        bt = burn_time(dv, cap)
        t_half, short = bt / 2, 0.0
    log(f"Манёвр: Δv = {dv:.1f} м/с, работа двигателя ≈ {bt:.0f} с"
        + (f" (ступеням не хватит ≈ {short:.0f} м/с)" if short > 1 else ""))
    f = inertial()
    ctrl.rcs = True
    aim(node.remaining_burn_vector(f), f)
    wait_aim(5, 240)
    start = node.ut - t_half
    warp_to(start - 45)
    f = inertial()
    aim(node.remaining_burn_vector(f), f)
    wait_aim(2, 180)
    err = ap_error()
    if err > 10:
        node.remove()
        ctrl.throttle = 0.0
        raise RuntimeError(f"Не удалось сориентироваться для манёвра (ошибка {err:.0f}°). Манёвр отменён.")
    log(f"Ориентация для манёвра: ошибка {err:.1f}°")
    ullage = ullage and RCS_ULLAGE
    while sc.ut < start - (3 if ullage else 0):
        status("ожидание манёвра")
        sleep(0.05)
    if ullage:                                   # осаждение топлива РСУ (как на Аполлоне)
        ctrl.forward = 1.0
        while sc.ut < start:
            sleep(0.05)

    def accel():
        return max(V.available_thrust / max(V.mass, 1.0), 0.01)

    def thr_cap(a):
        return min(1.0, cap / a) if cap else 1.0

    cur = 0
    ctrl.throttle = thr_cap(accel())
    sleep(0.3)
    ctrl.forward = 0.0
    last = node.remaining_delta_v
    weak_since = None
    while True:
        rem = node.remaining_delta_v
        if rem < 0.3 or (rem > last + 0.5 and rem < 10):
            break
        if rem > max(10.0, 0.05 * dv):
            aim(node.remaining_burn_vector(f), f)
        weak = V.thrust < 0.02 * max(V.available_thrust, 1.0) or V.available_thrust < 1.0
        if weak and ctrl.throttle > 0.05:
            weak_since = weak_since or time.time()
        else:
            weak_since = None
        out = not has_fuel(eng) or (weak_since is not None and time.time() - weak_since > 1.5)
        if out:
            ctrl.throttle = 0.0
            if cur + 1 < len(stages) and stages[cur]["sep"] is not None:
                log(f"{stages[cur]['name']}: топливо кончилось — разделение, "
                    f"зажигание {stages[cur + 1]['name']} (остаток Δv {rem:.0f} м/с)")
                stages[cur]["sep"]()                 # сама гасит, отделяет, проверяет, ждёт и зажигает
                cur += 1
                eng = stages[cur]["engines"]
                only_engines(eng)
                ctrl = V.control
                ctrl.throttle = thr_cap(accel())
                f = inertial()
                weak_since = None
                last = node.remaining_delta_v
                continue
            log("Топливо кончилось во время манёвра!")
            break
        a = accel()
        ctrl.throttle = clamp(rem / a * 1.5 + 0.02, 0.02, thr_cap(a))
        last = rem
        sleep(0.02)
    ctrl.throttle = 0.0
    ctrl.forward = 0.0
    rem = node.remaining_delta_v
    log(f"Манёвр завершён, остаток Δv {rem:.1f} м/с")
    node.remove()
    if control_part is not None and has_part(CM):
        control_from(parts_named(CM)[0])
    return rem


def burn_at(apsis, r_other, engines, **kw):
    """Импульс в апсиде apsis ('apo'/'peri'), после которого противоположная апсида = r_other (от центра)."""
    o = V.orbit
    mu = o.body.gravitational_parameter
    r = o.apoapsis if apsis == "apo" else o.periapsis
    t = sc.ut + (o.time_to_apoapsis if apsis == "apo" else o.time_to_periapsis)
    a_new = (r + r_other) / 2
    v_new = math.sqrt(mu * (2 / r - 1 / a_new))
    v_old = math.sqrt(mu * (2 / r - 1 / o.semi_major_axis))
    return execute_node(make_node(t, prograde=v_new - v_old), engines, **kw)


def circularize_at(apsis, engines, **kw):
    o = V.orbit
    r = o.apoapsis if apsis == "apo" else o.periapsis
    return burn_at(apsis, r, engines, **kw)


def descend(node, score, steps=None, iters=60):
    """Покоординатный спуск по параметрам узла."""
    steps = dict(steps or {"ut": 30.0, "prograde": 5.0, "normal": 5.0, "radial": 5.0})
    best = score(node)
    for _ in range(iters):
        improved = False
        for attr, st in steps.items():
            for sgn in (1, -1):
                old = getattr(node, attr)
                setattr(node, attr, old + sgn * st)
                s = score(node)
                if s < best - 1e-6:
                    best, improved = s, True
                    break
                setattr(node, attr, old)
        if not improved:
            for k in steps:
                steps[k] *= 0.5
            if max(steps.values()) < 0.02:
                break
    return best


def signed_phase(o_chaser, o_target, ut, frame):
    """Угол, на который цель впереди преследователя (0..2π)."""
    rc = o_chaser.position_at(ut, frame)
    rt = o_target.position_at(ut, frame)
    h = cross(rc, sub(o_chaser.position_at(ut + 1.0, frame), rc))
    ang = math.atan2(dot(cross(rc, rt), unit(h)), dot(rc, rt))
    return ang % (2 * math.pi)


def hohmann_wait(o_chaser, o_target, r1, r2, frame, min_lead=900):
    """(время манёвра, Δv1) перехода Хомана с учётом фазы."""
    mu = o_chaser.body.gravitational_parameter
    a_t = (r1 + r2) / 2
    dv1 = math.sqrt(mu * (2 / r1 - 1 / a_t)) - math.sqrt(mu / r1)
    t_tr = math.pi * math.sqrt(a_t ** 3 / mu)
    n_c = 2 * math.pi / o_chaser.period
    n_t = 2 * math.pi / o_target.period
    goal = (math.pi - n_t * t_tr) % (2 * math.pi)
    now = sc.ut
    phi0 = signed_phase(o_chaser, o_target, now, frame)
    rate = n_t - n_c
    if rate > 0:
        tau = ((goal - phi0) % (2 * math.pi)) / rate
    else:
        tau = ((phi0 - goal) % (2 * math.pi)) / (-rate)
    syn = 2 * math.pi / abs(rate)
    while tau < min_lead:
        tau += syn
    return now + tau, dv1


# Наведение
class AscentState:
    def __init__(self):
        self.phase = "vertical"
        self.ceco = False


def aoa_limit(q):
    """Допустимый угол атаки в зависимости от скоростного напора (с запасом для стека в 330 т)."""
    if q > 20_000:
        return 2.0 * AOA_SCALE
    if q > 8_000:
        return 4.0 * AOA_SCALE
    if q > 2_000:
        return 7.0 * AOA_SCALE
    return 15.0


def ascent_command(gs, s, target_alt):
    """Наведение на выведении: возвращает (тангаж°, дроссель, режим)."""
    h, v, gam, q = s["h"], s["v_surf"], s["gamma_surf"], s["q"]
    a_full = s["a_max"]
    thr = min(1.0, MAX_G_ASCENT * G0 / a_full) if a_full > 0 else 1.0
    if s.get("stage") == 1 and not gs.ceco and (a_full >= CECO_G * G0 or s.get("t", 0.0) >= CECO_TIME):
        gs.ceco = True
    apo = s["apo"]
    if gs.phase == "coast":
        if h > 70_000:
            return s["gamma_orb"], 0.0, "done"
        if h < 45_000:
            pitch = gam
        elif s["q"] > 100:
            pitch = s["gamma_orb"]
        else:
            pitch = 0.0                               # заранее кладём нос к горизонту для довыведения
        return pitch, clamp((target_alt - apo) / 3_000.0, 0.0, thr), "coast"
    t_apo = s.get("t_apo")
    near_apo = h > 60_000 and t_apo is not None and t_apo < 45 and apo > target_alt - 10_000
    if apo >= target_alt - 300 or near_apo:
        # near_apo: апоцентр почти набран, а ракета уже у него — дальше тянуть малым газом
        # бессмысленно (горизонтальная тяга в апоцентре поднимает перицентр, а не апоцентр)
        gs.phase = "coast"
        return gam, 0.0, "coast"
    # плавно убираем тягу у цели, чтобы не перелететь апоцентр
    thr = min(thr, max(0.05, (target_alt - apo) / 8_000.0))
    if gs.phase == "vertical":
        if h > TOWER_CLEAR and v > TURN_START_SPEED:
            gs.phase = "gturn"
        else:
            return 90.0, thr, "vertical"
    # программа тангажа по высоте с ограничением угла атаки
    lim = aoa_limit(q)
    ref = gam if h < 45_000 else s["gamma_orb"]
    prog = 90.0 - (90.0 - TURN_END_PITCH) * clamp(h / TURN_END_ALT, 0.0, 1.0) ** TURN_EXP
    pitch = clamp(prog, ref - lim, ref + lim)
    t_min = 0.0 if h < 1_500 else min(MIN_TIME_TO_APO, 10.0 + (MIN_TIME_TO_APO - 10.0) * (h - 1_500) / 28_500)
    if t_apo is not None and h < 50_000 and t_apo < t_min:
        pitch = max(pitch, min(ref + lim, 90.0))    # траектория слишком пологая — поднимаем нос
    return pitch, thr, "gturn"


class LandState:
    def __init__(self):
        self.mode = "wait"


def landing_step(ls, s):
    """Один шаг наведения при посадке."""
    vel, vs, h = s["vel"], s["vs"], s["h"]
    a, g = max(s["a_max"], 0.1), s["g"]
    vh = math.hypot(vel[1], vel[2])
    tgt, h_tgt = s.get("tgt"), s.get("h_tgt")
    h_eff = h if h_tgt is None else min(h, h_tgt)
    retro = unit(mul(vel, -1)) if norm(vel) > 0.5 else (1.0, 0.0, 0.0)
    if ls.mode == "wait":
        if s["start_ok"]:
            ls.mode = "brake"
        else:
            return retro, 0.0
    if ls.mode == "brake":
        if vh < 3.0 or h_eff < 0.55 * H_APPROACH:
            ls.mode = "approach"
        else:
            g_eff = max(g - vh * vh / (s.get("R", 200_000.0) + h), 0.05)
            h_rel = max(h_eff - H_APPROACH, 0.0)
            t_fall = (vs + math.sqrt(vs * vs + 2 * g_eff * h_rel)) / g_eff
            a_h = min(a, s.get("k", 1.0) * vh / max(t_fall, 1.0))
            vt_safe = -math.sqrt(2 * 0.45 * max(a - g, 0.3) * h_rel)
            a_v = min(max(0.0, g + 1.5 * (vt_safe - vs)), a) if vs < vt_safe + 5 else 0.0
            a_h = min(a_h, math.sqrt(max(a * a - a_v * a_v, 0.0)))
            d = (a_v, -a_h * vel[1] / vh, -a_h * vel[2] / vh)
            return unit(d), clamp(norm(d) / a, 0.0, 1.0)
    en, ee = tgt if tgt is not None else (0.0, 0.0)
    dist = math.hypot(en, ee)
    if ls.mode == "approach":
        if dist < 8.0 and vh < 1.0 and h_eff < H_FINAL + 25.0 and s.get("final_ok", True):
            ls.mode = "final"
        else:
            v_des = min(V_APPROACH, math.sqrt(2 * 0.8 * dist), 0.4 + 0.22 * dist) if dist > 1.0 else 0.0
            vn, ve_ = (en / dist * v_des, ee / dist * v_des) if dist > 1.0 else (0.0, 0.0)
            an, ae = 0.6 * (vn - vel[1]), 0.6 * (ve_ - vel[2])
            h_des = clamp(H_FINAL + 0.35 * dist, H_FINAL, H_APPROACH)
            if h_eff > h_des:                       # снижение по профилю торможения, а не «ползком»
                vs_cmd = -min(math.sqrt(2 * 0.35 * max(a - g, 0.3) * (h_eff - h_des)), 2.0 + 0.2 * (h_eff - h_des))
            else:
                vs_cmd = min(0.25 * (h_des - h_eff), 8.0)
            a_v = clamp(g + 1.0 * (vs_cmd - vs), 0.3 * g, a)
            fast = vh > 15.0 and h_eff > 80.0          # остаток большой скорости гасим энергичнее
            cap = min(min(0.9 * a, 8.0) if fast else 2.0, (4.0 if fast else 0.7) * a_v,
                      math.sqrt(max(a * a - a_v * a_v, 0.0)))
            ah = math.hypot(an, ae)
            if ah > cap:
                an, ae = an * cap / ah, ae * cap / ah
            d = (a_v, an, ae)
            return unit(d), clamp(norm(d) / a, 0.0, 1.0)
    # final: вертикальное снижение, удержание над площадкой, у самого грунта — только гашение сноса
    if tgt is not None and dist > 30.0 and h > 25.0:
        ls.mode = "approach"                        # снесло в сторону — вернуться к перелёту
    hold = clamp(0.12 * dist, 0.0, 1.0) if (h > 15.0 and dist > 0.5) else 0.0
    vn, ve_ = (en / dist * hold, ee / dist * hold) if hold > 0 else (0.0, 0.0)
    an, ae = 1.0 * (vn - vel[1]), 1.0 * (ve_ - vel[2])
    a_des = 0.5 * max(a - g, 0.3)
    vt = -min(math.sqrt(2 * a_des * max(h, 0.0)), 1.0 + 0.2 * max(h, 0.0))
    vt = min(vt, -0.8)
    a_v = clamp(g + 1.5 * (vt - vs), 0.1 * g, a)
    cap = (0.12 if h < 3 else 0.25 if h < 30 else 0.35) * a_v
    ah = math.hypot(an, ae)
    if ah > cap:
        an, ae = an * cap / ah, ae * cap / ah
    d = (a_v, an, ae)
    return unit(d), clamp(norm(d) / a, 0.0, 1.0)


def sim_brake(r, vr, vf, m, x_go, c, k=1.0, dt=0.25, t_max=900.0):
    """Модель участка торможения по закону landing_step (плоская задача)."""
    ls = LandState()
    ls.mode = "brake"
    mu, R, F, ve, terr = c["mu"], c["R"], c["F"], c["ve"], c["terr"]
    wr = c["sigma"] * c["w"]
    Rs = R + c["h_site"]
    t, h, v_rel = 0.0, 0.0, 0.0
    while t < t_max:
        alt = r - R
        h = alt - terr(x_go) - c["clr"]
        v_rel = vf - wr * r
        st = dict(h=h, vs=vr, vel=(vr, 0.0, v_rel), a_max=F / m, g=mu / (r * r), R=R, start_ok=True, k=k,
                  h_tgt=alt - c["h_site"] - c["clr"])
        d, thr = landing_step(ls, st)
        if ls.mode != "brake" or h <= 0.0:
            break
        acc = F * thr / m
        ar = acc * d[0] - mu / (r * r) + vf * vf / r
        af = acc * d[2] - vr * vf / r
        vr += ar * dt
        vf += af * dt
        r += vr * dt
        x_go -= v_rel * Rs / r * dt
        m -= F * thr / ve * dt
        t += dt
    return dict(x_go=x_go, t=t, h=h, vs=vr, vh=v_rel, m=m, done=ls.mode != "brake")


def coast_states(r, vr, vf, x_go, c, t_end, dt=0.5):
    """Пассивный полёт (только притяжение): список (t, r, vr, vf, x_go) с шагом dt."""
    mu, wr, Rs = c["mu"], c["sigma"] * c["w"], c["R"] + c["h_site"]
    out, t = [(0.0, r, vr, vf, x_go)], 0.0
    while t < t_end:
        for _ in range(5):                          # мелкий шаг внутри — точнее
            h = dt / 5
            ar = -mu / (r * r) + vf * vf / r
            af = -vr * vf / r
            vr += ar * h
            vf += af * h
            r += vr * h
            x_go -= (vf - wr * r) * Rs / r * h
        t += dt
        out.append((t, r, vr, vf, x_go))
    return out


def solve_ignition(states, m, c, k=1.0):
    """Момент включения двигателя, при котором торможение заканчивается над площадкой."""
    def miss(i):
        t, r, vr, vf, x = states[i]
        return sim_brake(r, vr, vf, m, x, c, k)["x_go"]

    lo, hi = 0, len(states) - 1
    m_lo, m_hi = miss(lo), miss(hi)
    if m_lo <= 0:                                   # даже немедленное включение даёт перелёт
        return states[lo][0], m_lo
    if m_hi > 0:                                    # площадка дальше, чем просчитанный участок
        return states[hi][0], m_hi
    while hi - lo > 1:
        mid = (lo + hi) // 2
        mm = miss(mid)
        if mm > 0:
            lo, m_lo = mid, mm
        else:
            hi, m_hi = mid, mm
    f = m_lo / (m_lo - m_hi) if m_lo != m_hi else 0.0
    return states[lo][0] + f * (states[hi][0] - states[lo][0]), m_lo + f * (m_hi - m_lo)


def trim_k(k, r, vr, vf, m, x_go, c):
    """Поправка темпа торможения по прогнозу: если модель обещает недолёт — тормозить мягче, перелёт — резче."""
    e1 = sim_brake(r, vr, vf, m, x_go, c, k, dt=0.5)["x_go"]
    e2 = sim_brake(r, vr, vf, m, x_go, c, k + 0.05, dt=0.5)["x_go"]
    slope = (e2 - e1) / 0.05
    if slope < 200.0:                               # нет управляемости (тяга на упоре) — не трогаем
        return k, e1
    return clamp(k + clamp(-e1 / slope, -0.08, 0.08), 0.6, 1.7), e1


# Фаза 1: старт и выведение
def preflight():
    need = {S1_ENGINE: 5, SKIFF: 6, SPS_ENGINE: 1, DESC_ENGINE: 1, ASC_ENGINE: 1, CM: 1, LM_CAB: 1,
            LES: 1, BPC: 1, INTERSTAGE: 1, SLA_FAIRING: 1, S1_SEP: 1, S2_SEP: 1, LM_SEP: 1, ASC_SEP: 1,
            SM_SEP: 1, PORT: 2, HEATSHIELD: 1, CLAMP: 4, MAIN_CHUTE: 3}
    ok = True
    for name, cnt in need.items():
        have = len(parts_named(name))
        if have != cnt:
            ok = False
            print(f"ВНИМАНИЕ: ожидалось {cnt} × {name}, найдено {have}")
    if not ok:
        print("Похоже, ракета отличается от Saturn-V.craft — имена деталей в скрипте могут не подойти.")
    if len(s2_engines()) != 5 or len(s4_engines()) != 1:
        print(f"ВНИМАНИЕ: двигатели S-II/S-IVB определены как {len(s2_engines())}/{len(s4_engines())} (ожидалось 5/1)")
    try:
        crew = [c.name for c in V.crew]
    except Exception:
        crew = None                                 # старый kRPC без Vessel.crew
    if crew is not None:
        log(f"Экипаж ({len(crew)}): {', '.join(crew) or '—'}")
        if not crew:
            raise RuntimeError("На борту нет экипажа — капсулы без экипажа не управляются.")
    log("Перед расстыковкой у Муны скрипт попросит перевести двоих в LM (как Армстронга и Олдрина).")


def jettison_les():
    """Сброс САС: створки кожуха, расцепление носового узла, двигатель САС."""
    nose = port_on(V, NOSE)
    ctrl = V.control
    thr = ctrl.throttle
    jettison_fairing(BPC, "Защитный кожух CM")
    ctrl.throttle = 0.0                        # без тяги отцепленная башня не «наедет» на ракету
    t0 = time.time()
    while V.thrust > 1_000 and time.time() - t0 < 2:
        sleep(0.05)
    released = False
    if nose is not None:
        for attempt in range(2):
            if attempt == 0:
                decouple_port(nose)
            else:
                try:
                    nose.undock()
                except Exception as ex:
                    print(f"  ({ex})")
            sleep(0.3)
            if not has_part(LES):
                released = True
                break
    if released:
        tower, _ = nearest_with(LES, max_dist=100)
        if tower is not None:
            for p in parts_named(LES, tower):
                if p.engine is not None:
                    try:
                        p.engine.active = True
                    except Exception as ex:
                        print(f"  (двигатель САС: {ex})")
            t0 = time.time()                      # тягу возвращаем, только когда башня ушла вперёд
            while time.time() - t0 < 6:
                sleep(0.2)
                try:
                    if norm(sub(tower.position(inertial()), V.position(inertial()))) > 40:
                        break
                except Exception:
                    break
            else:
                log("ВНИМАНИЕ: башня САС не уходит — продолжаю выведение")
        log("САС сброшена", "les")
    ctrl.throttle = thr
    if has_part(LES):
        log("ВНИМАНИЕ: САС не отделилась (узел не расцепился) — двигатель САС НЕ включён. "
            "Носовой узел занят: перед стыковкой сбросьте САС вручную (ПКМ по узлу → Decouple Node).")


def morning_wait():
    """Сколько секунд ждать до утра на космодроме (Солнце на LAUNCH_SUN_ELEV над восточным горизонтом)."""
    f = KERBIN.non_rotating_reference_frame
    up, east = unit(V.position(f)), unit(V.velocity(f))     # на столе скорость в невращающейся СК — на восток
    sun = unit(sc.bodies["Sun"].position(f))
    hour = math.atan2(dot(sun, east), dot(sun, up))          # часовой угол: +90° — восход, 0 — полдень
    elev = 90.0 - abs(math.degrees(hour))
    if hour > 0 and 8.0 <= elev <= 60.0:
        return 0.0, elev
    w_sol = KERBIN.rotational_speed - 2 * math.pi / KERBIN.orbit.period
    goal = math.radians(90.0 - LAUNCH_SUN_ELEV)
    return ((hour - goal) % (2 * math.pi)) / w_sol, elev


def wait_for_window():
    """Ожидание окна пуска на площадке."""
    if MORNING_LAUNCH:
        try:
            tau, elev = morning_wait()
        except Exception as ex:
            print(f"  (не удалось определить местное время: {ex}) — старт без ожидания")
            return
        if tau < 30:
            log(f"На космодроме утро (Солнце {elev:.0f}° над восточным горизонтом) — старт без ожидания")
            return
        log(f"Сейчас Солнце {elev:.0f}° над горизонтом. Старт утром — через {tau / 3600:.2f} ч "
            f"(Солнце будет {LAUNCH_SUN_ELEV:.0f}° над восточным горизонтом)")
        target = sc.ut + tau - 15
        try:
            sc.warp_to(target)
        except Exception as ex:
            print(f"  (не удалось ускорить время: {ex}). Ждём в реальном времени.")
            while sc.ut < target:
                sleep(1.0)
        sleep(2)
        return
    f = KERBIN.non_rotating_reference_frame
    r = V.position(f)
    w = V.velocity(f)
    h = unit(cross(r, w))
    rm = MUN.position(f)
    phi_m0 = math.atan2(dot(cross(r, rm), h), dot(r, rm)) % (2 * math.pi)
    omega = KERBIN.rotational_speed
    mu = KERBIN.gravitational_parameter
    n_m = 2 * math.pi / MUN.orbit.period
    a = KERBIN.equatorial_radius + PARKING_ALT
    n_s = math.sqrt(mu / a ** 3)
    tau_c = COAST_ORBITS * 2 * math.pi / n_s
    r2 = MUN.orbit.semi_major_axis
    t_tr = math.pi * math.sqrt(((a + r2) / 2) ** 3 / mu)
    goal = math.pi - n_m * t_tr
    d = math.radians(DOWNRANGE_DEG)
    rhs = goal - phi_m0 - n_m * (LAUNCH_DURATION + tau_c) + d + n_s * tau_c
    period = 2 * math.pi / (omega - n_m)
    tau_l = ((-rhs) % (2 * math.pi)) / (omega - n_m)
    if tau_l < 300:
        tau_l += period
    log(f"Окно пуска через {tau_l / 3600:.2f} ч (окна каждые {period / 3600:.2f} ч), "
        f"парковочная орбита перед TLI ≈ {tau_c / 60:.0f} мин")
    target = sc.ut + tau_l - 40
    try:
        sc.warp_to(target)
    except Exception as ex:
        print(f"  (не удалось ускорить время: {ex}). Ждём в реальном времени.")
        while sc.ut < target:
            sleep(1.0)
    sleep(2)


def phase_launch():
    global T0
    use(sc.active_vessel)
    preflight()
    if V.situation not in (sc.VesselSituation.pre_launch, sc.VesselSituation.landed):
        raise RuntimeError("Ракета не на стартовом столе")
    if WAIT_FOR_WINDOW:
        wait_for_window()
    ctrl = V.control
    ctrl.sas = False
    ctrl.rcs = False
    ctrl.throttle = 0.0
    aim_pitch_heading(90, LAUNCH_AZ)
    s1 = s1_engines()
    centre1 = centre_engine(s1)

    for t in (10, 9):
        print(f"T-{t}", flush=True)
        sleep(1)
    ctrl.throttle = 1.0
    for e in s1:                                  # зажигание на удержании, как у «Сатурна»
        e.active = True
    print("T-8.9: зажигание S-IC", flush=True)
    for t in (8, 7, 6, 5, 4, 3, 2, 1):
        sleep(1)
        print(f"T-{t}  (тяга {V.thrust / 1000:.0f} кН)", flush=True)
    sleep(1)
    released = False
    for p in parts_named(CLAMP):
        try:
            p.launch_clamp.release()
            released = True
        except Exception as ex:
            print(f"  (фиксатор: {ex})")
    sleep(0.3)
    if not released or has_part(CLAMP):
        # запасной путь — штатная ступень, но только до ступени фиксаторов (дальше — разделения!)
        try:
            clamp_stage = max(p.stage for p in parts_named(CLAMP))
        except Exception:
            clamp_stage = None
        for _ in range(3):
            if not has_part(CLAMP) or clamp_stage is None or V.control.current_stage - 1 < clamp_stage:
                break
            V.control.activate_next_stage()
            sleep(0.5)
        if has_part(CLAMP):
            ctrl.throttle = 0.0
            cutoff(s1)
            raise RuntimeError("Фиксаторы не отпустились — двигатели выключены, ракета на столе. "
                               "Проверьте фиксаторы и запустите --phase launch ещё раз.")
    T0 = sc.ut
    save_state(T0=T0)
    log("Старт! Фиксаторы отпущены", "liftoff")

    gs = AscentState()
    stage = 1
    les_done = inter_done = ceco2 = coast_logged = maxq_done = False
    inter_warned = 0.0
    q_prev = 0.0
    weak_since = None
    t_s2 = None
    s2_0 = 1.0
    centre2 = None
    t_start = sc.ut
    mu, R = KERBIN.gravitational_parameter, KERBIN.equatorial_radius
    while True:
        fl = flight()
        rm, vr, vh = orbit_state()
        o = V.orbit
        hs = fl.horizontal_speed
        vsurf = fl.vertical_speed
        st = dict(h=fl.mean_altitude, v_surf=fl.speed, gamma_surf=math.degrees(math.atan2(vsurf, max(hs, 0.1))),
                  vr=vr, vh=vh, r=rm, mu=mu, R=R, a_max=V.available_thrust / V.mass,
                  q=fl.dynamic_pressure, stage=stage, apo=o.apoapsis_altitude, t=sc.ut - T0,
                  t_apo=o.time_to_apoapsis if vr > 0 else 0.0,
                  gamma_orb=math.degrees(math.atan2(vr, max(vh, 0.1))))
        prev_phase = gs.phase
        pitch, thr, mode = ascent_command(gs, st, PARKING_ALT)
        if mode == "done":
            break
        if prev_phase == "vertical" and gs.phase != "vertical":
            log("Башня пройдена — программа тангажа")
        if mode == "coast" and not coast_logged:
            coast_logged = True
            log(f"Апоцентр {PARKING_ALT / 1000:.0f} км: двигатели на малый газ, пассивный участок до апоцентра")
        if gs.ceco and stage == 1 and centre1.active:
            centre1.active = False
            log(f"S-IC: отсечка центрального двигателя (перегрузка {st['a_max'] / G0:.1f} g)", "ceco1")
        aim_pitch_heading(pitch, LAUNCH_AZ)
        ctrl = V.control
        ctrl.throttle = thr
        if mode == "coast" and st["h"] > 45_000 and not ctrl.rcs:
            ctrl.rcs = True
        q = st["q"]
        if not maxq_done and st["h"] > 3_000 and q < 0.97 * q_prev:
            maxq_done = True
            log(f"Максимальный скоростной напор: {q_prev / 1000:.1f} кПа", "maxq")
        q_prev = max(q_prev, q)
        # межступенчатый обтекатель S-II — заранее и с проверкой (иначе S-IVB сожжёт S-II)
        if stage == 2 and not inter_done and sc.ut - t_s2 >= INTERSTAGE_DELAY:
            if time.time() - inter_warned > 5:
                inter_done = jettison_fairing(INTERSTAGE, "Межступенчатый обтекатель S-II")
                if inter_done:
                    log("Сброс межступенчатого отсека", "interstage")
                else:
                    inter_warned = time.time()
                    log("ВНИМАНИЕ: межступенчатый обтекатель не сбрасывается — повторю через 5 с. "
                        "Можно сбросить вручную: ПКМ по основанию обтекателя S-II → Deploy")
        if not les_done and q < LES_JETTISON_Q and (
                st["h"] > LES_JETTISON_ALT or (stage >= 2 and inter_done and sc.ut - t_s2 > INTERSTAGE_DELAY + 6)):
            jettison_les()
            les_done = True
        if stage == 2 and not ceco2 and tanks_prop(S2_TANKS) / s2_0 < S2_CECO_FRAC and centre2 is not None:
            centre2.active = False
            ceco2 = True
            log("S-II: отсечка центрального двигателя", "ceco2")
        eng = s1 if stage == 1 else (s2_engines() if stage == 2 else s4_engines())
        weak = thr > 0.1 and (V.thrust < 0.05 * max(V.available_thrust, 1.0) or V.available_thrust < 1.0)
        weak_since = (weak_since or time.time()) if weak else None
        empty = not has_fuel(eng) or (weak_since is not None and time.time() - weak_since > 1.0)
        if empty and stage == 1:
            log("S-IC: выключение двигателей, отделение", "oeco")
            jettison_s1()
            stage, t_s2, weak_since = 2, sc.ut, None
            s2_0 = max(tanks_prop(S2_TANKS), 1.0)
            centre2 = centre_engine(s2_engines())
            log("S-II: зажигание", "s2ign")
            continue
        if empty and stage == 2:
            log("S-II: выключение двигателей", "s2cut")
            jettison_s2()
            stage, weak_since = 3, None
            log("S-IVB: зажигание", "s4ign")
            continue
        if empty and stage == 3:
            log("S-IVB: топливо кончилось до выхода на орбиту!")
            break
        if sc.ut - t_start > 1500:
            log("Тайм-аут выведения (25 мин)")
            break
        status("выведение")
        sleep(0.05)
    ctrl = V.control
    ctrl.throttle = 0.0
    if not les_done:
        jettison_les()
    if s2_engines() and not inter_done:
        jettison_fairing(INTERSTAGE, "Межступенчатый обтекатель S-II")
    o = V.orbit
    log(f"Выключение двигателей: апоцентр {o.apoapsis_altitude / 1000:.0f} км, "
        f"перицентр {o.periapsis_altitude / 1000:.0f} км")
    log("Пассивный участок до апоцентра, затем довыведение на круговую орбиту")
    ctrl.rcs = True
    aim_pitch_heading(0.0, LAUNCH_AZ)
    if o.time_to_apoapsis > o.period / 2 and o.periapsis_altitude < 70_000:
        # апоцентр уже пройден (так бывает, если выведение затянулось) — довыводим сразу
        rm, vr, vh = orbit_state()
        log("Апоцентр уже пройден — довыведение немедленно")
        node = make_node(sc.ut + 20, prograde=max(math.sqrt(mu / rm) - vh, 0.0), radial=-vr)
    else:
        node = make_node(sc.ut + o.time_to_apoapsis, prograde=circ_dv_at_apo())
    rem = execute_node(node, stages=booster_stages(), max_accel=MAX_G_ASCENT * G0)
    o = V.orbit
    log(f"Выход на парковочную орбиту {o.periapsis_altitude / 1000:.0f} × {o.apoapsis_altitude / 1000:.0f} км", "orbit")
    if rem > 5 or o.periapsis_altitude < 70_000:
        raise RuntimeError("Довыведение не завершено — проверьте ракету (запас топлива ступеней)")
    ctrl.rcs = False
    aim((0, 1, 0), V.orbital_reference_frame)
    budget_report()


def orbit_state():
    f = inertial()
    r = V.position(f)
    w = V.velocity(f)
    rm = norm(r)
    vr = dot(r, w) / rm
    vh = math.sqrt(max(dot(w, w) - vr * vr, 0.0))
    return rm, vr, vh


def circ_dv_at_apo():
    o = V.orbit
    mu = o.body.gravitational_parameter
    r = o.apoapsis
    return math.sqrt(mu / r) - math.sqrt(mu * (2 / r - 1 / o.semi_major_axis))


def lm_parts(vessel=None):
    """Детали LM (обе ступени): обход дерева от M.E.M., не заходя в CSM и в S-IVB."""
    v = vessel or V
    cab = parts_named(LM_CAB, v)
    if not cab:
        return []
    stop = set()
    nose = port_on(v, NOSE)
    if nose is not None:
        stop.add(nose.part)
    for p in parts_named(LM_SEP, v) + parts_named(SPS_ENGINE, v):
        stop.add(p)
    seen, out, todo = set(), [], [cab[0]]
    while todo:
        p = todo.pop()
        if p in seen or p in stop:
            continue
        seen.add(p)
        out.append(p)
        todo.extend(neighbors(p))
    return out


def lm_dvs(vessel=None):
    """(Δv посадочной ступени со всем LM, Δv взлётной ступени) — оценка по массам и топливу."""
    v = vessel or V
    parts = lm_parts(v)
    if not parts:
        return 0.0, 0.0
    m_lm = sum(p.mass for p in parts)
    desc = engines_named(DESC_ENGINE, v)
    asc = engines_named(ASC_ENGINE, v)
    d_dv = a_dv = 0.0
    if desc:
        prop = tanks_prop(DESC_TANKS, v)
        d_dv = desc[0].vacuum_specific_impulse * G0 * math.log(m_lm / max(m_lm - prop, 1.0))
    if asc:
        names = {LM_CAB, ASC_ENGINE, PORT}
        m_asc = sum(p.mass for p in parts if p.name in names)
        prop = tanks_prop(ASC_TANKS, v)
        a_dv = asc[0].vacuum_specific_impulse * G0 * math.log(m_asc / max(m_asc - prop, 1.0))
    return d_dv, a_dv


def lm_mass(vessel=None):
    return sum(p.mass for p in lm_parts(vessel))


def s4_parts(vessel=None):
    """Детали S-IVB (бак, плита, двигатель, развязыватель LM, основание SLA) — обход от бака до LM."""
    v = vessel or V
    start = parts_named(S4_TANKS[0], v)
    if not start:
        return []
    stop = set(parts_named(DESC_ENGINE, v)) | set(parts_named(SPS_ENGINE, v))
    seen, out, todo = set(), [], [start[0]]
    while todo:
        p = todo.pop()
        if p in seen or p in stop:
            continue
        seen.add(p)
        out.append(p)
        todo.extend(neighbors(p))
    return out


def s4_mass(vessel=None):
    return sum(p.mass for p in s4_parts(vessel))


def s4_dv(vessel=None):
    """Δv S-IVB со всей связкой (Skiff, Isp 330)."""
    v = vessel or V
    eng = s4_engines() if v == V else engines_under(S2_SEP, v)
    if not eng:
        return 0.0
    prop = tanks_prop(S4_TANKS, v)
    return group_isp(eng) * G0 * math.log(v.mass / max(v.mass - prop, 1.0))


def s4_ready():
    """S-IVB в связке после перестроения (CSM носом к LM) и может работать."""
    return S4_LOI and bool(s4_engines()) and has_fuel(s4_engines()) and lm_attached() and not lm_on_sps()


def traj_engines():
    """Двигатели для коррекций и LOI: S-IVB, если она в связке, иначе SPS."""
    if s4_ready():
        return s4_engines(), parts_named(LM_CAB)[0], 0.3
    return engines_named(SPS_ENGINE), parts_named(CM)[0], 1.0


def port_accel_cap(engines):
    """Ограничение ускорения из-за стыковочного узла CSM↔LM (после перестроения)."""
    if not lm_attached() or lm_on_sps():
        return None                                 # до перестроения нагрузку несёт SLA
    m_lm, m_s4 = lm_mass(), s4_mass()
    m_csm = max(V.mass - m_lm - m_s4, 1.0)
    if any(e.part.name == SPS_ENGINE for e in engines):
        far = m_lm + m_s4                           # SPS толкает LM (и S-IVB) через узел
    else:
        far = m_csm                                 # S-IVB или посадочный двигатель LM толкают CSM
    return PORT_MAX_FORCE / max(far, 1.0)


def sps_dv(with_lm=True, vessel=None):
    """Δv SPS: с пристыкованным LM или без него (масса LM вычитается)."""
    v = vessel or V
    sps = engines_named(SPS_ENGINE, v)
    if not sps:
        return 0.0
    prop = tanks_prop(CSM_TANKS, v)
    m = v.mass if with_lm else v.mass - lm_mass(v)
    return group_isp(sps) * G0 * math.log(m / max(m - prop, 1.0))


def budget_report():
    """Запас Δv по ступеням (оценка по массе и топливу)."""
    try:
        lines = []
        stages = booster_stages() if lm_on_sps() or not lm_attached() else []
        if lm_attached() and not lm_on_sps() and s4_engines():
            lines.append(f"S-IVB в связке {s4_dv():.0f} м/с (на LOI нужно ≈ 300–350)")
        if stages:
            m = V.mass
            for st in stages:
                ve = group_isp(st["engines"]) * G0
                dv = ve * math.log(m / max(m - st["prop"], 1.0))
                lines.append(f"{st['name']} {dv:.0f} м/с")
                m -= st["prop"] + (st["drop"] or 0.0)
            lines.append("(для TLI нужно ≈ 860 м/с)")
        if has_part(SPS_ENGINE) and not lm_on_sps():
            if lm_attached():
                lines.append(f"SPS с LM {sps_dv(True):.0f} м/с, без LM {sps_dv(False):.0f} м/с")
            else:
                lines.append(f"SPS {sps_dv(False):.0f} м/с")
        if has_part(LM_CAB):
            d, a = lm_dvs()
            if d:
                lines.append(f"LM посадочная {d:.0f} м/с")
            lines.append(f"LM взлётная {a:.0f} м/с")
        mono = mono_left()
        if mono >= 0:
            lines.append(f"монотопливо {mono:.0f} ед.")
        log("Запас Δv: " + ", ".join(lines))
    except Exception as ex:
        print(f"  (оценка Δv не удалась: {ex})")


# Фаза 2: TLI
def mun_flyby(orbit):
    o = orbit
    for _ in range(3):
        if o is None:
            return None
        if o.body.name == "Mun":
            return o
        o = o.next_orbit
    return None


def loi_cost(o, r_t=None):
    """Δv выхода на круговую орбиту радиуса r_t с пролётной гиперболы o."""
    mu = MUN.gravitational_parameter
    r_p = o.periapsis
    if r_p <= MUN.equatorial_radius:
        return 1e4
    r_t = r_t or MUN.equatorial_radius + LUNAR_ALT
    v_p = math.sqrt(mu * (2 / r_p - 1 / o.semi_major_axis))
    a2 = (r_p + r_t) / 2
    v1 = math.sqrt(mu * (2 / r_p - 1 / a2))
    v2 = math.sqrt(mu * (2 / r_t - 1 / a2))
    return abs(v_p - v1) + abs(v2 - math.sqrt(mu / r_t))


def returns_home(o):
    """Вернётся ли корабль к Kerbin в атмосферу после пролёта Муны (свободный возврат)."""
    back = o.next_orbit if o is not None else None
    return back is not None and back.body.name == "Kerbin" and back.periapsis_altitude < 70_000


def arrival_cost(o, fr_weight=FREE_RETURN_PENALTY):
    """«Цена» прибытия к Муне в м/с: Δv на LOI + штрафы за перицентр, наклон и отсутствие возврата."""
    pe = o.periapsis_altitude
    c = loi_cost(o) + PE_WEIGHT * abs(pe - LUNAR_ALT) / 1000.0
    if pe < 8_000:
        c += 300.0 + (8_000 - pe) / 20.0
    inc = math.degrees(o.inclination)
    c += INC_WEIGHT * min(inc, 180.0 - inc)
    if FREE_RETURN and fr_weight:
        if returns_home(o):
            c += min(0.0002 * abs(o.next_orbit.periapsis_altitude - 40_000), fr_weight)
        else:
            c += fr_weight
    return c


def fragile_penalty(korbit):
    """Штраф за «касательную» встречу: апоцентр перелёта едва достаёт до орбиты Муны."""
    try:
        if korbit.body.name != "Kerbin" or korbit.eccentricity >= 1:
            return 0.0
        deficit = MUN.orbit.semi_major_axis + ENC_APO_MARGIN - korbit.apoapsis
    except Exception:
        return 0.0
    return 0.0 if deficit <= 0 else 30.0 + 0.1 * deficit / 1000.0


def tli_score(node):
    o = mun_flyby(node.orbit)
    if o is None:
        return 1e9
    return arrival_cost(o) + 0.1 * node.delta_v + fragile_penalty(node.orbit)


def mun_miss(orbit, t0, t1, n=36):
    """Минимальное расстояние от траектории до Муны на интервале [t0, t1]."""
    f = KERBIN.non_rotating_reference_frame
    best = 1e13
    for i in range(n + 1):
        t = t0 + (t1 - t0) * i / n
        best = min(best, norm(sub(orbit.position_at(t, f), MUN.orbit.position_at(t, f))))
    return best


# Собственный расчёт встречи с Муной: прогноз KSP на вытянутых траекториях «мигает» (встреча то есть,
# то нет), поэтому промах мимо Муны считается здесь по двум коническим сечениям — траектории корабля
# вокруг Kerbin и круговой орбите Муны. Притяжение Муны не учитывается: оно только загибает траекторию
# внутрь, поэтому реальный перицентр ниже промаха.
ENC_OK = 0.6          # встреча надёжна, если промах мимо центра Муны меньше этой доли её сферы влияния
ENC_REVS = 2          # сколько витков вокруг Kerbin проверять (в первом полёте Муна поймана на втором)


def kepler_state(mu, r0, v0):
    """Элементы эллиптической орбиты по вектору состояния; None для параболы и гиперболы."""
    rn = norm(r0)
    inv_a = 2.0 / rn - dot(v0, v0) / mu
    if inv_a <= 0:
        return None
    a = 1.0 / inv_a
    h = cross(r0, v0)
    ev = sub(mul(cross(v0, h), 1.0 / mu), mul(r0, 1.0 / rn))
    e = norm(ev)
    if e < 1e-6 or e >= 1.0:
        return None
    p_dir = unit(ev)
    q_dir = unit(cross(h, p_dir))
    nu0 = math.atan2(dot(r0, q_dir), dot(r0, p_dir))
    e0 = 2 * math.atan2(math.sqrt(1 - e) * math.sin(nu0 / 2), math.sqrt(1 + e) * math.cos(nu0 / 2))
    return dict(a=a, e=e, P=p_dir, Q=q_dir, M0=e0 - e * math.sin(e0), n=math.sqrt(mu / a ** 3))


def kepler_pos(k, t0, t):
    """Положение на орбите k (элементы на момент t0) в момент t."""
    e = k["e"]
    m = (k["M0"] + k["n"] * (t - t0)) % (2 * math.pi)
    ea = m if e < 0.8 else math.pi
    for _ in range(50):
        d = (ea - e * math.sin(ea) - m) / (1 - e * math.cos(ea))
        ea -= d
        if abs(d) < 1e-12:
            break
    a = k["a"]
    return add(mul(k["P"], a * (math.cos(ea) - e)), mul(k["Q"], a * math.sqrt(1 - e * e) * math.sin(ea)))


def kepler_crossings(k, t0, r, t_from, revs=ENC_REVS):
    """Моменты, когда расстояние от центра Kerbin равно r (пересечения орбиты Муны), на revs витков вперёд."""
    a, e, n = k["a"], k["e"], k["n"]
    x = (a * (1 - e * e) / r - 1) / e
    if abs(x) > 1:
        return []
    nu = math.acos(x)
    period = 2 * math.pi / n
    out = []
    for sgn in (1, -1):
        ea = 2 * math.atan2(math.sqrt(1 - e) * math.sin(sgn * nu / 2), math.sqrt(1 + e) * math.cos(sgn * nu / 2))
        t = t0 + ((ea - e * math.sin(ea) - k["M0"]) / n) % period
        while t < t_from:
            t += period
        out += [(t + j * period, j) for j in range(revs)]
    return sorted(out)


class MunEphemeris:
    """Положение Муны по её круговой орбите (два запроса к KSP вместо тысяч)."""

    def __init__(self, frame):
        self.t0 = sc.ut
        self.p0 = MUN.orbit.position_at(self.t0, frame)
        p1 = MUN.orbit.position_at(self.t0 + 600.0, frame)
        self.k = unit(cross(self.p0, p1))
        self.w = 2 * math.pi / MUN.orbit.period
        self.r = norm(self.p0)

    def pos(self, t):
        th = self.w * (t - self.t0)
        v, k = self.p0, self.k
        return add(add(mul(v, math.cos(th)), mul(cross(k, v), math.sin(th))), mul(k, dot(k, v) * (1 - math.cos(th))))


def window_miss(k, t0, eph, tc, half=2400.0):
    """Наименьшее расстояние до Муны около момента tc: (промах, момент, относительная скорость)."""
    dist = lambda t: norm(sub(kepler_pos(k, t0, t), eph.pos(t)))
    ts = [tc - half + 2 * half * i / 12 for i in range(13)]
    tb = min(ts, key=dist)
    lo, hi = tb - half / 6, tb + half / 6
    for _ in range(30):
        m1, m2 = lo + (hi - lo) / 3, hi - (hi - lo) / 3
        if dist(m1) < dist(m2):
            hi = m2
        else:
            lo = m1
    t = (lo + hi) / 2
    rel = sub(sub(kepler_pos(k, t0, t + 1), kepler_pos(k, t0, t - 1)), sub(eph.pos(t + 1), eph.pos(t - 1)))
    return dist(t), t, norm(rel) / 2


def own_encounter(orbit=None, eph=None):
    """Самый ранний проход мимо Муны внутри её сферы влияния по собственному расчёту:
    (промах, момент, относительная скорость, номер витка) или None."""
    o = orbit or V.orbit
    if o.body.name != "Kerbin":
        return None
    f = KERBIN.non_rotating_reference_frame
    eph = eph or MunEphemeris(f)
    t0 = sc.ut + 1.0
    r0 = o.position_at(t0, f)
    v0 = sub(o.position_at(t0 + 0.5, f), o.position_at(t0 - 0.5, f))
    k = kepler_state(KERBIN.gravitational_parameter, r0, v0)
    if k is None:
        return None
    soi = MUN.sphere_of_influence
    for tc, rev in kepler_crossings(k, t0, eph.r, t0):
        d, t, vr = window_miss(k, t0, eph, tc)
        if d < soi:
            return d, t, vr, rev
    return None


def own_encounter_ok(orbit=None):
    """Встреча, в которой можно не сомневаться, даже если KSP её сейчас не показывает."""
    res = own_encounter(orbit)
    return res if res is not None and res[0] < ENC_OK * MUN.sphere_of_influence else None


def log_own(res, prefix="KSP встречу с Муной сейчас не показывает, но по расчёту автопилота"):
    d, t, _, rev = res
    log(f"{prefix} корабль пройдёт в {d / 1000:.0f} км от центра Муны (сфера влияния "
        f"{MUN.sphere_of_influence / 1000:.0f} км) через {(t - sc.ut) / 3600:.1f} ч"
        + (", на втором витке" if rev else "") + " — встреча есть")


def loi_estimate(v_rel):
    """Δv выхода на круговую орбиту LUNAR_ALT с подлёта со скоростью v_rel (без данных KSP о гиперболе)."""
    mu = MUN.gravitational_parameter
    r_t = MUN.equatorial_radius + LUNAR_ALT
    return math.sqrt(v_rel ** 2 + 2 * mu / r_t) - math.sqrt(mu / r_t)


def grid_correction(node, max_dv, times):
    """Перебор коррекций по сетке (вперёд/назад и по нормали) с собственным расчётом промаха.
    Цель — пролёт на расстоянии, при котором перицентр у Муны ≈ LUNAR_ALT; встреча на втором витке
    штрафуется как 25 м/с. Возвращает (оценка, момент, (prograde, normal, radial), промах, виток, v_rel)."""
    f = KERBIN.non_rotating_reference_frame
    mu = KERBIN.gravitational_parameter
    mu_m = MUN.gravitational_parameter
    soi = MUN.sphere_of_influence
    r_t = MUN.equatorial_radius + LUNAR_ALT
    eph = MunEphemeris(f)
    o = V.orbit
    best = None
    for t in times:
        r0 = o.position_at(t, f)
        v0 = sub(o.position_at(t + 0.5, f), o.position_at(t - 0.5, f))
        basis = []
        for attr in ("prograde", "normal", "radial"):        # направления осей узла берём у самого KSP
            node.ut, node.prograde, node.normal, node.radial = t, 0.0, 0.0, 0.0
            setattr(node, attr, 1.0)
            basis.append(unit(node.burn_vector(f)))
        node.prograde = node.normal = node.radial = 0.0

        def cost(x):
            if norm(x) > max_dv:
                return None
            dvv = add(add(mul(basis[0], x[0]), mul(basis[1], x[1])), mul(basis[2], x[2]))
            k = kepler_state(mu, r0, add(v0, dvv))
            if k is None:
                return None
            out = None
            for tc, rev in kepler_crossings(k, t, eph.r, t):
                d, _, vr = window_miss(k, t, eph, tc)
                if d >= 0.9 * soi:
                    continue
                b = math.sqrt(r_t ** 2 + 2 * mu_m * r_t / max(vr, 1.0) ** 2)   # прицельная дальность под перицентр r_t
                s = norm(x) + abs(d - b) / 20_000.0 + 25.0 * rev
                if out is None or s < out[0]:
                    out = (s, d, rev, vr)
            return out

        lim = int(min(max_dv, 120))
        pts = [(p, q, 0.0) for p in range(-lim, lim + 1, 4) for q in range(-30, 31, 6)]
        found = [(c, x) for x in pts for c in [cost(x)] if c is not None]
        if not found:
            continue
        c, x = min(found, key=lambda z: z[0][0])
        x = list(x)
        for step in (2.0, 1.0, 0.5, 0.25):                  # уточнение покоординатным спуском
            improved = True
            while improved:
                improved = False
                for i in range(3):
                    for sgn in (1, -1):
                        y = list(x)
                        y[i] += sgn * step
                        cy = cost(y)
                        if cy is not None and cy[0] < c[0] - 1e-6:
                            c, x, improved = cy, y, True
        if best is None or c[0] < best[0]:
            best = (c[0], t, tuple(x), c[1], c[2], c[3])
    return best


def grid_fallback(node, engines, stages, max_dv, sps_budget, s4_budget, control_part, times):
    """Коррекция, когда обычный поиск не нашёл встречу или KSP её не подтверждает."""
    lim = max_dv if max_dv is not None else MCC1_MAX_DV
    log(f"Обычный поиск не дал подтверждённой встречи — перебор коррекций до {lim:.0f} м/с "
        "с собственным расчётом промаха")
    shift = max(0.0, sc.ut + 420.0 - min(times))      # пока шёл обычный поиск, время ушло вперёд
    times = [t + shift for t in times]
    best = grid_correction(node, lim, times)
    if best is None:
        log(f"Перебор: коррекции к Муне не дороже {lim:.0f} м/с не нашлось")
        node.remove()
        return False
    _, t, x, d, rev, vr = best
    node.ut, node.prograde, node.normal, node.radial = t, x[0], x[1], x[2]
    dv = node.delta_v
    fo = wait_patch(node, tries=30)
    loi = loi_cost(fo) if fo is not None else loi_estimate(vr)
    if fo is None and d > ENC_OK * MUN.sphere_of_influence:
        log(f"Перебор: лучший вариант проходит в {d / 1000:.0f} км от Муны — ненадёжно, не выполняю")
        node.remove()
        return False
    if sps_budget and not loi_feasible(dv, loi)[0]:
        node.remove()
        return False
    if s4_budget and s4_dv() - dv < loi + 30:
        log(f"Коррекция {dv:.0f} м/с оставит S-IVB меньше, чем нужно на LOI ({loi:.0f}) — не выполняю")
        node.remove()
        return False
    log(f"Коррекция встречи (перебор): Δv = {dv:.1f} м/с, промах мимо центра Муны {d / 1000:.0f} км, "
        f"{'на втором витке, ' if rev else ''}на LOI понадобится ≈ {loi:.0f} м/с"
        + ("" if fo is not None else " (KSP встречу пока не показывает — выполняю по собственному расчёту)"))
    execute_node(node, engines, stages=stages, ullage=engines is not None, control_part=control_part)
    return True


def traj_score(dv_weight, fr_weight):
    """Оценка коррекции: Δv манёвра с весом dv_weight плюс цена прибытия."""
    def score(node):
        o = mun_flyby(node.orbit)
        if o is not None:
            return dv_weight * node.delta_v + arrival_cost(o, fr_weight) + fragile_penalty(node.orbit)
        return miss_score(node)
    return score


def mcc_score(node):
    """Коррекции платит SPS: Δv манёвра + цена прибытия. Без встречи — промах мимо Муны (даёт градиент)."""
    o = mun_flyby(node.orbit)
    if o is not None:
        return node.delta_v + arrival_cost(o, 0.4 * FREE_RETURN_PENALTY) + fragile_penalty(node.orbit)
    return miss_score(node)


def miss_score(node):
    o = node.orbit
    if o.body.name != "Kerbin":
        return 1e12
    r_m = MUN.orbit.semi_major_axis
    e = o.eccentricity
    if e < 1e-3 or e >= 1.0:
        return 1e12
    if o.apoapsis < r_m:
        return 1e10 + (r_m - o.apoapsis)
    p = o.semi_major_axis * (1 - e * e)
    x = (p / r_m - 1) / e
    if abs(x) > 1:
        return 1e12
    t_c = o.ut_at_true_anomaly(math.acos(x))
    if t_c < node.ut:
        t_c += o.period
    return 1e6 + mun_miss(o, t_c - 2400, t_c + 2400)


def wait_patch(node, tries=6):
    for _ in range(tries):
        o2 = mun_flyby(node.orbit)
        if o2 is not None:
            return o2
        sleep(0.5)
    return None


def plan_tli():
    o = V.orbit
    f = KERBIN.non_rotating_reference_frame
    r1, r2 = o.semi_major_axis, MUN.orbit.semi_major_axis
    t_burn, dv0 = hohmann_wait(o, MUN.orbit, r1, r2, f, min_lead=1500)
    node = make_node(t_burn, prograde=dv0)
    best = (tli_score(node), node.ut, node.prograde)
    for dt in range(-1500, 1501, 100):
        if t_burn + dt < sc.ut + 600:
            continue
        node.ut = t_burn + dt
        for k in (0.97, 0.985, 1.0, 1.015, 1.03):
            node.prograde = dv0 * k
            s = tli_score(node)
            if s < best[0]:
                best = (s, node.ut, node.prograde)
    node.ut, node.prograde = best[1], best[2]
    if best[0] >= 1e9:
        node.remove()
        raise RuntimeError("Не удалось найти траекторию перелёта к Муне")
    descend(node, tli_score, steps={"ut": 20.0, "prograde": 4.0, "normal": 2.0, "radial": 2.0})
    o2 = wait_patch(node)
    if o2 is None:
        log("После подгонки встреча пропала — беру лучший грубый вариант")
        node.normal = node.radial = 0.0
        node.ut, node.prograde = best[1], best[2]
        o2 = wait_patch(node)
    if o2 is None:
        node.remove()
        raise RuntimeError("Не удалось построить перелёт к Муне. Запустите --phase tli ещё раз.")
    log(f"Расчёт TLI: Δv = {node.delta_v:.0f} м/с, перицентр у Муны ≈ {o2.periapsis_altitude / 1000:.0f} км, "
        f"наклонение {math.degrees(o2.inclination):.1f}°")
    return node


def plan_to_mun(engines_label="SPS"):
    """Манёвр к Муне с текущей орбиты: перебор моментов и Δv."""
    o = V.orbit
    times = [sc.ut + 300]
    if o.eccentricity < 1:
        tp = sc.ut + o.time_to_periapsis
        times += [tp + k * o.period for k in range(5) if tp + k * o.period > sc.ut + 200]
    node = make_node(times[0])
    best = (1e13, times[0], 0.0)
    for t in times:
        node.ut = t
        for dv in range(0, 701, 20):
            node.prograde = dv
            s = mcc_score(node)
            if s < best[0]:
                best = (s, t, float(dv))
    node.ut, node.prograde = best[1], best[2]
    node.normal = node.radial = 0.0
    descend(node, mcc_score, steps={"ut": 30.0, "prograde": 5.0, "normal": 3.0, "radial": 3.0}, iters=80)
    if mun_flyby(node.orbit) is None:
        node.remove()
        return None
    log(f"Манёвр к Муне ({engines_label}): Δv = {node.delta_v:.0f} м/с")
    return node


def flyby_wait(tries=20):
    """Встреча с Муной на текущей траектории."""
    for _ in range(tries):
        o = mun_flyby(V.orbit)
        if o is not None:
            return o
        sleep(0.5)
    return None


def correct_encounter(engines=None, stages=None, max_dv=None, sps_budget=False, score=None, min_gain=0.0,
                      control_part=None, s4_budget=False):
    """Небольшая коррекция к Муне."""
    score = score or mcc_score
    o = V.orbit
    if mun_flyby(o) is None:
        own = own_encounter_ok(o)
        if own is not None:                          # встреча есть, KSP её просто не показывает
            log_own(own)
            return True
    horizon = 4 * 3600.0
    if o.eccentricity < 1 and o.time_to_apoapsis == o.time_to_apoapsis:
        horizon = min(horizon, max(o.time_to_apoapsis * 0.6, 1200.0))
    t_soi = o.time_to_soi_change
    if t_soi == t_soi:
        horizon = min(horizon, max(t_soi - 1800.0, 600.0))
    starts = [sc.ut + 300 + horizon * k for k in (0.0, 0.15, 0.4, 0.8)]
    node = make_node(starts[0])
    base = score(node)
    cands = []
    for t in starts:
        node.ut, node.prograde, node.normal, node.radial = t, 0.0, 0.0, 0.0
        sc_ = descend(node, score, steps={"prograde": 4.0, "normal": 4.0, "radial": 4.0, "ut": 60.0},
                      iters=80)
        if sc_ < 1e6 and mun_flyby(node.orbit) is not None:
            cands.append((sc_, node.ut, node.prograde, node.normal, node.radial))
    cands.sort()
    if not cands:
        return grid_fallback(node, engines, stages, max_dv, sps_budget, s4_budget, control_part, starts[:3])
    if base < 1e6 and cands[0][0] > base - min_gain:
        node.remove()
        return True                                  # встреча есть, улучшать незачем
    fo = None
    for c in cands:                                  # встреча должна подтвердиться при повторной проверке
        node.ut, node.prograde, node.normal, node.radial = c[1:]
        fo = wait_patch(node)
        if fo is not None:
            break
    dv = node.delta_v
    if fo is None:
        log("Найденная коррекция не подтверждается (KSP то видит встречу, то нет)")
        node.ut, node.prograde, node.normal, node.radial = starts[0], 0.0, 0.0, 0.0
        return grid_fallback(node, engines, stages, max_dv, sps_budget, s4_budget, control_part, starts[:3])
    if max_dv is not None and dv > max_dv:
        log(f"Коррекция к Муне стоила бы {dv:.0f} м/с — больше допустимого ({max_dv:.0f}), не выполняю")
        node.remove()
        return False
    if sps_budget and not loi_feasible(dv, loi_cost(fo))[0]:
        node.remove()
        return False
    if s4_budget and s4_dv() - dv < loi_cost(fo) + 30:
        log(f"Коррекция {dv:.0f} м/с оставит S-IVB меньше, чем нужно на LOI ({loi_cost(fo):.0f}) — не выполняю")
        node.remove()
        return False
    log(f"Коррекция встречи: Δv = {dv:.1f} м/с → перицентр у Муны {fo.periapsis_altitude / 1000:.0f} км, "
        f"на LOI понадобится ≈ {loi_cost(fo):.0f} м/с")
    execute_node(node, engines, stages=stages, ullage=engines is not None, control_part=control_part)
    return True


def loi_feasible(extra_sps, loi_total, verbose=True):
    """Хватит ли топлива, если SPS сейчас потратит extra_sps м/с, а на LOI нужно loi_total м/с?"""
    sps = engines_named(SPS_ENGINE)
    if not sps:
        return False, 0.0, 0.0
    ve = group_isp(sps) * G0
    m0, prop = V.mass, tanks_prop(CSM_TANKS)
    m_lm = lm_mass() if lm_attached() else 0.0
    m_lm += s4_mass()                                # S-IVB (если ещё в связке) к TEI тоже уйдёт
    used0 = m0 * (1 - math.exp(-extra_sps / ve))
    if used0 >= prop:
        return False, 0.0, 0.0
    m1, prop1 = m0 - used0, prop - used0
    tei_need = tei_estimate(r_circ=MUN.equatorial_radius + LUNAR_ALT) + SPS_RESERVE

    def tei_left(x):
        used = m1 * (1 - math.exp(-x / ve))
        if used >= prop1:
            return -1.0
        mc = m1 - m_lm - used
        return ve * math.log(mc / max(mc - (prop1 - used), 1.0))

    lo = 0.0
    if tei_left(0.0) >= tei_need:
        hi = ve * math.log(m1 / max(m1 - prop1, 1.0))
        for _ in range(50):
            mid = (lo + hi) / 2
            if tei_left(mid) >= tei_need:
                lo = mid
            else:
                hi = mid
    sps_share = lo
    dps_share = 0.0
    desc = engines_named(DESC_ENGINE)
    if m_lm > 0 and desc and DPS_LOI2:
        ve_d = desc[0].vacuum_specific_impulse * G0
        landing, _ = lm_budget(DOI_PERI_MIN)
        keep = m_lm * (1 - math.exp(-(landing + 40.0) / ve_d))
        avail = tanks_prop(DESC_TANKS) - keep
        m_st = m1 * math.exp(-sps_share / ve)
        if avail > 0:
            dps_share = ve_d * math.log(m_st / (m_st - avail))
    ok = sps_share + dps_share >= loi_total and tei_left(0.0) >= tei_need
    if verbose:
        log(f"Бюджет: SPS после манёвра {extra_sps:.0f} м/с сможет дать на LOI {sps_share:.0f} м/с "
            f"(сохраняя TEI {tei_need:.0f}), посадочный двигатель LM — ещё {dps_share:.0f}; "
            f"нужно {loi_total:.0f} → {'хватает' if ok else 'НЕ ХВАТАЕТ'}")
    return ok, sps_share, dps_share


def phase_tli():
    use(sc.active_vessel)
    if V.orbit.body != KERBIN or V.orbit.periapsis_altitude < 70_000:
        raise RuntimeError("Нужна устойчивая орбита вокруг Kerbin")
    stages = booster_stages()
    if not stages:
        log("Ступеней-ускорителей нет — TLI выполнит SPS после перестроения")
        save_state(tli_remaining=900.0)
        return
    node = plan_tli()
    log("Парковочная орбита: проверка систем, ожидание окна TLI")
    rem = execute_node(node, stages=stages, ullage=True, max_accel=TLI_MAX_ACCEL)
    o = V.orbit
    log(f"Отсечка TLI: апоцентр {o.apoapsis_altitude / 1000:.0f} км "
        f"(орбита Муны — {(MUN.orbit.semi_major_axis - KERBIN.equatorial_radius) / 1000:.0f} км)", "tli")
    if rem > 2.0:
        log(f"Ступеням не хватило {rem:.0f} м/с — попробую добрать SPS после перестроения "
            "(у SPS этой ракеты мало топлива — проверьте запас)")
        save_state(tli_remaining=rem)
    else:
        save_state(tli_remaining=0.0)
        found = False
        for _ in range(8):
            sleep(1.0)
            if mun_flyby(V.orbit) is not None:
                found = True
                break
        if not found:
            log("Встречи с Муной не видно — коррекция остатком S-IVB")
        found = refine_with_s4()
        o2 = flyby_wait() if found else None
        own = own_encounter_ok() if o2 is None else None
        if own is not None:
            log_own(own)
            save_state(tli_remaining=0.0)
        elif o2 is None:
            log("Встречи с Муной пока нет — её поправит S-IVB перед перестроением "
                "(--phase transposition), а если нет — коррекция MCC-1")
            save_state(tli_remaining=1.0)
        else:
            log(f"Встреча с Муной: перицентр {o2.periapsis_altitude / 1000:.0f} км, "
                f"на LOI понадобится ≈ {loi_cost(o2):.0f} м/с"
                + ("" if returns_home(o2) else " (без свободного возврата)"))
    drop_spent_boosters()
    cutoff(s4_engines())
    V.control.throttle = 0.0
    log("TLI завершён. Следующая фаза — перестроение и стыковка (--phase transposition)")


def refine_with_s4():
    """Коррекция траектории под дешёвый LOI двигателем S-IVB."""
    left = booster_stages()
    if not left or not has_fuel(left[-1]["engines"]) or V.orbit.body.name != "Kerbin":
        return flyby_wait() is not None
    fo = flyby_wait()
    if fo is not None:
        log(f"Траектория: перицентр у Муны {fo.periapsis_altitude / 1000:.0f} км, LOI ≈ {loi_cost(fo):.0f} м/с "
            "— проверяю, можно ли дешевле силами S-IVB")
    # топливо S-IVB понадобится и на LOI (S4_LOI), поэтому Δv коррекции тоже «стоит»
    ok = correct_encounter(stages=left, score=traj_score(0.3 if S4_LOI else 0.05, FREE_RETURN_PENALTY),
                           min_gain=5.0, s4_budget=S4_LOI)
    cutoff(s4_engines())
    V.control.throttle = 0.0
    fo2 = flyby_wait()
    for attempt in range(2):
        if fo2 is not None or own_encounter_ok() is not None:
            break
        # встреча пропала (неточность исполнения или пересчёт KSP) — ещё одна коррекция той же S-IVB
        left = booster_stages()
        if not left or not has_fuel(left[-1]["engines"]):
            break
        log(f"Встреча с Муной пропала после манёвра — повторная коррекция S-IVB ({attempt + 1}/2)")
        correct_encounter(stages=left, score=traj_score(0.3, 0.4 * FREE_RETURN_PENALTY))
        cutoff(s4_engines())
        V.control.throttle = 0.0
        fo2 = flyby_wait()
    if fo2 is None and fo is not None and not ok:
        return True
    return fo2 is not None or own_encounter_ok() is not None


def drop_spent_boosters():
    """Сбрасывает S-IC/S-II, если они ещё на корабле, не зажигая следующую ступень."""
    if s1_engines():
        separate_stage("S-IC", S1_SEP, s1_engines(), lambda: bool(s1_engines()), S1_TANKS[0])
    if s2_engines():
        separate_stage("S-II", S2_SEP, s2_engines(), lambda: bool(s2_engines()), S2_TANKS[0],
                       fairing=INTERSTAGE)


# Фаза 3: перестроение, стыковка, извлечение (TD&E)
def find_vessels(max_dist=50_000):
    """CSM — ближайший корабль с CM; LM — ближайший с M.E.M. без CM (только загруженные корабли)."""
    csm = lm = None
    best_c = best_l = 1e18
    f = inertial()
    me = V.position(f)
    for x in sc.vessels:
        try:
            if x.orbit.body != body():
                continue
            names = {p.name for p in x.parts.all}
            if not names:
                continue
            d = norm(sub(x.position(f), me))
            if d > max_dist:
                continue
        except Exception:
            continue
        if CM in names and d < best_c:
            csm, best_c = x, d
        if LM_CAB in names and CM not in names and d < best_l:
            lm, best_l = x, d
    return csm, lm


def find_vessel_with(name, exclude=(), max_dist=5_000):
    f = inertial()
    me = V.position(f)
    best, bd = None, 1e18
    for x in sc.vessels:
        if any(x == e for e in exclude):
            continue
        try:
            if x.orbit.body != body() or not has_part(name, x):
                continue
            d = norm(sub(x.position(f), me))
        except Exception:
            continue
        if d < bd and d < max_dist:
            best, bd = x, d
    return best


def list_vessels():
    print("  Корабли рядом:")
    f = inertial()
    me = V.position(f)
    for x in sc.vessels:
        try:
            if x.orbit.body != body():
                continue
            d = norm(sub(x.position(f), me))
            if d > 100_000:
                continue
            names = {p.name for p in x.parts.all}
            print(f"   - «{x.name}»: {d / 1000:.2f} км, деталей {len(names)}, CM={CM in names}, "
                  f"LM={LM_CAB in names}, S-IVB={S4_TANKS[0] in names}, экипаж {x.crew_count}")
        except Exception as ex:
            print(f"   - (не удалось прочитать корабль: {ex})")


def obstacles_on_axis(chaser, tgt, pt, d, nearby, radius=3.5):
    """Расстояния вдоль оси стыковки до посторонних объектов, лежащих на этой оси."""
    f = inertial()
    out = []
    for x in nearby:
        if x == chaser or x == tgt:
            continue
        try:
            rel = sub(x.position(f), pt)
        except Exception:
            continue
        al = dot(rel, d)
        if al > -1.0 and norm(sub(rel, mul(d, al))) < radius:
            out.append(al)
    return out


def nearby_vessels(rng=300.0):
    f = inertial()
    me = V.position(f)
    out = []
    for x in sc.vessels:
        try:
            if x.orbit.body == body() and norm(sub(x.position(f), me)) < rng:
                out.append(x)
        except Exception:
            continue
    return out


def body_length_behind(port):
    """Насколько корабль простирается назад от своего стыковочного узла, м."""
    try:
        rf = port.reference_frame                 # ось y — направление узла
        return max(0.0, max(-p.position(rf)[1] for p in V.parts.all))
    except Exception:
        return 7.0


def dock(tgt, my_port, tgt_port, timeout=2400):
    """Стыковка РСУ: облёт с безопасным отступом → вход на ось → сближение по оси."""
    ctrl = V.control
    control_from(my_port.part)
    ctrl.sas = False
    ctrl.rcs = True
    for port, who in ((my_port, "свой"), (tgt_port, "целевой")):
        try:
            if port.state == sc.DockingPortState.docked:
                log(f"ВНИМАНИЕ: {who} узел уже «docked» до стыковки — освобождаю")
                decouple_port(port)
                sleep(2)
        except Exception as ex:
            print(f"  (узел: {ex})")
    if _rcs["signs"] is None:
        rcs_calibrate(tgt)
    body_len = body_length_behind(my_port)
    log("Стыковка: сближение")
    f = inertial()
    t0 = time.time()
    near, near_t = nearby_vessels(), time.time()
    wait_log_t = 0.0
    best_along, best_t = 1e9, time.time()
    retreat_until, retries, mono_t = 0.0, 0, time.time()
    along = lat = 0.0
    while time.time() - t0 < timeout:
        stt = my_port.state
        if stt == sc.DockingPortState.docked:
            break
        if stt == sc.DockingPortState.docking:      # сработали магниты — не мешаем
            rcs_stop()
            sleep(0.2)
            continue
        if time.time() - near_t > 10:
            near, near_t = nearby_vessels(), time.time()
        pm, pt = my_port.position(f), tgt_port.position(f)
        d = unit(tgt_port.direction(f))
        rel = sub(pm, pt)
        along = dot(rel, d)
        latv = sub(rel, mul(d, along))
        lat = norm(latv)
        u = unit(latv) if lat > 0.05 else any_perp(d)
        obs = [a for a in obstacles_on_axis(V, tgt, pt, d, near) if a < max(along, DOCK_ENTRY) + body_len + 3]
        entry = DOCK_ENTRY
        if obs:                                      # весь корабль должен поместиться перед обломком
            entry = min(entry, min(obs) - body_len - 3.0)
        blocked = any(0.0 < a < along + body_len + 1.0 for a in obs)
        tol = 0.25 + 0.06 * max(along, 0.0)
        aim(mul(d, -1), f)
        dist = norm(rel)
        if dist < best_along - 0.2:                   # (продвижение меряем по расстоянию между узлами)
            best_along, best_t = dist, time.time()
        if entry < 1.5:                               # обломок у самой цели — ждём, пока уплывёт
            if time.time() - wait_log_t > 60:
                log(f"На оси стыковки посторонний объект в {min(obs):.1f} м от узла цели — жду, пока уйдёт")
                wait_log_t = time.time()
            goal = add(pt, add(mul(d, max(along, DOCK_ENTRY + body_len)), mul(u, DOCK_SAFE_R)))
            vmax = 0.5
        elif retreat_until > time.time() or (not blocked and -0.5 < along <= 0.3 and lat < 1.5):
            # узлы сошлись, но не сцепились (перекос/смещение) — отойти по оси на 3 м и зайти снова.
            if retreat_until <= time.time():
                retreat_until = time.time() + 25
                retries += 1
                log(f"Узлы не сцепились (смещение {lat:.2f} м, перекос {ap_error():.1f}°) — отход и повторный заход")
            goal = add(pt, mul(d, 3.0))
            vmax = 0.25
            if along > 2.5:
                retreat_until = 0.0
        elif not blocked and along > 0.3 and lat < tol:
            if along < 3.0 and ap_error() > 4.0:           # перед касанием дождаться точной ориентации
                goal = add(pt, mul(d, along))
            else:
                goal = add(pt, mul(d, max(along - 1.5, 0.0)))  # по оси к узлу
            vmax = 0.2 if along < 3 else (0.5 if along < 15 else 1.0)
        elif not blocked and along >= 1.0 and (lat < 1.5 or along >= min(entry, DOCK_ENTRY) - 1.0):
            goal = add(pt, mul(d, along))                  # на ось на той же дальности
            vmax = 0.6 if dist < 15 else 1.0
        elif lat < DOCK_SAFE_R - 0.5:
            goal = add(pt, add(mul(d, max(along, 1.0)), mul(u, DOCK_SAFE_R)))   # сначала в сторону
            vmax = 0.6
        else:
            goal = add(pt, add(mul(d, entry), mul(u, lat)))                    # вдоль оси к точке входа
            vmax = 1.0
        err = sub(goal, pm)
        v_des = mul(err, 0.15)
        if norm(v_des) > vmax:
            v_des = mul(unit(v_des), vmax)
        rcs_translate(sub(v_des, rel_vel(tgt)))
        if time.time() - mono_t > 20:
            mono_t = time.time()
            if 0 <= mono_left() < 0.5:
                log("Монотопливо кончилось — стыковку РСУ продолжать нечем")
                break
        if time.time() - best_t > 600 or retries > 6:
            log(f"Стыковка не продвигается: до узла по оси {along:.1f} м, в стороне {lat:.1f} м, "
                f"перекос {ap_error():.1f}°, монотоплива {mono_left():.0f}, осей РСУ работает {_rcs['working']} из 3")
            break
        status("стыковка")
        sleep(0.1)
    rcs_stop()
    ok = my_port.state == sc.DockingPortState.docked
    if ok:
        log("Стыковка завершена")
    else:
        try:
            log(f"Стыковка не удалась: до узла по оси {along:.1f} м, в стороне {lat:.1f} м, "
                f"монотоплива {mono_left():.0f}")
        except Exception:
            log("Стыковка не удалась за отведённое время")
    return ok


def retire_namesakes(name, keep):
    """Переименовывает корабли с тем же именем, оставшиеся от прошлых полётов."""
    for x in list(sc.vessels):
        try:
            if x != keep and x.name == name:
                x.name = name + " (прошлый полёт)"
                log(f"Старый корабль «{name}» из прошлого полёта переименован, чтобы не перепутать")
        except Exception:
            continue


def vessel_with_cm():
    if has_part(CM):
        return V
    return find_vessel_with(CM, max_dist=2_000)


def rcs_rotation(enabled):
    """Включает/выключает РСУ для поворотов."""
    try:
        wheels = bool(V.parts.reaction_wheels)
        if wheels and V.mass < RCS_ROT_MASS:
            enabled = False                         # маховиков хватает — монотопливо бережём для смещений
        if not enabled and not wheels:
            return
        for r in V.parts.rcs:
            r.pitch_enabled = r.yaw_enabled = r.roll_enabled = enabled
    except Exception as ex:
        print(f"  (настройка РСУ: {ex})")


def phase_transposition():
    """Перестроение, стыковка и извлечение LM (TD&E)."""
    use(sc.active_vessel)
    if not has_part(CM):
        csm = vessel_with_cm()
        if csm is None:
            list_vessels()
            raise RuntimeError("Не найден CSM")
        use(csm)
    drop_spent_boosters()
    ctrl = V.control
    ctrl.throttle = 0.0

    # A. отделение CSM от LM
    if lm_attached() and lm_on_sps():
        if has_part(LES):
            log("САС ещё на корабле — сбрасываю (носовой узел нужен для стыковки)")
            jettison_les()
        refine_with_s4()                         # пока S-IVB с нами — её топливом, а не SPS
        f = inertial()
        ctrl.rcs = True
        aim(V.direction(f), f)
        log("Гашение вращения перед разделением")
        t = time.time()
        while time.time() - t < 20:
            sleep(0.5)
        if not jettison_fairing(SLA_FAIRING, "Панели SLA"):
            raise RuntimeError("Панели SLA не сбрасываются — LM из них не извлечь. Сбросьте вручную "
                               "(ПКМ по основанию обтекателя S-IVB → Deploy) и запустите фазу ещё раз.")
        sleep(3)
        ap_off()
        lm_port = port_on(V, LM_CAB)
        log("Отделение CSM от LM (узел LM расцепляется с соплом SPS)")
        decouple_port(lm_port)
        sleep(1.5)
        csm = vessel_with_cm()
        use(csm)
        ctrl = V.control
        if lm_attached():
            raise RuntimeError("Узел LM не расцепился с соплом SPS. Сделайте это вручную "
                               "(ПКМ по верхнему узлу LM → Decouple Node) и запустите фазу ещё раз.")
        log("CSM отделился", "sep")

    # B. отход, разворот, стыковка
    if not has_part(LM_CAB):
        lmv = find_vessel_with(LM_CAB, exclude=(V,), max_dist=3_000)
        if lmv is None:
            list_vessels()
            raise RuntimeError("Не найден LM (на S-IVB) рядом с CSM")
        my_port = port_on(V, NOSE)
        tgt_port = port_on(lmv, LM_CAB)
        if my_port is None or tgt_port is None:
            raise RuntimeError("Не найдены стыковочные узлы CSM/LM")
        control_from(my_port.part)
        ctrl.rcs = True
        rcs_rotation(False)
        f = inertial()
        hold_dir = V.direction(f)
        aim(hold_dir, f)
        rcs_calibrate(lmv)
        log(f"Отход CSM на {TDE_STANDOFF:.0f} м (сопло SPS выходит из узла LM строго по оси)")
        t0 = time.time()
        while time.time() - t0 < 240:
            rel = sub(my_port.position(f), tgt_port.position(f))
            if norm(rel) > TDE_STANDOFF:
                break
            rcs_translate(sub(mul(unit(rel), 0.4), rel_vel(lmv)))
            aim(hold_dir, f)
            sleep(0.1)
        null_rel_velocity(lmv)
        log("Разворот CSM на 180° — нос к LM")
        aim(unit(sub(tgt_port.position(f), my_port.position(f))), f)
        t0 = time.time()
        while ap_error() > 3 and time.time() - t0 < 300:
            rcs_translate(mul(rel_vel(lmv), -1), gain=2.0)
            sleep(0.1)
        rcs_stop()
        ok = dock(lmv, my_port, tgt_port)
        rcs_rotation(True)
        if not ok:
            raise RuntimeError("Стыковка с LM не удалась. Состыкуйтесь вручную (нос CSM к верхнему "
                               "узлу LM) и запустите --phase transposition ещё раз")
        sleep(2)
        use(vessel_with_cm())
        log("CSM пристыкован к LM", "dock1")
        lm_prop_lock(True)
        ctrl = V.control

    # C. извлечение LM из S-IVB (или S-IVB остаётся до орбиты Муны)
    if lm_attached() and s4_engines():
        dv4 = s4_dv()
        if S4_LOI and dv4 >= S4_LOI_MIN_DV:
            log(f"S-IVB остаётся в связке: у неё ≈ {dv4:.0f} м/с, она выведет корабль на орбиту Муны "
                "(у SPS этой ракеты на LOI и TEI топлива не хватает). LM извлечём уже на орбите Муны.")
        else:
            extract_from_s4()

    # D. проверка
    use(vessel_with_cm())
    require_lm()
    lm_prop_lock(True)
    control_from(parts_named(CM)[0])
    budget_report()
    complete_tli_if_needed()
    log("Перестроение завершено: LM впереди CSM, сопло SPS смотрит от него")


def extract_from_s4():
    """Извлечение LM из S-IVB (Decoupler.1) и уклонение CSM+LM от неё."""
    ctrl = V.control
    ctrl.throttle = 0.0
    control_from(parts_named(CM)[0])
    f = inertial()
    aim(V.direction(f), f)
    sleep(5)
    ap_off()
    dec = [p for p in parts_named(LM_SEP) if p.decoupler is not None]
    if not dec:
        raise RuntimeError("Не найден развязыватель LM ↔ S-IVB (Decoupler.1)")
    dec[0].decoupler.decouple()
    sleep(1.5)
    use(vessel_with_cm())
    ctrl = V.control
    if s4_engines():
        raise RuntimeError("LM не отделился от S-IVB (Decoupler.1) — расцепите вручную и запустите фазу ещё раз")
    log("Извлечение LM из S-IVB", "extract")
    s4v = find_vessel_with(S4_TANKS[0], exclude=(V,), max_dist=500)
    if s4v is not None:
        control_from(parts_named(CM)[0])
        ctrl.rcs = True
        rcs_rotation(False)
        f = inertial()
        aim(V.direction(f), f)
        rcs_calibrate(s4v)
        log("Отход CSM+LM от S-IVB и уклонение")
        move_away(s4v, 0.8, 60)
        rcs_rotation(True)
        log("Уклонение от S-IVB выполнено", "evasive")
    ctrl.rcs = False
    lm_prop_lock(True)


def require_lm():
    if REQUIRE_LM and not lm_attached():
        raise RuntimeError("LM не пристыкован к CSM. Загрузите сохранение до фазы transposition "
                           "(или выключите проверку: REQUIRE_LM = False)")


def complete_tli_if_needed():
    rem = float(STATE.get("tli_remaining", 0.0) or 0.0)
    fo = flyby_wait()
    if fo is not None and rem <= 0.5:
        save_state(tli_remaining=0.0)
        log(f"Траектория к Муне: перицентр {fo.periapsis_altitude / 1000:.0f} км, "
            f"на LOI понадобится ≈ {loi_cost(fo):.0f} м/с")
        return
    sps = engines_named(SPS_ENGINE)
    eng, cpart, w = traj_engines()
    o = V.orbit
    tli_done = o.eccentricity >= 1 or o.apoapsis > 0.8 * MUN.orbit.semi_major_axis
    if fo is not None:
        save_state(tli_remaining=0.0)
        return
    own = own_encounter_ok() if tli_done else None
    if own is not None:
        log_own(own)
        save_state(tli_remaining=0.0)
        return
    if tli_done:
        # TLI выполнен, встреча просто «съехала» — нужна маленькая коррекция, а не новый перелёт.
        log("Встречи с Муной нет — небольшая коррекция (MCC-1) " + ("S-IVB" if w < 1 else "SPS"))
        if correct_encounter(eng, max_dv=MCC1_MAX_DV, sps_budget=(w >= 1), s4_budget=(w < 1),
                             control_part=cpart, score=traj_score(w, 0.4 * FREE_RETURN_PENALTY)):
            save_state(tli_remaining=0.0)
            return
        raise RuntimeError(f"Коррекции к Муне, после которой хватит топлива на LOI "
                           f"(и не дороже {MCC1_MAX_DV:.0f} м/с), не нашлось — топливо не трачу. "
                           "Загрузите сохранение до перестроения (--phase transposition) или до TLI.")
    log("TLI не завершён ступенями — довыведение к Муне на SPS")
    node = plan_to_mun("SPS")
    if node is None:
        raise RuntimeError("Не удалось построить перелёт к Муне на SPS")
    fo = mun_flyby(node.orbit)
    if not loi_feasible(node.delta_v, loi_cost(fo))[0]:
        node.remove()
        raise RuntimeError("После такого манёвра SPS не хватит на LOI и возвращение — манёвр не выполнен.")
    execute_node(node, sps, ullage=True)
    sleep(2)
    if flyby_wait() is None and not correct_encounter(sps, max_dv=MCC1_MAX_DV, sps_budget=True):
        raise RuntimeError("После манёвра SPS встречи с Муной нет")
    save_state(tli_remaining=0.0)


# Фаза 4: коррекция (MCC)
def phase_mcc():
    use(sc.active_vessel)
    require_lm()
    lm_prop_lock(True)
    complete_tli_if_needed()
    t_soi = V.orbit.time_to_soi_change
    if t_soi == t_soi and t_soi > 3000:          # не NaN
        log("Полёт к Муне. Ожидание коррекции MCC-2 (≈40 % пути)")
        warp_to(sc.ut + 0.4 * t_soi)
    flyby_wait()
    eng, cpart, w = traj_engines()
    score = traj_score(w, 0.4 * FREE_RETURN_PENALTY)
    node = make_node(sc.ut + 600)
    base = score(node)
    best = descend(node, score, steps={"prograde": 1.0, "normal": 1.0, "radial": 1.0})
    fo = mun_flyby(node.orbit)
    ok_budget = (s4_dv() - node.delta_v >= loi_cost(fo) + 30) if (w < 1 and fo is not None) else \
        (fo is not None and loi_feasible(node.delta_v, loi_cost(fo), verbose=False)[0])
    if 0.3 < node.delta_v < 80 and fo is not None and best < base - 2.0 and ok_budget:
        log(f"MCC-2 ({'S-IVB' if w < 1 else 'SPS'}): Δv = {node.delta_v:.1f} м/с → перицентр "
            f"{fo.periapsis_altitude / 1000:.0f} км, LOI ≈ {loi_cost(fo):.0f} м/с", "mcc2")
        execute_node(node, eng, ullage=True, control_part=cpart)
    else:
        node.remove()
        fo = flyby_wait()
        if fo is not None and fo.periapsis_altitude < 8_000:
            log(f"ВНИМАНИЕ: перицентр у Муны {fo.periapsis_altitude / 1000:.0f} км — траектория в поверхность. "
                "Коррекция")
            if not correct_encounter(eng, max_dv=MCC1_MAX_DV, sps_budget=(w >= 1), s4_budget=(w < 1),
                                     control_part=cpart, score=score):
                raise RuntimeError("Траектория ведёт в поверхность Муны, а допустимой коррекции нет. "
                                   "Загрузите сохранение до TLI/перестроения.")
        else:
            log("MCC-2 не требуется (как и MCC-1 у Аполлона-11)")


# Фаза 5: выход на орбиту Муны (LOI)
def loi_plan():
    """Сколько Δv на выход на орбиту Муны может дать SPS, не залезая в запас на TEI."""
    total = loi_cost(V.orbit)
    tei_need = tei_estimate(r_circ=MUN.equatorial_radius + LUNAR_ALT) + SPS_RESERVE
    sps = engines_named(SPS_ENGINE)
    ve = group_isp(sps) * G0
    m0, m_lm, prop = V.mass, lm_mass(), tanks_prop(CSM_TANKS)

    def tei_left(x):
        used = m0 * (1 - math.exp(-x / ve))
        if used >= prop:
            return -1.0
        mc = m0 - m_lm - used
        return ve * math.log(mc / max(mc - (prop - used), 1.0))

    if tei_left(total) >= tei_need:
        return total, total
    lo, hi = 0.0, total
    for _ in range(50):
        mid = (lo + hi) / 2
        if tei_left(mid) >= tei_need:
            lo = mid
        else:
            hi = mid
    return total, lo


def loi_burns(engines, label, **kw):
    """LOI-1 и LOI-2 одним двигателем."""
    R = MUN.equatorial_radius
    r_t = R + LUNAR_ALT
    if abs(V.orbit.periapsis - r_t) < 5_000:
        log(f"LOI-1: торможение за Муной ({label})")
        burn_at("peri", R + LOI1_APO, engines, **kw)
        log("LOI-1 выполнен", "loi1")
        log("Два витка на эллиптической орбите (как у Аполлона-11)")
        warp_to(sc.ut + V.orbit.period * 1.5)
        circularize_at("peri", engines, **kw)
    else:
        log(f"LOI-1: торможение за Муной ({label}), эллипс до {LUNAR_ALT / 1000:.0f} км")
        burn_at("peri", r_t, engines, **kw)
        log("LOI-1 выполнен", "loi1")
        o = V.orbit
        circularize_at("peri" if abs(o.periapsis - r_t) <= abs(o.apoapsis - r_t) else "apo", engines, **kw)
    log(f"LOI-2 выполнен ({label})", "loi2")


def dps_burn(node):
    """Манёвр посадочным двигателем LM в связке с CSM (как у «Аполлона-13»): ось тяги — ось M.E.M."""
    desc = engines_named(DESC_ENGINE)
    rem = execute_node(node, desc, control_part=parts_named(LM_CAB)[0])
    cutoff(desc)
    control_from(parts_named(CM)[0])
    return rem


def phase_loi():
    use(sc.active_vessel)
    require_lm()
    lm_prop_lock(True)
    control_from(parts_named(CM)[0])
    sps = engines_named(SPS_ENGINE)
    if V.orbit.body.name != "Mun":
        t = V.orbit.time_to_soi_change
        if t != t:
            own = own_encounter_ok()
            if own is None:
                raise RuntimeError("Траектория не входит в сферу влияния Муны — сначала --phase mcc")
            log_own(own)
            if own[1] - sc.ut > 3 * 3600:
                log("Полёт до Муны; KSP покажет вход в сферу влияния ближе к ней")
                warp_to(own[1] - 3 * 3600)
            t = flyby_wait() and V.orbit.time_to_soi_change
            if not t or t != t:
                raise RuntimeError("KSP не показывает вход в сферу влияния Муны, хотя по расчёту встреча есть. "
                                   "Откройте карту (M) и запустите --phase loi ещё раз.")
        log("Ожидание входа в сферу влияния Муны")
        warp_to(sc.ut + t + 1)
        sleep(2)
    mu = MUN.gravitational_parameter
    o = V.orbit
    log(f"Подлёт: перицентр {o.periapsis_altitude / 1000:.0f} км, наклонение {math.degrees(o.inclination):.1f}°")
    if o.periapsis_altitude < 8_000:
        log("Перицентр слишком низко — подъём перицентра")
        eng, cpart, _ = traj_engines()
        node = make_node(sc.ut + 600)
        descend(node, lambda n: abs(n.orbit.periapsis_altitude - LUNAR_ALT)
                if n.orbit.body.name == "Mun" else 1e9,
                steps={"prograde": 2.0, "normal": 2.0, "radial": 2.0})
        execute_node(node, eng, ullage=True, control_part=cpart)
    if s4_ready():
        s4 = s4_engines()
        lmp = parts_named(LM_CAB)[0]
        total, have = loi_cost(V.orbit), s4_dv()
        log(f"LOI силами S-IVB: нужно ≈ {total:.0f} м/с, у S-IVB {have:.0f} м/с")
        if have >= total + 15:
            loi_burns(s4, "S-IVB", control_part=lmp)
        else:
            log("S-IVB тормозит, сколько может; остальное — SPS/посадочный двигатель LM")
            execute_node(make_node(sc.ut + V.orbit.time_to_periapsis, prograde=-max(have - 10.0, 0.0)),
                         s4, control_part=lmp)
            log("LOI-1 (S-IVB) выполнен", "loi1")
        extract_from_s4()
        control_from(parts_named(CM)[0])
        o = V.orbit
        if o.eccentricity < 0.1:
            log(f"Орбита Муны: {o.periapsis_altitude / 1000:.0f} × {o.apoapsis_altitude / 1000:.0f} км")
            budget_report()
            return
    total, sps_part = loi_plan()
    r_p = V.orbit.periapsis
    v_hyp = math.sqrt(mu * (2 / r_p - 1 / V.orbit.semi_major_axis))
    log(f"LOI: до круговой орбиты нужно {total:.0f} м/с; SPS может дать {sps_part:.0f} м/с, "
        f"сохранив запас на TEI")
    if sps_part >= total - 1:
        loi_burns(sps, "SPS", ullage=True)
    else:
        capture = v_hyp - math.sqrt(2 * mu / r_p) + 15.0
        if sps_part < capture or not DPS_LOI2:
            home = returns_home(V.orbit)
            raise RuntimeError(
                f"SPS не хватает на выход на орбиту Муны с запасом на возвращение "
                f"(может {sps_part:.0f} м/с, нужно хотя бы {capture:.0f}). Миссия остановлена до LOI. "
                + ("Траектория свободного возврата: после пролёта корабль сам придёт к Kerbin."
                   if home else
                   "ВНИМАНИЕ: свободного возврата нет — после пролёта корабль к Kerbin не вернётся. "
                   "Загрузите сохранение до перестроения или до TLI."))
        log(f"LOI-1: SPS тормозит на {sps_part:.0f} м/с — захват на вытянутую орбиту")
        execute_node(make_node(sc.ut + V.orbit.time_to_periapsis, prograde=-sps_part), sps, ullage=True)
        o = V.orbit
        log(f"LOI-1 выполнен: орбита {o.periapsis_altitude / 1000:.0f} × {o.apoapsis_altitude / 1000:.0f} км", "loi1")
        # LOI-2 посадочным двигателем LM — проверяем, что LM после этого ещё сядет
        r_p = o.periapsis
        v_p = math.sqrt(mu * (2 / r_p - 1 / o.semi_major_axis))
        dv2 = v_p - math.sqrt(mu / r_p)
        desc = engines_named(DESC_ENGINE)
        ve_d = desc[0].vacuum_specific_impulse * G0
        used = V.mass * (1 - math.exp(-dv2 / ve_d))
        m_lm, d_prop = lm_mass(), tanks_prop(DESC_TANKS)
        left_dv = ve_d * math.log((m_lm - used) / max(m_lm - d_prop, 1.0)) if used < d_prop else 0.0
        landing, _ = lm_budget(DOI_PERI_MIN)
        log(f"LOI-2 посадочным двигателем LM (как «Аполлон-13»): {dv2:.0f} м/с; "
            f"у посадочной ступени останется ≈ {left_dv:.0f} м/с (на посадку нужно ≈ {landing:.0f})")
        if left_dv < landing + 40:
            raise RuntimeError("После LOI-2 у посадочной ступени не хватит топлива на посадку. "
                               "Корабль на вытянутой орбите Муны; SPS сохранил топливо на TEI.")
        warp_to(sc.ut + V.orbit.period * 1.5)
        lm_prop_lock(True)
        dps_burn(make_node(sc.ut + V.orbit.time_to_periapsis, prograde=-dv2))
        log("LOI-2 выполнен (посадочный двигатель LM)", "loi2")
    o = V.orbit
    log(f"Орбита Муны: {o.periapsis_altitude / 1000:.0f} × {o.apoapsis_altitude / 1000:.0f} км")
    budget_report()


# Фаза 6: расстыковка, DOI, PDI, посадка
def part_crew(part):
    """Число кербонавтов в детали (kRPC ≥ 0.6) или None, если версия kRPC этого не умеет."""
    try:
        return len(part.crew)
    except AttributeError:
        return None
    except Exception:
        return None


def split_docked(need_lm_crew):
    """Расстыковывает CSM и LM, проверяет, где экипаж."""
    def crew_ok(n):
        return (n > 0) if need_lm_crew else (n == 0)

    msg = ("Переведите ДВУХ кербонавтов из CM в LM (ПКМ по капсуле CM → «Transfer crew» → щёлкнуть "
           "по M.E.M.). Как Армстронг и Олдрин перед расстыковкой «Орла»." if need_lm_crew else
           "Переведите экипаж из LM обратно в CM (ПКМ по M.E.M. → «Transfer crew» → CM). LM будет сброшен.")
    for attempt in range(3):
        cab = parts_named(LM_CAB)
        n = part_crew(cab[0]) if cab else None
        if n is None or not crew_ok(n):
            if CREW_PROMPTS:
                ask(msg)
            n = part_crew(cab[0]) if cab else None
            if n is not None and not crew_ok(n):
                log(f"В LM сейчас {n} чел. — экипаж ещё не переведён")
                if not CREW_PROMPTS:
                    raise RuntimeError("Нужно перевести экипаж между CM и LM (CREW_PROMPTS = False)")
                continue
        lm_prop_lock(False)
        port = port_on(V, LM_CAB) or port_on(V, NOSE)
        if port is None:
            raise RuntimeError("Не найден стыковочный узел между CSM и LM")
        try:
            port.undock()
        except Exception as ex:
            log(f"undock() не сработал ({ex}) — пробую событие узла")
            decouple_port(port)
        sleep(2)
        csm = vessel_with_cm()
        lm = find_vessel_with(LM_CAB, exclude=(csm,), max_dist=500)
        if csm is None or lm is None:
            list_vessels()
            raise RuntimeError("После расстыковки не найдены CSM и LM")
        if crew_ok(lm.crew_count):
            return csm, lm
        log(("В LM нет экипажа" if need_lm_crew else "В LM остался экипаж")
            + f" (LM: {lm.crew_count}, CSM: {csm.crew_count}) — стыкуюсь обратно")
        use(csm)
        control_from(port_on(V, NOSE).part)
        V.control.rcs = True
        rcs_rotation(False)
        ok = dock(lm, port_on(V, NOSE), port_on(lm, LM_CAB))
        rcs_rotation(True)
        if not ok:
            raise RuntimeError("Не удалось состыковаться обратно. Сделайте это вручную.")
        sleep(2)
        use(vessel_with_cm())
        lm_prop_lock(True)
    raise RuntimeError("Экипаж так и не переведён — миссия остановлена")


# Выбор площадки: день на Муне и ровное место
class BodyGrid:
    """Связь «широта/долгота тела ↔ направление в невращающейся СК» на любой момент времени."""

    def __init__(self, b):
        f = b.non_rotating_reference_frame
        self.body, self.frame, self.R = b, f, b.equatorial_radius

        def pos(lat, lon):
            try:
                return b.msl_position(lat, lon, f)
            except AttributeError:
                return b.surface_position(lat, lon, f)

        a0 = pos(0.0, 0.0)
        self.t0 = sc.ut
        self.A, self.B, self.N = unit(a0), unit(pos(0.0, 90.0)), unit(pos(90.0, 0.0))
        sleep(1.0)
        a1 = pos(0.0, 0.0)                           # куда за секунду ушла точка экватора — туда и вращение
        east = dot(sub(a1, a0), self.B)
        self.w = b.rotational_speed * (1.0 if east >= 0 else -1.0)
        self.spin = mul(cross(self.A, self.B), 1.0 if east >= 0 else -1.0)

    def direction(self, lat, lon, t):
        """Единичный вектор на точку поверхности (lat, lon) в момент t."""
        la, lo = math.radians(lat), math.radians(lon) + self.w * (t - self.t0)
        return add(add(mul(self.A, math.cos(la) * math.cos(lo)), mul(self.B, math.cos(la) * math.sin(lo))),
                   mul(self.N, math.sin(la)))

    def latlon(self, d, t):
        """Широта и долгота точки поверхности под направлением d в момент t."""
        d = unit(d)
        lat = math.degrees(math.asin(clamp(dot(d, self.N), -1.0, 1.0)))
        lon = math.degrees(math.atan2(dot(d, self.B), dot(d, self.A)) - self.w * (t - self.t0))
        return lat, (lon + 180.0) % 360.0 - 180.0

    def sense(self, r, v):
        """+1, если орбита идёт по вращению тела, −1 — против."""
        return 1.0 if dot(cross(r, v), self.spin) >= 0 else -1.0

    def check(self, vessel):
        """Самопроверка: расхождение (в градусах) с широтой/долготой корабля по данным игры."""
        fl = vessel.flight(self.body.reference_frame)
        lat, lon = self.latlon(vessel.position(self.frame), sc.ut)
        return max(abs(lat - fl.latitude), abs((lon - fl.longitude + 180.0) % 360.0 - 180.0))


def offset_latlon(lat, lon, north, east, R):
    return (lat + math.degrees(north / R),
            lon + math.degrees(east / (R * max(math.cos(math.radians(lat)), 0.05))))


def terrain_grid(b, lat, lon, n, step):
    """Высоты рельефа на сетке (2n+1)×(2n+1) с шагом step м вокруг точки: hs[i][j], i — к северу, j — к востоку."""
    R = b.equatorial_radius
    hs = []
    for i in range(-n, n + 1):
        row = []
        for j in range(-n, n + 1):
            la, lo = offset_latlon(lat, lon, i * step, j * step, R)
            row.append(b.surface_height(la, lo))
        hs.append(row)
    return hs


def adjacent_slopes(hs, step):
    """Уклоны (градусы) между соседними узлами сетки."""
    out = []
    n = len(hs)
    for i in range(n):
        for j in range(n):
            if i + 1 < n:
                out.append(math.degrees(math.atan(abs(hs[i + 1][j] - hs[i][j]) / step)))
            if j + 1 < n:
                out.append(math.degrees(math.atan(abs(hs[i][j + 1] - hs[i][j]) / step)))
    return out


def cell_slopes(hs, step):
    """Уклон (градусы) в каждом внутреннем узле сетки по центральным разностям: {(i, j): уклон}."""
    out = {}
    n = len(hs)
    for i in range(1, n - 1):
        for j in range(1, n - 1):
            gn = (hs[i + 1][j] - hs[i - 1][j]) / (2 * step)
            ge = (hs[i][j + 1] - hs[i][j - 1]) / (2 * step)
            out[(i, j)] = math.degrees(math.atan(math.hypot(gn, ge)))
    return out


def flattest_cell(hs, step, max_r):
    """Самый ровный узел сетки не дальше max_r от центра."""
    n = len(hs)
    c = n // 2
    sl = cell_slopes(hs, step)
    best = None
    for (i, j) in sl:
        if not (2 <= i <= n - 3 and 2 <= j <= n - 3):
            continue
        dn, de = (i - c) * step, (j - c) * step
        r = math.hypot(dn, de)
        if r > max_r:
            continue
        patch = max(sl[(i + di, j + dj)] for di in (-1, 0, 1) for dj in (-1, 0, 1))
        score = patch + 0.003 * r
        if best is None or score < best[0]:
            best = (score, dn, de, hs[i][j], patch)
    return best


def pick_touchdown(b, lat, lon, step=50.0, n=8, max_r=300.0):
    """Точка касания в окрестности (lat, lon): самый ровный участок карты рельефа."""
    R = b.equatorial_radius
    hs = terrain_grid(b, lat, lon, n, step)
    tried = []
    best_all = None
    for _ in range(4):
        best = None
        c = n
        sl = cell_slopes(hs, step)
        for (i, j) in sl:
            if not (2 <= i <= 2 * n - 2 and 2 <= j <= 2 * n - 2):
                continue
            dn, de = (i - c) * step, (j - c) * step
            r = math.hypot(dn, de)
            if r > max_r or any(math.hypot(dn - x, de - y) < 1.5 * step for x, y in tried):
                continue
            patch = max(sl[(i + di, j + dj)] for di in (-1, 0, 1) for dj in (-1, 0, 1))
            score = patch + 0.003 * r
            if best is None or score < best[0]:
                best = (score, dn, de, patch)
        if best is None:
            break
        _, dn, de, patch = best
        la, lo = offset_latlon(lat, lon, dn, de, R)
        micro = terrain_grid(b, la, lo, 2, 8.0)
        fine = max(adjacent_slopes(micro, 8.0))
        cand = dict(lat=la, lon=lo, h=micro[2][2], slope=max(patch, fine))
        if best_all is None or cand["slope"] < best_all["slope"]:
            best_all = cand
        if cand["slope"] <= MAX_SLOPE:
            break
        tried.append((dn, de))
    return best_all


def rot_about(a, axis, ang):
    """Поворот вектора a вокруг единичной оси axis на угол ang (для нормали орбиты r×v — по ходу движения)."""
    return add(mul(a, math.cos(ang)), mul(cross(axis, a), math.sin(ang)))


def track_profile(grid, s_dir, nrm, t_l, h_site, step=600.0, x_max=84_000.0):
    """Рельеф вдоль трассы подлёта к площадке: функция высоты от пути до площадки x (м, x > 0 — до неё)."""
    b, Rs = grid.body, grid.R + h_site
    xs, hs = [], []
    x = -2_400.0
    while x <= x_max:
        la, lo = grid.latlon(rot_about(s_dir, nrm, -x / Rs), t_l)
        xs.append(x)
        hs.append(b.surface_height(la, lo))
        x += step

    def terr(xq):
        q = (xq - xs[0]) / step
        if q <= 0:
            return hs[0]
        if q >= len(hs) - 1:
            return hs[-1]
        i = int(q)
        return hs[i] + (hs[i + 1] - hs[i]) * (q - i)

    return terr, xs, hs


def sun_elev(d, sun):
    return math.degrees(math.asin(clamp(dot(unit(d), sun), -1.0, 1.0)))


def choose_region(o, grid, t_first):
    """Район посадки на трассе ближайшего витка: Солнце высоко (и при посадке, и к взлёту), рельеф ровный."""
    b, f = grid.body, grid.frame
    sun = unit(sc.bodies["Sun"].position(f))
    ker = unit(KERBIN.position(f))
    T = o.period
    n = 240
    pts = []
    for k in range(n):
        t = t_first + k * T / n
        d = unit(o.position_at(t, f))
        lat, lon = grid.latlon(d, t)
        el = sun_elev(d, sun)
        el2 = sun_elev(grid.direction(lat, lon, t + SURFACE_STAY + 3600.0), sun)
        pts.append(dict(lat=lat, lon=lon, t=t, elev=min(el, el2), elev_now=el, near=dot(d, ker) > 0.17))
    if LAND_LON is not None:
        cands = [q for q in pts if abs((q["lon"] - LAND_LON + 180.0) % 360.0 - 180.0) < 3.0]
    else:
        cands = [q for q in pts if q["elev"] >= SUN_MIN_ELEV]
        if not cands:
            log("ВНИМАНИЕ: на трассе нет точек с высоким Солнцем — беру самые освещённые")
            cands = sorted(pts, key=lambda q: -q["elev"])[:40]
    if not cands:
        return None
    R = grid.R
    for q in cands:                                   # грубо: центр и 4 точки в 400 м
        h0 = b.surface_height(q["lat"], q["lon"])
        worst = 0.0
        for dn, de in ((400, 0), (-400, 0), (0, 400), (0, -400)):
            la, lo = offset_latlon(q["lat"], q["lon"], dn, de, R)
            worst = max(worst, abs(b.surface_height(la, lo) - h0))
        q["slope"] = math.degrees(math.atan(worst / 400.0))
        q["score"] = (q["slope"] + (0.0 if (q["near"] or not PREFER_NEAR_SIDE) else 1.0)
                      + 0.03 * max(0.0, 30.0 - q["elev"]))
    cands.sort(key=lambda q: q["score"])
    best = None
    for q in cands[:6]:                               # точнее: сетка 7×7 через 150 м
        sl = sorted(adjacent_slopes(terrain_grid(b, q["lat"], q["lon"], 3, 150.0), 150.0))
        q["rough"] = 0.5 * sl[int(0.9 * (len(sl) - 1))] + 0.5 * sl[-1]
        val = q["rough"] + q["score"] - q["slope"]
        if best is None or val < best[0]:
            best = (val, q)
    return best[1]


def plan_landing(o, grid, desc):
    """Выбор площадки и расчёт DOI под неё. Возвращает dict(site, t_doi, peri, terr, sigma) или None."""
    b, f = grid.body, grid.frame
    mu, R = b.gravitational_parameter, b.equatorial_radius
    T = o.period
    log("Выбор места посадки: дневная сторона Муны, ровная площадка (опрос рельефа, до минуты-двух)")
    region = choose_region(o, grid, sc.ut + 420.0 + T / 2)
    if region is None:
        return None
    p0, p1 = o.position_at(sc.ut, f), o.position_at(sc.ut + 5.0, f)
    nrm = unit(cross(p0, p1))
    sigma = grid.sense(p0, sub(p1, p0))
    m = V.mass
    c = dict(mu=mu, R=R, w=abs(grid.w), sigma=sigma, F=sum(e.max_vacuum_thrust for e in desc),
             ve=group_isp(desc) * G0, clr=leg_clearance(), h_site=0.0, terr=None)
    site = dict(lat=region["lat"], lon=region["lon"], h=b.surface_height(region["lat"], region["lon"]))
    peri = DOI_PERI
    plan = None
    for it in range(3):
        h_site = site["h"]
        Rs = R + h_site
        c.update(h_site=h_site, terr=lambda x, hh=h_site: hh)
        r_d, r_p = o.semi_major_axis, R + peri
        a_e = (r_d + r_p) / 2
        nom = sim_brake(r_p, 0.0, math.sqrt(mu * (2 / r_p - 1 / a_e)), m, 0.0, c)
        D, t_b = -nom["x_go"], nom["t"]
        t_half = math.pi * math.sqrt(a_e ** 3 / mu)
        ang_l = D / Rs + sigma * abs(grid.w) * t_b      # инерциальный угол от перицентра до посадки

        def err(t_d):
            u = unit(o.position_at(t_d, f))
            ld = rot_about(mul(u, -1.0), nrm, ang_l)
            sd = grid.direction(site["lat"], site["lon"], t_d + t_half + t_b)
            return math.atan2(dot(sd, cross(nrm, ld)), dot(sd, ld)), sd

        t_lo = sc.ut + 240.0
        prev, t_doi = None, None
        for i in range(181):
            t = t_lo + i * T / 180
            e, _ = err(t)
            if prev is not None and prev[1] > 0 >= e and prev[1] - e < 1.0:
                t_doi = prev[0] + (t - prev[0]) * prev[1] / (prev[1] - e)
                break
            prev = (t, e)
        if t_doi is None:
            log("Не удалось подобрать момент DOI под площадку")
            return None
        rate = 2 * math.pi / T
        for _ in range(3):
            e, sd = err(t_doi)
            t_doi += e / rate
        e, sd = err(t_doi)
        t_l = t_doi + t_half + t_b
        cross_m = math.asin(clamp(dot(sd, nrm), -1.0, 1.0)) * Rs
        s_on = unit(sub(sd, mul(nrm, dot(sd, nrm))))
        if it == 0:
            # площадку ставим точно на трассу этого захода и выбираем самую ровную точку рядом
            la, lo = grid.latlon(s_on, t_l)
            td = pick_touchdown(b, la, lo)
            if td is None:
                return None
            site = td
            continue
        terr, xs, hs = track_profile(grid, s_on, nrm, t_l, h_site)
        hmax = max(h for x, h in zip(xs, hs) if 0 <= x <= D + 12_000.0)
        new_peri = clamp(hmax + DOI_TERRAIN_MARGIN, max(DOI_PERI_MIN, h_site + 4_000.0), max(DOI_PERI, h_site + 5_000.0))
        plan = dict(site=site, t_doi=t_doi, peri=new_peri, terr=terr, sigma=sigma, t_land=t_l, cross=cross_m,
                    brake_km=D / 1000.0, hmax=hmax)
        if abs(new_peri - peri) < 300.0:
            break
        peri = new_peri
    sun = unit(sc.bodies["Sun"].position(f))
    el = sun_elev(grid.direction(site["lat"], site["lon"], plan["t_land"]), sun)
    plan["elev"] = el
    log(f"Площадка: широта {site['lat']:.2f}°, долгота {site['lon']:.2f}°, высота {site['h']:.0f} м; "
        f"уклон ≤ {site['slope']:.1f}°, Солнце {el:.0f}° над горизонтом"
        + ("" if site["slope"] <= MAX_SLOPE else " — ровнее рядом не нашлось"))
    log(f"Рельеф на подлёте до {plan['hmax'] / 1000:.1f} км → перицентр DOI {plan['peri'] / 1000:.1f} км; "
        f"торможение ≈ {plan['brake_km']:.0f} км, площадка в {abs(plan['cross']):.0f} м от трассы")
    return plan


def site_context(grid, site, desc):
    """Для повторного запуска после DOI: рельеф вдоль текущей трассы к сохранённой площадке."""
    f = grid.frame
    p, v = V.position(f), V.velocity(f)
    nrm = unit(cross(p, v))
    t_l = sc.ut + max(V.orbit.time_to_periapsis, 0.0) + 100.0
    sd = grid.direction(site["lat"], site["lon"], t_l)
    s_on = unit(sub(sd, mul(nrm, dot(sd, nrm))))
    terr, _, _ = track_profile(grid, s_on, nrm, t_l, site["h"])
    return dict(site=site, terr=terr, sigma=grid.sense(p, v))


def doi_time(lm_vessel, peri_alt):
    """Момент DOI без выбора площадки: через 5 минут (посадка там, где окажемся)."""
    return sc.ut + 300


def future_lat_lon(o, t):
    """Широта и долгота точки орбиты в момент t (с учётом вращения Муны)."""
    f = MUN.non_rotating_reference_frame
    pos = o.position_at(t, f)
    lat = MUN.latitude_at_position(pos, f)
    lon = MUN.longitude_at_position(pos, f) - math.degrees(MUN.rotational_speed * (t - sc.ut))
    return lat, (lon + 180.0) % 360.0 - 180.0


def doi_perilune(o, t_doi):
    """Перицентр после DOI: самый высокий рельеф на участке торможения + запас (не выше DOI_PERI)."""
    T = o.period
    tp = t_doi + T / 2
    hmax = 0.0
    for i in range(-8, 36):                     # от −8° до +35° дуги вокруг будущего перицентра
        lat, lon = future_lat_lon(o, tp + i * T / 360.0)
        try:
            hmax = max(hmax, MUN.surface_height(lat, lon))
        except Exception:
            return DOI_PERI
    peri = clamp(hmax + DOI_TERRAIN_MARGIN, DOI_PERI_MIN, DOI_PERI)
    log(f"Рельеф на участке посадки до {hmax / 1000:.1f} км → перицентр DOI {peri / 1000:.1f} км")
    return peri


def lm_budget(peri_alt):
    """Оценка Δv LM на посадку и взлёт."""
    mu, R = MUN.gravitational_parameter, MUN.equatorial_radius
    r_c, r_p = R + LUNAR_ALT, R + peri_alt
    v_p = math.sqrt(mu * (2 / r_p - 2 / (r_c + r_p)))
    landing = v_p + 250.0 + 8.0 * max(peri_alt - 6_000.0, 0.0) / 1000.0   # +120: перелёт к площадке
    ascent = math.sqrt(mu / (R + LM_ORBIT_ALT)) + 130.0
    return landing, ascent


def phase_descent():
    use(sc.active_vessel)
    if V.orbit.body.name != "Mun":
        raise RuntimeError("Корабль не на орбите Муны")
    if lm_attached():
        landing, ascent = lm_budget(DOI_PERI_MIN)
        d_dv, a_dv = lm_dvs()
        log(f"LM: посадочная ступень {d_dv:.0f} м/с (нужно ≈ {landing:.0f}), "
            f"взлётная {a_dv:.0f} м/с (нужно ≈ {ascent:.0f} + встреча)")
        if LM_BUDGET_CHECK and (d_dv < landing or a_dv < ascent):
            raise RuntimeError("У LM может не хватить топлива, чтобы сесть и вернуться на орбиту. "
                               "Расстыковка отменена. (Отключить проверку: LM_BUDGET_CHECK = False)")
        log("Подготовка к расстыковке: переход экипажа в LM")
        csm, lm = split_docked(need_lm_crew=True)
        log("Расстыковка CSM и LM («Колумбия» и «Орёл»)", "undock")
        try:
            retire_namesakes(CSM_NAME, csm)
            retire_namesakes(LM_NAME, lm)
            csm.name, lm.name = CSM_NAME, LM_NAME
        except Exception as ex:
            print(f"  (не удалось переименовать корабли: {ex})")
        use(csm)
        control_from(parts_named(CM)[0])
        V.control.rcs = True
        rcs_rotation(False)
        rcs_calibrate(lm)
        log("CSM отходит от LM")
        move_away(lm, 0.5, 40)
        null_rel_velocity(lm, tol=0.05)
        f = inertial()
        rd = unit(V.position(f))
        t0 = time.time()                         # разделительный манёвр CSM радиально (≈0,8 м/с)
        v_start = V.velocity(f)
        while time.time() - t0 < 60 and dot(sub(V.velocity(f), v_start), rd) < 0.8:
            rcs_translate(rd, gain=1.0)
            sleep(0.1)
        rcs_stop()
        rcs_rotation(True)
        V.control.rcs = False
        hold_stability()
    else:
        csm, lm = find_vessels()
        if lm is None:
            list_vessels()
            raise RuntimeError("Не найден LM")
    use(lm)
    lm_prop_lock(False)
    control_from(parts_named(LM_CAB)[0])         # «вперёд» M.E.M. = ось тяги Terrier
    desc = engines_named(DESC_ENGINE)
    only_engines(desc)
    budget_report()
    R = body().equatorial_radius
    o = V.orbit
    doi_done = o.periapsis_altitude < DOI_PERI + 1_500 and o.apoapsis_altitude - o.periapsis_altitude > 3_000
    plan, grid = None, None
    if AUTO_SITE:
        try:
            grid = BodyGrid(MUN)
            bad = grid.check(V)
            if bad > 0.3:
                raise RuntimeError(f"самопроверка координат не сошлась на {bad:.2f}°")
            saved = STATE.get("land_site")
            if doi_done:
                if saved and abs(sc.ut - saved.get("ut", 0.0)) < 4 * 3600:
                    plan = site_context(grid, saved, desc)
                    log(f"Площадка из прошлого запуска: {saved['lat']:.2f}°, {saved['lon']:.2f}°")
            else:
                plan = plan_landing(o, grid, desc)
        except Exception as ex:                  # выбор площадки не должен срывать посадку
            log(f"Выбор площадки не удался ({type(ex).__name__}: {ex}) — посадка по запасной схеме "
                "(торможение у перицентра, ровное место ищется у грунта)")
            traceback.print_exc()
            plan = None
    if not doi_done:
        if plan is not None:
            t_doi, peri = plan["t_doi"], plan["peri"]
            save_state(land_site=dict(plan["site"], ut=sc.ut))
        else:
            t_doi = doi_time(V, DOI_PERI)
            peri = doi_perilune(o, t_doi)
        landing, ascent = lm_budget(peri)
        if lm_dvs()[0] < landing + 40:
            log("ВНИМАНИЕ: у посадочной ступени почти нет запаса")
        r_now = o.radius_at(t_doi)
        v_now = math.sqrt(MUN.gravitational_parameter * (2 / r_now - 1 / o.semi_major_axis))
        a_new = (r_now + R + peri) / 2
        v_new = math.sqrt(MUN.gravitational_parameter * (2 / r_now - 1 / a_new))
        execute_node(make_node(t_doi, prograde=v_new - v_now), desc)
        log(f"DOI выполнен: перицентр {V.orbit.periapsis_altitude / 1000:.1f} км", "doi")
    V.control.rcs = False                        # монотопливо LM бережём до PDI
    ap_off()
    t_p = V.orbit.time_to_periapsis
    if t_p < V.orbit.period * 0.9:               # (сразу за перицентром не ждём целый виток)
        warp_to(sc.ut + t_p - (420 if plan is not None else 150))
    V.control.rcs = True
    land(desc, plan, grid)


def leg_clearance():
    """Расстояние от ЦМ до самой нижней точки корабля (по габаритам в СК поверхности)."""
    try:
        bb = V.bounding_box(V.surface_reference_frame)
        lo = bb.min if hasattr(bb, "min") else bb[0]          # kRPC ≥ 0.7 — структура, иначе кортеж
        c = -lo[0]
        if 0.3 < c < 6.0:
            return c
    except Exception:
        pass
    return LEG_CLEARANCE


def local_scan(b, lat, lon, n=8, step=50.0, chunk=12):
    """Опрос рельефа вокруг точки по частям (генератор): между частями наведение успевает сделать шаг."""
    R = b.equatorial_radius
    hs = [[0.0] * (2 * n + 1) for _ in range(2 * n + 1)]
    k = 0
    for i in range(-n, n + 1):
        for j in range(-n, n + 1):
            la, lo = offset_latlon(lat, lon, i * step, j * step, R)
            hs[i + n][j + n] = b.surface_height(la, lo)
            k += 1
            if k % chunk == 0:
                yield None
    best = flattest_cell(hs, step, n * step)
    if best is None:
        yield dict(lat=lat, lon=lon, h=hs[n][n], slope=99.0)
        return
    _, dn, de, h, patch = best
    la, lo = offset_latlon(lat, lon, dn, de, R)
    yield dict(lat=la, lon=lo, h=h, slope=patch)


def land(desc, plan=None, grid=None):
    """Посадка: PDI под площадку, торможение, перелёт к площадке, вертикальное снижение."""
    b = body()
    mu, R = b.gravitational_parameter, b.equatorial_radius
    f = b.non_rotating_reference_frame
    ctrl = V.control
    only_engines(desc)
    ctrl.gear = True
    ctrl.rcs = True
    ls = LandState()
    clr = leg_clearance()
    clr_t = time.time()
    site = plan["site"] if plan else None
    c = None
    if grid is None:
        try:
            grid = BodyGrid(b)
        except Exception as ex:
            print(f"  (координатная сетка: {ex})")
    if site is not None:
        try:
            bad = grid.check(V)                       # координаты по сетке и по данным игры должны совпасть
        except Exception:
            bad = 0.0
        if bad > 0.5:
            log(f"Самопроверка координат не сошлась ({bad:.2f}°) — наведение на площадку отключено, "
                "посадка по запасной схеме")
            site = None
    if site is not None:
        c = dict(mu=mu, R=R, w=abs(grid.w), sigma=plan["sigma"], F=sum(e.max_vacuum_thrust for e in desc),
                 ve=group_isp(desc) * G0, clr=clr, terr=plan["terr"], h_site=site["h"])
        log(f"Подготовка к PDI: наведение на площадку {site['lat']:.2f}°, {site['lon']:.2f}°")
    else:
        log("Подготовка к PDI (без заранее выбранной площадки)")
    k, t_ign, t_solve, t_trim, t_fuel = 1.0, None, 0.0, 0.0, 0.0
    scan, final_ok, direct = None, True, False
    dv_left = 1e9
    t_report = 0.0
    while True:
        if V.situation in (sc.VesselSituation.landed, sc.VesselSituation.splashed):
            break
        fl = flight()
        if time.time() - clr_t > 2 and ls.mode in ("approach", "final"):
            clr, clr_t = leg_clearance(), time.time()
        vel = sc.transform_direction(V.velocity(b.reference_frame), b.reference_frame,
                                     V.surface_reference_frame)
        m = V.mass
        a_max = max(V.available_thrust / m, 0.1)
        vh = math.hypot(vel[1], vel[2])
        alt = fl.mean_altitude
        h = fl.surface_altitude - clr
        s = dict(h=h, vs=fl.vertical_speed, vel=vel, a_max=a_max, R=R, g=mu / (R + alt) ** 2, k=k,
                 final_ok=final_ok)
        dist = None
        if site is not None:
            pos = V.position(f)
            sd = grid.direction(site["lat"], site["lon"], sc.ut)
            off = sc.transform_direction(sub(mul(sd, R + site["h"]), pos), f, V.surface_reference_frame)
            chord = math.hypot(off[1], off[2])
            dist = angle_between(pos, sd) * (R + site["h"])
            tn, te = (off[1] * dist / chord, off[2] * dist / chord) if chord > 1e-3 else (0.0, 0.0)
            s.update(tgt=(tn, te), h_tgt=alt - site["h"] - clr)
        if ls.mode == "wait":
            if site is not None and c is not None:
                if t_ign is None or (time.time() - t_solve > 5 and t_ign - sc.ut > 6):
                    # прогноз: пассивный полёт до включения + торможение по тому же закону
                    w_i = V.velocity(f)
                    r = norm(pos)
                    vr = dot(pos, w_i) / r
                    vf = math.sqrt(max(dot(w_i, w_i) - vr * vr, 0.0))
                    x_go = (tn * vel[1] + te * vel[2]) / max(vh, 1.0)
                    now = sc.ut
                    try:
                        states = coast_states(r, vr, vf, x_go, c, 700.0)
                        ti, ms = solve_ignition(states, m, c)
                    except Exception as ex:            # расчёт не должен срывать посадку
                        log(f"Расчёт PDI не удался ({type(ex).__name__}: {ex}) — посадка по запасной схеме")
                        site, c, t_ign = None, None, None
                        continue
                    first = t_ign is None
                    t_ign, t_solve = now + ti, time.time()
                    if first:
                        log(f"PDI через {ti:.0f} с, до площадки по трассе {x_go / 1000:.0f} км"
                            + (f" (прогноз промаха {abs(ms) / 1000:.1f} км — площадка вне досягаемости)"
                               if abs(ms) > 1500 else ""))
                    if abs(ms) > 8_000:                # площадку не достать — садимся по запасной схеме
                        log("Площадка недостижима с этой орбиты — посадка у перицентра, ровное место ищется рядом")
                        site, c, t_ign = None, None, None
                        continue
                s["start_ok"] = t_ign is not None and sc.ut >= t_ign
            else:
                t_p = V.orbit.time_to_periapsis
                s["start_ok"] = t_p < vh / a_max / 2 + 3 or t_p > V.orbit.period * 0.9
        else:
            s["start_ok"] = True
        if ls.mode == "brake" and c is not None and vh > 80 and time.time() - t_trim > 1.0:
            t_trim = time.time()
            w_i = V.velocity(f)
            r = norm(pos)
            vr = dot(pos, w_i) / r
            vf = math.sqrt(max(dot(w_i, w_i) - vr * vr, 0.0))
            try:
                k, _ = trim_k(k, r, vr, vf, m, (tn * vel[1] + te * vel[2]) / max(vh, 1.0), c)
            except Exception as ex:
                print(f"  (поправка торможения: {ex})")
            s["k"] = k
        if ls.mode != "wait" and time.time() - t_fuel > 3.0:
            t_fuel = time.time()
            prop = tanks_prop(DESC_TANKS)
            dv_left = c_ve(desc) * math.log(m / max(m - prop, 1.0))
            need = abs(fl.vertical_speed) + math.sqrt(2 * s["g"] * max(h, 0.0)) + vh + 60.0
            if not direct and ls.mode in ("approach", "final") and dv_left < need:
                direct = True
                log(f"Топлива посадочной ступени мало (≈ {dv_left:.0f} м/с) — сажусь сразу, без перелёта")
        if direct:
            s.pop("tgt", None)
            s["final_ok"] = True
        prev = ls.mode
        d, thr = landing_step(ls, s)
        if ls.mode != prev:
            if ls.mode == "brake":
                log("PDI: включение посадочного двигателя, торможение", "pdi")
            elif prev == "brake":
                log(f"Торможение закончено: высота {h:.0f} м, гориз. скорость {vh:.0f} м/с"
                    + (f", до площадки {dist:.0f} м" if dist is not None else "") + f", поправка k = {k:.2f}")
                if site is not None and dist > SITE_REACH:
                    log(f"До площадки {dist:.0f} м — далеко; ищу ровное место рядом")
                    site, c = None, None
                if site is None and not direct and grid is not None:
                    scan = local_scan(b, fl.latitude, fl.longitude)
                    final_ok = False
            elif ls.mode == "final":
                log(f"Над площадкой: высота {h:.0f} м — вертикальное снижение")
        if scan is not None:                           # опрос рельефа кусками, наведение не простаивает
            try:
                res = next(scan)
            except StopIteration:
                res, scan = None, None
                final_ok = True
            except Exception as ex:                    # опрос рельефа не удался — садимся там, где висим
                print(f"  (опрос рельефа: {ex})")
                res, scan = None, None
                final_ok = True
            if res is not None:
                scan = None
                final_ok = True
                if grid is not None:
                    site = res
                    log(f"Ровное место в {angle_between(V.position(f), grid.direction(res['lat'], res['lon'], sc.ut)) * R:.0f} м: "
                        f"уклон ≈ {res['slope']:.1f}°")
        aim(d, V.surface_reference_frame)
        ctrl.throttle = thr
        if ls.mode in ("approach", "final") and time.time() - t_report > 5:
            t_report = time.time()
            log(f"  [{'перелёт' if ls.mode == 'approach' else 'снижение'}] высота {h:.0f} м, "
                f"верт. {fl.vertical_speed:.1f} м/с, гориз. {vh:.1f} м/с"
                + (f", до площадки {dist:.0f} м" if dist is not None else ""))
        else:
            status("посадка")
        sleep(0.05)
    ctrl.throttle = 0.0
    ap_off()
    ctrl.sas = False
    ctrl.rcs = False                              # на грунте ориентацию держать не нужно
    log("«Орёл» сел! (Tranquility Base here...)", "land")
    try:
        sleep(2.0)
        tilt = math.degrees(angle_between(V.direction(V.surface_reference_frame), (1.0, 0.0, 0.0)))
        fl = flight()
        msg = f"LM стоит с наклоном {tilt:.1f}°, координаты {fl.latitude:.2f}°, {fl.longitude:.2f}°"
        if site is not None and grid is not None:
            miss = angle_between(V.position(f), grid.direction(site["lat"], site["lon"], sc.ut)) * R
            msg += f", {miss:.0f} м от выбранной точки"
        log(msg)
        if tilt > 12:
            log("ВНИМАНИЕ: LM стоит с большим наклоном — перед взлётом сохранитесь (F5)")
    except Exception as ex:
        print(f"  (отчёт о посадке: {ex})")
    budget_report()


def c_ve(engines):
    return group_isp(engines) * G0


def mono_left(vessel=None):
    try:
        return (vessel or V).resources.amount("MonoPropellant")
    except Exception:
        return -1.0


def tei_estimate(vessel=None, r_circ=None):
    """Δv на уход от Муны к перигею ≈ 35 км над Kerbin."""
    v = vessel or V
    kerbin = sc.bodies["Kerbin"]
    mu_k = kerbin.gravitational_parameter
    r_m = MUN.orbit.semi_major_axis
    a_t = (r_m + kerbin.equatorial_radius + 35_000) / 2
    v_inf = math.sqrt(mu_k / r_m) - math.sqrt(mu_k * (2 / r_m - 1 / a_t))
    mu = MUN.gravitational_parameter
    if r_circ is not None:
        r_p = r_circ
        v_p = math.sqrt(mu / r_p)
    else:
        o = v.orbit
        if o.body.name != "Mun":
            return 320.0
        r_p = o.periapsis
        v_p = math.sqrt(mu * (2 / r_p - 1 / o.semi_major_axis))
    return math.sqrt(v_inf ** 2 + 2 * mu / r_p) - v_p


# Запуск
PHASES = ["launch", "tli", "transposition", "mcc", "loi", "descent"]


def main():
    parser = argparse.ArgumentParser(description="Аполлон-11 на saturn_V (kRPC)")
    parser.add_argument("--phase", default="launch", choices=PHASES)
    args = parser.parse_args()
    connect()
    load_state()
    name = args.phase
    try:
        for name in PHASES[PHASES.index(args.phase):]:
            print(f"\n=========== ФАЗА: {name} ===========", flush=True)
            save_state(phase=name, phase_ut=sc.ut)       # для ksp/ksp_logger.py: фаза в телеметрии
            globals()["phase_" + name]()
    except KeyboardInterrupt:
        print("\nПрервано пользователем")
    except RuntimeError as ex:
        print(f"\nОСТАНОВ в фазе «{name}»: {ex}")
        print(f"Исправьте ситуацию (или загрузите quicksave) и продолжите: "
              f"python {os.path.basename(__file__)} --phase {name}")
    except Exception:
        traceback.print_exc()
        print(f"\nНЕОЖИДАННАЯ ОШИБКА в фазе «{name}» (текст выше пришлите автору скрипта). "
              f"Загрузите quicksave и продолжите: python {os.path.basename(__file__)} --phase {name}")
    finally:
        try:
            V.control.throttle = 0.0
        except Exception:
            pass


if __name__ == "__main__":
    main()
