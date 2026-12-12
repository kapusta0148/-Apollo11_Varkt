"""Apollo 11: спуск и посадка лунного модуля «Eagle» - от начала торможения (PDI) до касания поверхности.

    python moon_landing/lunar_landing.py          Apollo 11: книга moon_landing/Apollo-11_Landing.xlsx
    python moon_landing/lunar_landing.py --ksp    KSP (посадка на Муну): книга moon_landing/Apollo-11_Landing_KSP.xlsx

Константы Луны берутся из книги Земля -> Луна (лист «Данные для расчетов»), данные LM и спуска - с листа
«Исходные данные» этой книги. Траектория записывается на лист «Посадка» формулами Excel; программа тангажа
на торможении, которую формулами не найти, подбирается в Python по той же разностной схеме.
"""

import csv
import json
import os
import re
import sys
from math import atan2, cos, degrees, hypot, log, pi, radians, sin, sqrt

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from scipy.optimize import fsolve

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, ".."))
LOG = os.path.join(ROOT, "ksp", "logs", "2026-12-07_01-38-53")
SRC_SHEET = "Данные для расчетов"
IN, CALC, TRJ = "Исходные данные", "Расчет посадки", "Посадка"
I_, CL, TR = (f"'{n}'!" for n in (IN, CALC, TRJ))

FONT, HEAD = Font(name="Arial", size=10), PatternFill("solid", fgColor="D9E1F2")
YELLOW, BLUE = PatternFill("solid", fgColor="FFFF00"), Font(name="Arial", size=10, color="0000FF")
THIN = Side(style="thin")
BOX = Border(top=THIN, bottom=THIN, left=THIN, right=THIN)
FT, LB, LBF, NMI = 0.3048, 0.45359237, 4.4482216, 1852.0

MR = "Apollo 11 Mission Report (MSC-00171), 1969"
BN = "Bennett F.V., NASA TM X-58040, 1970"
EY = "D. Eyles, «Tales from the Lunar Module Guidance Computer»"
LT = "Apollo 11 Lunar Landing Mission: Lunar Landing Techniques (архив Purdue)"
DPS = "Descent Propulsion System, справочные данные TRW"
SHARED = dict(g0="C3", mu_m="C5", Rm="C7")

# режим, книги и исходные данные выбирает setup()
KSP = False
SRC = OUT = None
INPUTS, ROWS, X = [], {}, {}


def shared_inputs(book):
    sat = f"{book} «{SRC_SHEET}»!"
    return ("1. Общие константы - из расчёта Земля -> Луна (обновляются при каждом запуске)", [
        ("g0", "Ускорение свободного падения g0", None, "м/с²", 1, "м/с²", sat + "C3"),
        ("mu_m", "Гравитационный параметр " + ("Муны" if KSP else "Луны"), None, "км³/с²", 1e9, "м³/с²", sat + "C5"),
        ("Rm", "Средний радиус " + ("Муны" if KSP else "Луны"), None, "км", 1e3, "м", sat + "C7"),
    ])


def inputs_apollo():
    return [
        shared_inputs("Saturn-V_TLI.xlsx"),
        ("2. Луна и место посадки", [
            ("T_rot", "Период вращения Луны (сидерический)", 27.321661, "сут", 86400, "с", "справочник"),
            ("lat", "Широта места посадки", 0.6875, "град", 1, "град", MR + ": 0°41′15″ с. ш."),
            ("h_site", "Высота места посадки над средним радиусом", 0, "м", 1, "м",
             "допущение: высоты Apollo отсчитываются от уровня места посадки"),
        ]),
        ("3. Лунный модуль «Eagle» и двигатель DPS", [
            ("m0", "Масса LM в начале торможения (PDI)", 33401.6, "фунт", LB, "кг", MR + ", табл. A-I: после DOI"),
            ("P_max", "Номинальная тяга DPS (100 %)", 10500, "фунт-сила", LBF, "Н", DPS),
            ("isp", "Удельный импульс DPS", 311, "с", 1, "с", DPS + " (на полной тяге)"),
            ("k1", "Тяга на участке 1: минимальная", 10, "%", 0.01, "-", MR + ": 26 с на минимальной тяге"),
            ("k2", "Тяга на участке 2: фиксированное положение дросселя FTP", 92.5, "%", 0.01, "-", "MSC IN 67-EG-34"),
            ("k3", "Тяга на участке 3: после дросселирования", 57, "%", 0.01, "-", BN),
        ]),
        ("4. Начало торможения (PDI)", [
            ("get_pdi", "Включение DPS (PDI), GET", "102:33:05.2", "ч:мин:с", None, "с", MR + ", табл. 3-I"),
            ("h0", "Высота", 49971, "фут", FT, "м", EY),
            ("v0", "Скорость (инерциальная)", 5559.7, "фут/с", FT, "м/с", EY),
            ("vr0", "Вертикальная скорость", -2.2, "фут/с", FT, "м/с", EY),
        ]),
        ("5. Программа спуска", [
            ("t1", "Конец участка 1: выход на FTP", 26, "с", 1, "с", MR),
            ("t2", "Конец участка 2: дросселирование", 386, "с", 1, "с", MR),
            ("t_hg", "Конец торможения (high gate, P63 -> P64)", 506, "с", 1, "с", LT + ": 8 мин 26 с"),
            ("h_hg", "Высота в high gate - цель", 7129, "фут", FT, "м", MR),
            ("vr_hg", "Вертикальная скорость в high gate - цель", -125, "фут/с", FT, "м/с", MR),
            ("h_v", "Начало вертикального спуска", 150, "фут", FT, "м", BN),
            ("v_v", "Скорость вертикального спуска", 3, "фут/с", FT, "м/с", BN),
        ]),
        ("6. Факты для проверки", [
            ("t_c1", "Разворот «окнами вверх»: время от PDI", 232, "с", 1, "с", LT + ": 3 мин 52 с"),
            ("h_c1", "Разворот «окнами вверх»: высота", 42426, "фут", FT, "м", LT),
            ("t_c2", "Дросселирование: время от PDI", 384, "с", 1, "с", LT + ": 6 мин 24 с"),
            ("h_c2", "Дросселирование: высота", 23393, "фут", FT, "м", LT),
            ("get_land", "Касание поверхности, GET", "102:45:39.9", "ч:мин:с", None, "с", MR),
            ("m_land", "Масса LM после посадки", 16153.2, "фунт", LB, "кг", MR + ", табл. A-I"),
            ("v_hg_plan", "Скорость в high gate (инерциальная, план)", 506, "фут/с", FT, "м/с", BN + ", табл. I"),
            ("range", "Дальность от PDI до места посадки (план)", 260, "мор. миля", NMI, "м", BN),
        ]),
    ]


def ksp_flight(log=LOG):
    """Участок посадки из записи полёта: telemetry.csv, events.csv, vessel_start.json."""
    with open(os.path.join(log, "events.csv"), encoding="utf-8") as fh:
        ev = [e for e in csv.DictReader(fh) if e["met"] and e["vessel"] == "Eagle"]
    t_land = next(float(e["met"]) for e in ev if e["event"] == "situation" and e["details"].endswith("-> landed"))
    t_pdi = max(float(e["met"]) for e in ev if e["event"] == "engine_on" and float(e["met"]) < t_land - 30)
    m_land = next(float(re.search(r"масса ([\d.]+)", e["details"]).group(1)) * 1e3 for e in ev
                  if e["event"] == "engine_off" and float(e["met"]) >= t_land)
    with open(os.path.join(log, "telemetry.csv"), encoding="utf-8") as fh:
        rows = [r for r in csv.DictReader(fh) if r["met"] and r["vessel"] == "Eagle" and t_pdi - 1 <= float(r["met"]) <= t_land + 1]
    f = lambda r, k: float(r[k])
    pdi = min(rows, key=lambda r: abs(f(r, "met") - t_pdi))
    land = min(rows, key=lambda r: abs(f(r, "met") - t_land))
    h_site = f(land, "altitude")
    hot = False
    for r in rows:  # конец торможения: тяга после работы выше 30 % падает ниже 10 %
        if f(r, "met") > t_pdi and f(r, "throttle") > 0.3:
            hot = True
        if hot and f(r, "throttle") < 0.1:
            hg = r
            break
    t_v = next(float(e["met"]) for e in ev if e["event"] == "engine_off" and f(hg, "met") < float(e["met"]) < t_land)
    final = [r for r in rows if f(r, "met") <= t_v][-1]  # переход автопилота к вертикальному спуску
    brk = [r for r in rows if t_pdi < f(r, "met") <= f(hg, "met")]
    k_mean = sum(f(r, "throttle") for r in brk) / len(brk)
    with open(os.path.join(log, "vessel_start.json"), encoding="utf-8") as fh:
        snap = json.load(fh)
    mun = snap["bodies"]["Mun"]
    eng = next(p["engine"] for p in snap["parts"] if p["name"].startswith("liquidEngine3"))
    R = mun["equatorial_radius"]
    la0, lo0, la1, lo1 = (radians(f(r, k)) for r in (pdi, land) for k in ("latitude", "longitude"))
    ang = 2 * atan2(sqrt(sin((la1 - la0) / 2) ** 2 + cos(la0) * cos(la1) * sin((lo1 - lo0) / 2) ** 2),
                    sqrt(1 - sin((la1 - la0) / 2) ** 2 - cos(la0) * cos(la1) * sin((lo1 - lo0) / 2) ** 2))
    return dict(t_pdi=t_pdi, t_land=t_land, m_land=m_land, h_site=h_site, lat=f(land, "latitude"),
                m0=float(re.search(r"масса ([\d.]+)", next(e["details"] for e in ev if float(e["met"]) == t_pdi)).group(1)) * 1e3,
                h0=f(pdi, "altitude") - h_site, v0=f(pdi, "speed_orbital"), vr0=f(pdi, "vertical_speed"),
                t_hg=f(hg, "met") - t_pdi, h_hg=f(hg, "altitude") - h_site, vr_hg=f(hg, "vertical_speed"),
                vt_hg=f(hg, "horizontal_speed"), m_hg=f(hg, "mass"), k_mean=k_mean,
                h_v=f(final, "altitude") - h_site, v_v=-f(final, "vertical_speed"), t_v=f(final, "met"),
                range=(R + h_site) * ang, T_rot=mun["rotational_period"],
                P_max=eng["max_vacuum_thrust"], isp=eng["isp_vacuum"], rows=rows)


def inputs_ksp():
    k = ksp_flight()
    tel = f"ksp/logs/{os.path.basename(LOG)}/telemetry.csv"
    at = lambda t: f"{tel}, T+{t:.1f} с"
    return [
        shared_inputs("Saturn-V_TLI_KSP.xlsx"),
        ("2. Муна и место посадки", [
            ("T_rot", "Период вращения Муны", k["T_rot"], "с", 1, "с", "vessel_start.json (kRPC)"),
            ("lat", "Широта места посадки", round(k["lat"], 4), "град", 1, "град", at(k["t_land"])),
            ("h_site", "Высота места посадки над средним радиусом", round(k["h_site"], 1), "м", 1, "м", at(k["t_land"])),
        ]),
        ("3. Лунный модуль «Eagle» и двигатель LV-909 «Terrier»", [
            ("m0", "Масса LM в начале торможения", k["m0"], "кг", 1, "кг", "events.csv: включение двигателя"),
            ("P_max", "Тяга двигателя в пустоте (100 %)", k["P_max"], "Н", 1, "Н", "vessel_start.json"),
            ("isp", "Удельный импульс в пустоте", k["isp"], "с", 1, "с", "vessel_start.json"),
        ]),
        ("4. Начало торможения", [
            ("get_pdi", "Включение двигателя, MET", k["t_pdi"], "с", 1, "с", "events.csv"),
            ("h0", "Высота над местом посадки", round(k["h0"], 1), "м", 1, "м", at(k["t_pdi"])),
            ("v0", "Скорость (орбитальная)", round(k["v0"], 2), "м/с", 1, "м/с", at(k["t_pdi"])),
            ("vr0", "Вертикальная скорость", round(k["vr0"], 3), "м/с", 1, "м/с", at(k["t_pdi"])),
        ]),
        ("5. Программа спуска", [
            ("t_hg", "Конец торможения (тяга падает ниже 10 %)", round(k["t_hg"], 2), "с", 1, "с", at(k["t_pdi"] + k["t_hg"])),
            ("h_hg", "Высота в конце торможения - цель", round(k["h_hg"], 1), "м", 1, "м", at(k["t_pdi"] + k["t_hg"])),
            ("vr_hg", "Вертикальная скорость в конце торможения - цель", round(k["vr_hg"], 3), "м/с", 1, "м/с", at(k["t_pdi"] + k["t_hg"])),
            ("vt_hg", "Горизонтальная скорость относительно поверхности - цель", round(k["vt_hg"], 3), "м/с", 1, "м/с", at(k["t_pdi"] + k["t_hg"])),
            ("h_v", "Начало вертикального спуска", round(k["h_v"], 1), "м", 1, "м", "автопилот: H_FINAL = 60 м; " + at(k["t_v"])),
            ("v_v", "Скорость вертикального спуска", round(k["v_v"], 3), "м/с", 1, "м/с", at(k["t_v"])),
        ]),
        ("6. Факты для проверки", [
            ("k_mean", "Средняя тяга на торможении", round(k["k_mean"] * 100, 2), "%", 0.01, "-", tel),
            ("m_hg", "Масса в конце торможения", round(k["m_hg"], 1), "кг", 1, "кг", tel),
            ("get_land", "Касание поверхности, MET", k["t_land"], "с", 1, "с", "events.csv"),
            ("m_land", "Масса LM после посадки", k["m_land"], "кг", 1, "кг", "events.csv"),
            ("range", "Дальность от начала торможения до места посадки", round(k["range"], 0), "м", 1, "м", tel + " (широта и долгота)"),
        ]),
    ]


def setup(ksp):
    global KSP, SRC, OUT, INPUTS, ROWS, X
    KSP = ksp
    SRC = os.path.join(ROOT, "earth_to_moon", "Saturn-V_TLI_KSP.xlsx" if ksp else "Saturn-V_TLI.xlsx")
    OUT = os.path.join(HERE, "Apollo-11_Landing_KSP.xlsx" if ksp else "Apollo-11_Landing.xlsx")
    INPUTS = inputs_ksp() if ksp else inputs_apollo()
    ROWS, r = {}, 3
    for title, items in INPUTS:
        r += 2
        for item in items:
            ROWS[item[0]] = r
            r += 1
        r += 1
    X = {k: f"{I_}$B${r}" for k, r in ROWS.items()}


def get_s(text):
    """'102:33:05.2' -> секунды."""
    h, m, s = re.match(r"\s*(\d+):(\d+):([\d.,]+)", str(text)).groups()
    return int(h) * 3600 + int(m) * 60 + float(s.replace(",", "."))


def num(v):
    return float(str(v).replace(",", ".").replace("*10^", "e")) if isinstance(v, str) else float(v)


def read_shared(path):
    d = load_workbook(path)[SRC_SHEET]
    return {k: num(d[a].value) for k, a in SHARED.items()}


def write_inputs(wb, shared):
    ws = wb.create_sheet(IN, 0)
    ws["A1"] = ("Исходные данные посадки на Муну (KSP)" if KSP else "Исходные данные посадки Apollo 11") + \
        ". Синие значения в столбце D можно менять; столбец B (СИ) - формулы."
    ws["A1"].font = Font(name="Arial", size=12, bold=True)
    r = 3
    for title, items in INPUTS:
        ws.cell(r, 1, title).font = Font(name="Arial", size=11, bold=True)
        ws.cell(r, 1).fill = HEAD
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=7)
        for i, h in enumerate(("Параметр", "Значение, СИ", "Ед. СИ", "В источнике", "Ед. источника", "Множитель", "Источник / примечание")):
            c = ws.cell(r + 1, 1 + i, h)
            c.font, c.alignment, c.border = Font(name="Arial", size=10, bold=True), Alignment(horizontal="center", wrap_text=True), BOX
        r += 2
        for key, label, val, unit, factor, si, src in items:
            d = shared[key] if key in SHARED else val
            for c, v in enumerate((label, None, si, d, unit, factor, src), 1):
                ws.cell(r, c, v)
            if factor is None:
                h, m, s = re.match(r"\s*(\d+):(\d+):([\d.,]+)", str(d)).groups()
                ws.cell(r, 2, f"={int(h)}*3600+{int(m)}*60+{float(s.replace(',', '.'))}").number_format = "0.0"
            else:
                ws.cell(r, 2, f"=D{r}*F{r}").number_format = "0.000000E+00" if abs(num(d) * factor) >= 1e8 else "General"
            for c in range(1, 8):
                cell = ws.cell(r, c)
                cell.border = BOX
                cell.font = BLUE if c == 4 and key not in SHARED else FONT
                cell.alignment = Alignment(vertical="center", wrap_text=c in (1, 7), horizontal="center" if c in (3, 5, 6) else None)
            r += 1
        r += 1
    for c, w in dict(A=56, B=18, C=9, D=16, E=12, F=11, G=62).items():
        ws.column_dimensions[c].width = w
    ws.freeze_panes = "A3"


def read_inputs(ws):
    p = {}
    for title, items in INPUTS:
        for key, label, val, unit, factor, si, src in items:
            d = ws.cell(ROWS[key], 4).value
            p[key] = get_s(d) if factor is None else num(d) * factor
    # производные величины (те же формулы - в блоке 1 листа «Расчет посадки»)
    p["r_site"] = p["Rm"] + p["h_site"]
    p["v_rot"] = -2 * pi / p["T_rot"] * p["r_site"] * cos(radians(p["lat"]))  # орбита - против вращения Луны
    p["vt0"] = sqrt(p["v0"] ** 2 - p["vr0"] ** 2)
    return p


# Уравнения движения и разностная схема
STATE = ("C", "D", "E", "F", "G", "Q")


def derive(p, s, mode, par):
    """Столбцы строки по состоянию t, r, φ, Vr, Vt, m (B..G) и ΔV (Q)."""
    t, r, phi, vr, vt, m = (s[c] for c in "BCDEFG")
    g = p["mu_m"] / r ** 2
    if mode == "brake":  # торможение: тангаж = a + b·t, тяга - заданная доля
        psi, P = radians(par["a"] + par["b"] * t), par["k"] * p["P_max"]
    elif mode == "auto":  # торможение по закону автопилота KSP
        a_v, a_h = autopilot_brake(p, r, vr, vt - p["v_rot"], m, g, par["k"])
        psi, P = atan2(a_v, a_h), m * hypot(a_v, a_h)
    else:  # подход и вертикальный спуск: тяга даёт заданные ускорения aR, aT
        Fr = m * (par["aR"] + g - vt ** 2 / r)
        Ft = m * (par["aT"] + vr * vt / r)
        psi, P = atan2(Fr, -Ft), hypot(Fr, Ft)
    mdot = P / (p["isp"] * p["g0"])
    s.update(H=r - p["r_site"], I=psi, J=P, K=g, N=hypot(vr, vt), O=vt - p["v_rot"], P=degrees(psi),
             L=P * sin(psi) / m - g + vt ** 2 / r, M=-P * cos(psi) / m - vr * vt / r,
             R=P / p["P_max"], S=mdot, T=p["r_site"] * phi / 1e3, U=P / (m * p["g0"]))
    s["f"] = (vr, vt / r, s["L"], s["M"], -mdot, P / m)
    return s


def fly(p, s, phases):
    """phases: [(имя, режим, длительность, число шагов, параметры)]. Возвращает [(участок, строки)].
    Шаг: Адамс-Бэшфорт 2-го порядка, первый шаг участка - Эйлер (на стыке участков тяга меняется скачком)."""
    out = []
    for name, mode, dur, n, par in phases:
        if callable(par):
            par = par(s)
        rows = [derive(p, dict(s), mode, par)]
        dt = dur(s) if callable(dur) else dur
        dt /= n
        for i in range(n):
            a, b = rows[-1], rows[-2] if i else None
            y = [a[c] + dt * (1.5 * fa - 0.5 * fb if b else fa) for c, fa, fb in zip(STATE, a["f"], b["f"] if b else a["f"])]
            rows.append(derive(p, dict(zip(STATE, y), B=a["B"] + dt), mode, par))
        out.append(((name, mode, dt * n, n, par), rows))
        s = {c: rows[-1][c] for c in ("B",) + STATE}
    return out


def brake_phases(p, par):
    if KSP:
        return [("Торможение: тангаж = a + b·t", "brake", p["t_hg"], 400, dict(par, k=par["k"]))]
    return [("Торможение: тяга 10 %", "brake", p["t1"], 26, dict(par, k=p["k1"])),
            ("Торможение: тяга FTP 92,5 %", "brake", p["t2"] - p["t1"], 360, dict(par, k=p["k2"])),
            ("Торможение: тяга 57 %", "brake", p["t_hg"] - p["t2"], 120, dict(par, k=p["k3"]))]


def approach(p, s):
    """Подход: скорости меняются линейно от high gate до начала вертикального спуска."""
    T = 2 * (s["C"] - p["r_site"] - p["h_v"]) / (p["v_v"] - s["E"])
    return dict(T=T, aR=(-p["v_v"] - s["E"]) / T, aT=(p["v_rot"] - s["F"]) / T)


def descent(p, par):
    s = dict(B=0.0, C=p["r_site"] + p["h0"], D=0.0, E=p["vr0"], F=p["vt0"], G=p["m0"], Q=0.0)
    out = fly(p, s, brake_phases(p, par))
    s = {c: out[-1][1][-1][c] for c in ("B",) + STATE}
    ap = approach(p, s)
    out += fly(p, s, [("Подход: скорости меняются линейно", "guide", ap["T"], 240, dict(aR=ap["aR"], aT=ap["aT"]))])
    s = {c: out[-1][1][-1][c] for c in ("B",) + STATE}
    T5 = (s["C"] - p["r_site"]) / -s["E"]
    out += fly(p, s, [("Вертикальный спуск", "guide", T5, 60, dict(aR=0.0, aT=0.0))])
    return out


def solve(p):
    def res(x):
        par = dict(a=x[0], b=x[1], k=x[2] if KSP else None)
        y = fly(p, dict(B=0.0, C=p["r_site"] + p["h0"], D=0.0, E=p["vr0"], F=p["vt0"], G=p["m0"], Q=0.0),
                brake_phases(p, par))[-1][1][-1]
        r = [(y["H"] - p["h_hg"]) / 100, y["E"] - p["vr_hg"]]
        return r + [y["O"] - p["vt_hg"]] if KSP else r

    guesses = [[a, b, k] for a in (0.0, 5.0) for b in (0.05, 0.3) for k in (0.4, 0.3)] if KSP else \
        [[a, b] for a in (0.0, -5.0, 5.0) for b in (0.05, 0.1, 0.02)]
    best = None
    for x0 in guesses:
        x, _, ok, msg = fsolve(res, x0, full_output=True)
        err = max(abs(v) for v in res(x))
        if ok == 1 and err < 1e-7:
            best = x
            break
    assert best is not None, "подбор программы тангажа не сошёлся: " + msg
    return dict(a=best[0], b=best[1], k=best[2] if KSP else None)


# Проверка для KSP: торможение по закону самого автопилота
H_APPROACH = 350.0  # auto_pilot&craft/saturn_v_apollo11.py: высота конца торможения над грунтом, м


def autopilot_brake(p, r, vs, vh, m, g, k):
    """Ускорения от тяги (вверх a_v, назад a_h) по функции landing_step автопилота, режим «brake».
    Горизонтальная скорость гасится за время свободного падения до H_APPROACH; вверх двигатель
    тянет, только когда скорость снижения подходит к предельной, с которой ещё можно остановиться."""
    a = p["P_max"] / m
    h = r - p["r_site"]
    g_eff = max(g - vh * vh / r, 0.05)
    h_rel = max(h - H_APPROACH, 0.0)
    t_fall = (vs + sqrt(vs * vs + 2 * g_eff * h_rel)) / g_eff
    a_h = min(a, k * vh / max(t_fall, 1.0))
    vt_safe = -sqrt(2 * 0.45 * max(a - g, 0.3) * h_rel)
    a_v = min(max(0.0, g + 1.5 * (vt_safe - vs)), a) if vs < vt_safe + 5 else 0.0
    return a_v, min(a_h, sqrt(max(a * a - a_v * a_v, 0.0)))


def fly_until(p, s, mode, par, dt, stop, t_max=2000.0):
    """Тот же шаг Адамса-Бэшфорта, но до события stop(строка) вместо заданной длительности."""
    rows = [derive(p, dict(s), mode, par)]
    while not stop(rows[-1]) and rows[-1]["B"] < t_max:
        a, b = rows[-1], rows[-2] if len(rows) > 1 else None
        y = [a[c] + dt * (1.5 * fa - 0.5 * fb if b else fa) for c, fa, fb in zip(STATE, a["f"], b["f"] if b else a["f"])]
        rows.append(derive(p, dict(zip(STATE, y), B=a["B"] + dt), mode, par))
    return rows


def autopilot_check(p):
    """Посадка KSP с торможением по закону автопилота. Коэффициент k автопилот подстраивал в полёте,
    чтобы попасть в площадку; здесь он постоянный и подобран так, чтобы торможение длилось столько же, как в полёте."""
    from scipy.optimize import brentq
    s0 = dict(B=0.0, C=p["r_site"] + p["h0"], D=0.0, E=p["vr0"], F=p["vt0"], G=p["m0"], Q=0.0)
    stop = lambda r: r["O"] < 3.0 or r["H"] < 0.55 * H_APPROACH  # переход автопилота к подходу
    brake = lambda k: fly_until(p, s0, "auto", dict(k=k), 0.25, stop)
    k = brentq(lambda k: brake(k)[-1]["B"] - p["t_hg"], 0.5, 2.0, xtol=1e-6)
    rows = brake(k)
    out = [(("Торможение по закону автопилота", "auto", rows[-1]["B"], len(rows) - 1, dict(k=k)), rows)]
    s = {c: rows[-1][c] for c in ("B",) + STATE}
    ap = approach(p, s)
    out += fly(p, s, [("Подход: скорости меняются линейно", "guide", ap["T"], 240, dict(aR=ap["aR"], aT=ap["aT"]))])
    s = {c: out[-1][1][-1][c] for c in ("B",) + STATE}
    out += fly(p, s, [("Вертикальный спуск", "guide", (s["C"] - p["r_site"]) / -s["E"], 60, dict(aR=0.0, aT=0.0))])
    return k, out


# Excel: лист траектории
HEADERS = ["Участок", "t от начала торможения, с", "r, м", "φ, рад", "Vr, м/с", "Vt (инерц.), м/с", "m, кг",
           "h над местом посадки, м", "Тангаж ψ, рад", "Тяга P, Н", "g, м/с²", "Ускорение радиальное, м/с²",
           "Ускорение трансверсальное, м/с²", "V (инерц.), м/с", "Горизонтальная скорость отн. поверхности, м/с",
           "Тангаж ψ, град", "ΔV характ., м/с", "Тяга, доля от 100 %", "Расход, кг/с", "Дальность, км", "Перегрузка от тяги, ед."]
RATE = dict(C="E{0}", D="F{0}/C{0}", E="L{0}", F="M{0}", G="-S{0}", Q="J{0}/G{0}")


def ab2(ws, i, step, dt, rate):
    for c, r in rate.items():
        ws[f"{c}{i}"] = f"={c}{i - 1}+{dt}*" + (r.format(i - 1) if step == 1 else f"(1.5*{r.format(i - 1)}-0.5*{r.format(i - 2)})")


def write_traj(wb, flight, K):
    ws = wb.create_sheet(TRJ)
    ws.append(HEADERS)
    rows, i = [], 1
    mu = X["mu_m"]
    for k, ((name, mode, dur, n, par), _) in enumerate(flight):
        j = i
        for step in range(n + 1):
            i += 1
            ws[f"A{i}"] = name
            if k == 0 and step == 0:
                start = dict(B="=0", C=f"={K['r_site']}+{X['h0']}", D="=0", E=f"={X['vr0']}", F=f"={K['vt0']}",
                             G=f"={X['m0']}", Q="=0")
                for c, v in start.items():
                    ws[f"{c}{i}"] = v
            elif step == 0:
                for c in ("B",) + STATE:
                    ws[f"{c}{i}"] = f"={c}{j}"
            else:
                ws[f"B{i}"] = f"=B{i - 1}+{K['dt'][k]}"
                ab2(ws, i, step, K["dt"][k], RATE)
            if mode == "brake":
                ws[f"I{i}"] = f"=RADIANS({K['pa']}+{K['pb']}*B{i})"
                ws[f"J{i}"] = f"={K['k'][k]}*{X['P_max']}"
            else:
                fr = f"G{i}*({K['aR'][k]}+K{i}-F{i}^2/C{i})"
                ft = f"G{i}*({K['aT'][k]}+E{i}*F{i}/C{i})"
                ws[f"I{i}"] = f"=ATAN2(-({ft}),{fr})"
                ws[f"J{i}"] = f"=SQRT(({fr})^2+({ft})^2)"
            cells = dict(H=f"=C{i}-{K['r_site']}", K=f"={mu}/C{i}^2",
                         L=f"=J{i}*SIN(I{i})/G{i}-K{i}+F{i}^2/C{i}", M=f"=-J{i}*COS(I{i})/G{i}-E{i}*F{i}/C{i}",
                         N=f"=SQRT(E{i}^2+F{i}^2)", O=f"=F{i}-{K['v_rot']}", P=f"=DEGREES(I{i})",
                         R=f"=J{i}/{X['P_max']}", S=f"=J{i}/({X['isp']}*{X['g0']})", T=f"={K['r_site']}*D{i}/1000",
                         U=f"=J{i}/(G{i}*{X['g0']})")
            for c, v in cells.items():
                ws[f"{c}{i}"] = v
        rows.append((j + 1, i))
    fmt = dict(B="0.00", C="0.0", D="0.000000", E="0.000", F="0.000", G="0.00", H="0.0", I="0.00000", J="0",
               K="0.00000", L="0.0000", M="0.0000", N="0.00", O="0.00", P="0.00", Q="0.0", R="0.000", S="0.0000",
               T="0.000", U="0.000")
    for column in ws.iter_cols(min_row=2):
        for c in column:
            c.font, c.number_format = FONT, fmt.get(c.column_letter, "0.000")
    for c in ws[1]:
        c.font, c.fill = Font(name="Arial", size=11, bold=True), HEAD
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[c.column_letter].width = 15
    ws.column_dimensions["A"].width = 34
    ws.row_dimensions[1].height = 62
    ws.freeze_panes = "C2"
    return rows


# Excel: лист «Расчет посадки»
def write_calc(wb, p, par, rows):
    ws = wb.create_sheet(CALC, 1)
    R, nxt = {}, [3]
    last = rows[-1][1]
    n_brake = len(rows) - 2
    hg, ap_end = rows[n_brake - 1][1], rows[-2][1]
    rng = lambda c: f"{TR}${c}$2:${c}${last}"

    def title(text):
        nxt[0] += 1
        c = ws.cell(nxt[0], 1, text)
        c.font, c.fill = Font(name="Arial", size=12, bold=True), HEAD
        ws.merge_cells(start_row=nxt[0], start_column=1, end_row=nxt[0], end_column=4)
        for j, h in enumerate(("Параметр", "Значение", "Ед.", "Пояснение")):
            c = ws.cell(nxt[0] + 1, 1 + j, h)
            c.font, c.alignment, c.border = Font(name="Arial", size=10, bold=True), Alignment(horizontal="center"), BOX
        nxt[0] += 2

    def put(key, label, val, unit="", note="", fmt="0.00", fill=None):
        r = nxt[0]
        for j, v in enumerate((label, val, unit, note)):
            c = ws.cell(r, 1 + j, v)
            c.font, c.border = FONT, BOX
            c.alignment = Alignment(horizontal="center" if j == 2 else None, vertical="center", wrap_text=j in (0, 3))
        ws.cell(r, 2).number_format = fmt
        if fill:
            ws.cell(r, 2).fill = fill
        R[key] = f"$B${r}"
        nxt[0] += 1

    ws["A1"] = ("Расчёт посадки на Муну (KSP)" if KSP else "Расчёт посадки лунного модуля Apollo 11") + \
        ": торможение - подход - вертикальный спуск"
    ws["A1"].font = Font(name="Arial", size=16, bold=True)
    title("1. Производные параметры")
    put("r_site", "Радиус места посадки", f"={X['Rm']}+{X['h_site']}", "м", "R + высота места посадки", "0.0")
    put("v_rot", "Скорость поверхности в месте посадки", f"=-2*PI()/{X['T_rot']}*{R['r_site']}*COS(RADIANS({X['lat']}))", "м/с",
        "минус: орбита против вращения", "0.000")
    put("g_site", "Ускорение свободного падения у поверхности", f"={X['mu_m']}/{R['r_site']}^2", "м/с²", "μ / r²", "0.0000")
    put("vt0", "Трансверсальная скорость в начале торможения", f"=SQRT({X['v0']}^2-{X['vr0']}^2)", "м/с", "√(V² - Vr²)", "0.000")
    put("mdot_max", "Расход при тяге 100 %", f"={X['P_max']}/({X['isp']}*{X['g0']})", "кг/с", "P / (Iуд·g0)", "0.000")
    put("tw0", "Тяговооружённость при 100 % в начале торможения", f"={X['P_max']}/({X['m0']}*{R['g_site']})", "", "P / (m·g)", "0.000")

    title("2. Торможение: тангаж ψ = a + b·t")
    put("pa", "Тангаж a в начале торможения (подобран)", par["a"], "град", "ψ - угол тяги над горизонтом, тяга против движения", "0.0000", YELLOW)
    put("pb", "Скорость изменения тангажа b (подобрана)", par["b"], "град/с", "жёлтые ячейки подбирает lunar_landing.py", "0.000000", YELLOW)
    if KSP:
        put("pk", "Тяга на торможении, доля от 100 % (подобрана)", par["k"], "", "постоянная тяга, эквивалентная полёту", "0.0000", YELLOW)
    put("t_hg", "Конец торможения", f"={TR}B{hg}", "с", "", "0.0")
    put("h_hg", "Высота в конце торможения", f"={TR}H{hg}", "м", "цель подбора", "0.0")
    put("vr_hg", "Вертикальная скорость", f"={TR}E{hg}", "м/с", "цель подбора", "0.000")
    put("vt_hg", "Горизонтальная скорость относительно поверхности", f"={TR}O{hg}", "м/с", "цель подбора" if KSP else "результат", "0.00")
    put("v_hg", "Скорость (инерциальная)", f"={TR}N{hg}", "м/с", "", "0.00")
    put("psi_hg", "Тангаж в конце торможения", f"={TR}P{hg}", "град", "", "0.00")
    put("m_hg", "Масса в конце торможения", f"={TR}G{hg}", "кг", "", "0.0")

    title("3. Подход и вертикальный спуск")
    put("T4", "Длительность подхода", f"=2*({R['h_hg']}-{X['h_v']})/({X['v_v']}-{R['vr_hg']})", "с",
        "h: от high gate до начала вертикального спуска, скорости меняются линейно", "0.00")
    put("aR4", "Заданное радиальное ускорение", f"=(-{X['v_v']}-{R['vr_hg']})/{R['T4']}", "м/с²", "(Vr кон - Vr нач) / T", "0.00000")
    put("aT4", "Заданное трансверсальное ускорение", f"=({R['v_rot']}-{TR}F{hg})/{R['T4']}", "м/с²",
        "гасит горизонтальную скорость до скорости поверхности", "0.00000")
    put("h_v_m", "Высота в конце подхода", f"={TR}H{ap_end}", "м", "проверка: начало вертикального спуска", "0.00")
    put("T5", "Длительность вертикального спуска", f"={R['h_v_m']}/-{TR}E{ap_end}", "с", "h / |Vr|", "0.00")
    put("k_max", "Наибольшая тяга на подходе и спуске", f"=MAX({TR}R{rows[-2][0]}:R{last})", "доля", "", "0.000")
    put("k_min", "Наименьшая тяга на подходе и спуске", f"=MIN({TR}R{rows[-2][0]}:R{last})", "доля", "", "0.000")

    title("4. Итоги посадки")
    put("t_tot", "Время от начала торможения до касания", f"={TR}B{last}", "с", "", "0.0")
    put("get_land", "Касание, " + ("MET" if KSP else "GET"), f"=({X['get_pdi']}+{R['t_tot']})" + ("" if KSP else "/3600"),
        "с" if KSP else "ч", "время включения + время посадки", "0.0" if KSP else "0.00000")
    put("m_land", "Масса при касании", f"={TR}G{last}", "кг", "", "0.0")
    put("prop", "Израсходовано топлива", f"={X['m0']}-{R['m_land']}", "кг", "", "0.0")
    put("dv_c", "ΔV характеристическая (Циолковский)", f"={X['isp']}*{X['g0']}*LN({X['m0']}/{R['m_land']})", "м/с", "Iуд·g0·ln(m0 / mк)", "0.0")
    put("dv_int", "ΔV характеристическая (интеграл по траектории)", f"={TR}Q{last}", "м/с", "∫P/m dt - проверка схемы", "0.0")
    put("rng", "Дальность от начала торможения", f"={TR}T{last}", "км", "", "0.00")

    nxt[0] += 1
    r0 = nxt[0]
    ws.cell(r0, 1, "5. Сравнение с полётом в KSP" if KSP else "5. Сравнение с полётом Apollo 11").font = Font(name="Arial", size=12, bold=True)
    ws.cell(r0, 1).fill = HEAD
    ws.merge_cells(start_row=r0, start_column=1, end_row=r0, end_column=6)
    for j, h in enumerate(["Параметр", "Модель", "KSP" if KSP else "Apollo 11", "Отклонение", "Ед.", "Примечание"]):
        c = ws.cell(r0 + 1, 1 + j, h)
        c.font, c.alignment, c.border = Font(name="Arial", size=10, bold=True), Alignment(horizontal="center"), BOX
    at = lambda key: f"INDEX({rng('H')},MATCH({X[key]},{rng('B')},1))"
    if KSP:
        comp = [
            ("Высота в конце торможения", R["h_hg"], X["h_hg"], "м", "цель подбора", "0.0"),
            ("Вертикальная скорость в конце торможения", R["vr_hg"], X["vr_hg"], "м/с", "цель подбора", "0.00"),
            ("Горизонтальная скорость в конце торможения", R["vt_hg"], X["vt_hg"], "м/с", "цель подбора", "0.00"),
            ("Средняя тяга на торможении", R["pk"], X["k_mean"], "доля", "проверка", "0.000"),
            ("Масса в конце торможения", R["m_hg"], X["m_hg"], "кг", "проверка", "0.0"),
            ("Время от начала торможения до касания", R["t_tot"], f"{X['get_land']}-{X['get_pdi']}", "с", "проверка", "0.0"),
            ("Масса при посадке", R["m_land"], X["m_land"], "кг", "проверка", "0.0"),
            ("Израсходовано топлива", R["prop"], f"{X['m0']}-{X['m_land']}", "кг", "проверка", "0.0"),
            ("Дальность от начала торможения", R["rng"], f"{X['range']}/1000", "км", "проверка", "0.00"),
        ]
    else:
        comp = [
            ("Высота на 3 мин 52 с", at("t_c1"), X["h_c1"], "м", "проверка", "0"),
            ("Высота на 6 мин 24 с", at("t_c2"), X["h_c2"], "м", "проверка", "0"),
            ("Высота в high gate (8 мин 26 с)", R["h_hg"], X["h_hg"], "м", "цель подбора", "0"),
            ("Вертикальная скорость в high gate", R["vr_hg"], X["vr_hg"], "м/с", "цель подбора", "0.00"),
            ("Скорость в high gate (инерциальная)", R["v_hg"], X["v_hg_plan"], "м/с", "проверка (план)", "0.0"),
            ("Время от PDI до касания", R["t_tot"], f"{X['get_land']}-{X['get_pdi']}", "с",
             "проверка: в полёте Армстронг вёл LM вручную, обходя кратер", "0.0"),
            ("Масса при посадке", R["m_land"], X["m_land"], "кг", "проверка", "0"),
            ("Израсходовано топлива", R["prop"], f"{X['m0']}-{X['m_land']}", "кг", "проверка", "0"),
            ("Дальность от PDI до места посадки", R["rng"], f"{X['range']}/1000", "км", "проверка (план)", "0.0"),
        ]
    for i, (label, model, fact, unit, note, fmt) in enumerate(comp):
        r = r0 + 2 + i
        cells = [label, f"={model}", f"={fact}", "цель" if "цель" in note else f"=(B{r}-C{r})/ABS(C{r})", unit, note]
        for j, v in enumerate(cells):
            c = ws.cell(r, 1 + j, v)
            c.font, c.border = FONT, BOX
            c.alignment = Alignment(horizontal="left" if j in (0, 5) else "center", vertical="center", wrap_text=j == 5)
        ws.cell(r, 2).number_format = ws.cell(r, 3).number_format = fmt
        ws.cell(r, 4).number_format = "+0.0%;-0.0%;0.0%"
    for letter, width in dict(A=52, B=16, C=14, D=48, E=8, F=46).items():
        ws.column_dimensions[letter].width = width
    R["_comp"] = (r0 + 2, len(comp))
    return R


# Графики
def plot(p, flight, out):
    """results/20_lunar_landing.png: спуск Apollo 11 по модели и точки из отчётов NASA."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    ink, ink2, muted, grid, axis = "#0b0b0b", "#52514e", "#898781", "#e1e0d9", "#c3c2b7"
    blue, orange = "#2a78d6", "#eb6834"
    plt.rcParams.update({
        "font.family": "DejaVu Sans", "font.size": 10, "figure.facecolor": "#fcfcfb", "axes.facecolor": "#fcfcfb",
        "savefig.facecolor": "#fcfcfb", "axes.edgecolor": axis, "axes.labelcolor": ink2, "axes.titlesize": 11,
        "axes.titleweight": "bold", "axes.titlecolor": ink, "axes.titlelocation": "left", "axes.spines.top": False,
        "axes.spines.right": False, "axes.grid": True, "grid.color": grid, "grid.linewidth": 0.6,
        "xtick.color": muted, "ytick.color": muted, "xtick.labelcolor": ink2, "ytick.labelcolor": ink2,
        "lines.linewidth": 2.0, "legend.frameon": False, "legend.labelcolor": ink2})
    col_ = lambda key, f=1.0: [r[key] * f for _, seg in flight for r in seg]
    t, h = col_("B"), col_("H", 1e-3)
    bounds = [seg[-1]["B"] for _, seg in flight[:-1]]
    t_land = p["get_land"] - p["get_pdi"]
    fig, axs = plt.subplots(2, 3, figsize=(15, 8))
    xl = "Время от начала торможения (PDI), с"
    ax = axs[0, 0]
    ax.plot(t, h, color=blue, label="модель")
    ax.plot([p["t_c1"], p["t_c2"], p["t_hg"], t_land], [p["h_c1"] / 1e3, p["h_c2"] / 1e3, p["h_hg"] / 1e3, 0],
            "o", color=orange, ms=7, label="Apollo 11 (отчёты NASA)")
    ax.set_title("Высота над местом посадки, км")
    ax.legend(loc="upper right")
    ax = axs[0, 1]
    ax.plot(col_("T"), h, color=blue)
    ax.set_title("Профиль спуска: высота, км")
    ax.set_xlabel("Дальность от точки PDI, км")
    ax = axs[0, 2]
    ax.plot(t, col_("O"), color=blue, label="горизонтальная (отн. поверхности)")
    ax.plot(t, col_("E"), color="#7a5cc8", label="вертикальная")
    ax.plot([p["t_hg"]], [p["vr_hg"]], "o", color=orange, ms=7, label="high gate: вертикальная скорость")
    ax.set_title("Скорость, м/с")
    ax.legend(loc="upper right")
    ax = axs[1, 0]
    ax.plot(t, col_("G", 1e-3), color=blue)
    ax.plot([t_land], [p["m_land"] / 1e3], "o", color=orange, ms=7)
    ax.annotate("масса после посадки (факт)", (t_land, p["m_land"] / 1e3), xytext=(-10, 6), textcoords="offset points",
                ha="right", va="bottom", color=orange, fontsize=9)
    ax.set_title("Масса LM, т")
    ax = axs[1, 1]
    ax.axhspan(10, 60, color=grid, alpha=0.6, lw=0)
    ax.plot(t, col_("R", 100), color=blue)
    ax.text(5, 35, "область дросселирования DPS 10-60 %", color=muted, fontsize=9)
    ax.set_title("Тяга, % от номинальной")
    ax.set_ylim(0, 100)
    ax = axs[1, 2]
    ax.plot(t, col_("P"), color=blue)
    ax.set_title("Тангаж ψ (угол тяги над горизонтом), град")
    for ax in axs.flat:
        if ax is not axs[0, 1]:
            ax.set_xlabel(xl)
            for b in bounds:
                ax.axvline(b, color=axis, lw=0.9, ls=(0, (4, 3)))
    fig.suptitle("Спуск и посадка LM Apollo 11: модель (пунктир - смена участков: тяга FTP, дросселирование, high gate, "
                 "вертикальный спуск)", x=0.01, ha="left", fontsize=12, fontweight="bold", color=ink)
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, "20_lunar_landing.png")
    fig.savefig(path, dpi=160, bbox_inches="tight")
    plt.close(fig)
    return path


def main(ksp=False, path=None, verbose=True):
    setup(ksp)
    path = path or OUT
    wb = Workbook()
    del wb["Sheet"]
    write_inputs(wb, read_shared(SRC))
    p = read_inputs(wb[IN])
    par = solve(p)
    flight = descent(p, par)
    z = flight[-1][1][-1]
    assert abs(z["Q"] - p["isp"] * p["g0"] * log(p["m0"] / z["G"])) < 0.5, "шаг интегрирования велик"

    # номера строк на листе траектории известны заранее: число шагов участков задано
    rows, i = [], 1
    for (name, mode, dur, n, _), _ in flight:
        rows.append((i + 1, i + n + 1))
        i += n + 1
    R = write_calc(wb, p, par, rows)
    K = {k: CL + v for k, v in R.items() if not k.startswith("_")}
    nb = len(flight) - 2
    if KSP:
        K["k"] = [K["pk"]]
        K["dt"] = [f"({X['t_hg']}/{flight[0][0][3]})"]
    else:
        K["k"] = [X["k1"], X["k2"], X["k3"]]
        K["dt"] = [f"({X['t1']}/{flight[0][0][3]})", f"(({X['t2']}-{X['t1']})/{flight[1][0][3]})",
                   f"(({X['t_hg']}-{X['t2']})/{flight[2][0][3]})"]
    K["dt"] += [f"({K['T4']}/{flight[nb][0][3]})", f"({K['T5']}/{flight[nb + 1][0][3]})"]
    K["aR"] = [None] * nb + [K["aR4"], "0"]
    K["aT"] = [None] * nb + [K["aT4"], "0"]
    write_traj(wb, flight, K)
    wb.save(path)

    hg = flight[nb - 1][1][-1]
    k4 = [r["R"] for _, seg in flight[nb:] for r in seg]
    if verbose:
        body = "Муны" if KSP else "Луны"
        print(f"торможение: ψ = {par['a']:.3f}° + {par['b']:.5f}°/с·t" + (f", тяга {par['k'] * 100:.1f} %" if KSP else ""))
        print(f"конец торможения: t = {hg['B']:.1f} с, h = {hg['H']:.1f} м, Vr = {hg['E']:.2f} м/с, "
              f"Vгор = {hg['O']:.2f} м/с, m = {hg['G']:.1f} кг")
        print(f"подход {flight[nb][0][2]:.1f} с + вертикальный спуск {flight[nb + 1][0][2]:.1f} с, "
              f"тяга {min(k4) * 100:.1f}-{max(k4) * 100:.1f} %")
        print(f"посадка на поверхность {body}: через {z['B']:.1f} с, масса {z['G']:.1f} кг, топлива {p['m0'] - z['G']:.1f} кг, "
              f"ΔV {z['Q']:.1f} м/с, дальность {z['T']:.1f} км")
        print("записано:", os.path.relpath(path, ROOT) if path.startswith(ROOT) else path,
              "- откройте в Excel, формулы пересчитаются при открытии")
    return p, par, flight


if __name__ == "__main__":
    ksp = "--ksp" in sys.argv
    p, par, flight = main(ksp)
    if not ksp:  # для KSP график «модель против полёта» строит ksp/compare_with_model.py
        print("график:", os.path.relpath(plot(p, flight, os.path.join(ROOT, "results")), ROOT))
