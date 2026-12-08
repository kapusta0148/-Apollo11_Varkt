"""Исходные данные расчёта Земля -> Луна в параметрах KSP: Кербин, Муна и ракета из игры.

    python ksp/kerbin_inputs.py [папка_лога]          по умолчанию - последняя папка в ksp/logs

Берёт книгу earth_to_moon/Saturn-V_TLI.xlsx как образец оформления и пишет earth_to_moon/Saturn-V_TLI_KSP.xlsx
только с листами «ТТХ» и «Данные для расчетов» (в тех же ячейках, что читает saturn_tli.py). Числа берутся из
записи полёта логгером ksp_logger.py:
  * vessel_start.json - массы ступеней, двигатели, константы Кербина и Муны, атмосфера Кербина через 1 км;
  * events.csv и telemetry.csv - что произошло в полёте (горение S-IC на фиксаторах, момент TLI, высоты орбит),
    и коэффициент сопротивления Cx(M), пересчитанный из измеренной игрой силы сопротивления.
Потом расчёт:  python earth_to_moon/saturn_tli.py earth_to_moon/Saturn-V_TLI_KSP.xlsx
"""
import csv
import json
import os
import sys
from math import pi, sqrt, asin, degrees

from openpyxl import load_workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, ".."))
SRC = os.path.join(ROOT, "earth_to_moon", "Saturn-V_TLI.xlsx")
DST = os.path.join(ROOT, "earth_to_moon", "Saturn-V_TLI_KSP.xlsx")
G0 = 9.80665           # стандартное ускорение: KSP пересчитывает удельный импульс в расход с ним же
R_AIR = 287.058        # газовая постоянная воздуха KSP: 8,3144598 / 0,0289644 Дж/(кг·К)
GAMMA = 1.4            # показатель адиабаты воздуха Кербина
TF = 1000 * G0         # 1 тс в ньютонах (лист «ТТХ» - в тоннах и тоннах-силы, как у Saturn V)

# параметры миссии, заданные в автопилоте (auto_pilot&craft/saturn_v_apollo11.py)
PARKING_ALT_KM = 100.0
LUNAR_ALT_KM = 30.0
LAUNCH_AZ = 90.0
# Время перелёта TLI -> периселений для модели. В полёте Муна была поймана только на втором витке (через 23,4 ч);
# в модели (сопряжённые конические сечения, первый виток) взято время, при котором апоцентр орбиты после TLI
# такой же, как в полёте (13 084 км) - подобрано запуском saturn_tli.py.
T_FLY_H = 5.33

FONT, BOLD = Font(name="Arial", size=10), Font(name="Arial", size=10, bold=True)
HEAD = PatternFill("solid", fgColor="D9E1F2")
THIN = Side(style="thin")
BOX = Border(top=THIN, bottom=THIN, left=THIN, right=THIN)


def latest_log():
    logs = os.path.join(HERE, "logs")
    runs = sorted(d for d in os.listdir(logs) if os.path.isdir(os.path.join(logs, d)))
    return os.path.join(logs, runs[-1])


def read_csv(path):
    with open(path, encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def fnum(v):
    return float(v) if v not in ("", None) else None


def flight_facts(log):
    """Что произошло в полёте: из events.csv и telemetry.csv."""
    ev = read_csv(os.path.join(log, "events.csv"))
    tel = read_csv(os.path.join(log, "telemetry.csv"))
    f = {}
    lift = next(e for e in ev if e["event"] == "liftoff")
    ign = next(e for e in ev if e["event"] == "engine_on")
    f["ut_liftoff"] = float(lift["ut"])
    f["t_hold"] = float(lift["ut"]) - float(ign["ut"])                       # горение на фиксаторах, с
    f["m_liftoff"] = float(lift["details"].split()[1]) * 1e3                 # «масса 335.827 т»
    on = [e for e in ev if e["event"] == "engine_on" and e["met"]]
    off = [e for e in ev if e["event"] == "engine_off" and e["met"]]
    # TLI - первое включение S-IVB после выхода на орбиту
    orbit_met = next(float(e["met"]) for e in ev if e["details"] == "sub_orbital -> orbiting")
    tli_on = next(e for e in on if float(e["met"]) > orbit_met + 60)
    tli_off = next(e for e in off if float(e["met"]) > float(tli_on["met"]))
    f["t_tli"], f["t_tli_off"] = float(tli_on["met"]), float(tli_off["met"])
    # начало программы тангажа: тангаж ушёл от вертикали больше чем на 0,5°
    rows = [r for r in tel if r["met"] and float(r["met"]) > 0]
    f["t_kick"] = next(float(r["met"]) for r in rows if float(r["pitch"]) < 89.5)
    # Cx(M): сила сопротивления, измеренная игрой, / (q · S); S - мидель ступени 5 м
    S = pi * 5.0 ** 2 / 4
    sep = next(float(e["met"]) for e in ev if e["event"] == "parts" and e["met"] and float(e["met"]) > 30)
    pts = [(float(r["mach"]), float(r["drag"]) / (float(r["dynamic_pressure"]) * S)) for r in rows
           if float(r["met"]) < sep and float(r["dynamic_pressure"]) > 50 and r["vessel"] == "saturn V"]
    edges = [0, 0.3, 0.5, 0.7, 0.85, 0.95, 1.05, 1.2, 1.5, 2.0, 2.5, 3.0]
    table = []
    for a, b in zip(edges, edges[1:]):
        cx = sorted(c for m, c in pts if a < m <= b)
        if cx:
            table.append((round((a + b) / 2, 3), round(cx[len(cx) // 2], 3)))
    table = [(0.0, table[0][1])] + table + [(1000.0, table[-1][1])]
    f["cx"] = table
    return f


def stages(snap):
    """Группы отделения из vessel_start.json -> S-IC, S-II, S-IVB, полезная нагрузка (CSM + LM + САС)."""
    g = {s["decouple_stage"]: s for s in snap["stages"]}
    eng = lambda s: next(iter(s["engines"].values()))
    out = dict(s1=g[10], s2=g[9], s3=g[7])
    out["e1"], out["e2"], out["e3"] = (eng(out[k]) for k in ("s1", "s2", "s3"))
    out["payload"] = sum(s["mass"] for k, s in g.items() if k in (5, 2, -1))
    return out


def atmosphere(snap):
    """Таблица атмосферы Кербина: h, p, ρ из игры; T = p/(ρ·R), a = √(γ·R·T)."""
    rows, last_T = [], None
    for r in snap["bodies"]["Kerbin"]["atmosphere_table"]:
        p, rho = r["pressure"], r["density"]
        T = p / (rho * R_AIR) if rho > 0 else last_T
        last_T = T
        rows.append((r["altitude"] / 1e3, p, rho, T, sqrt(GAMMA * R_AIR * T)))
    return rows


def put(ws, addr, value, font=FONT, fmt=None):
    c = ws[addr]
    c.value, c.font = value, font
    if fmt:
        c.number_format = fmt
    return c


def write_ttx(wb, snap, st, f):
    del wb["ТТХ"]                       # лист реального Saturn V не подходит: пишем заново в тех же ячейках
    ws = wb.create_sheet("ТТХ", 0)
    s1, s2, s3, e1, e2, e3 = (st[k] for k in ("s1", "s2", "s3", "e1", "e2", "e3"))
    n1, n2, n3 = (s["engines"][next(iter(s["engines"]))]["count"] for s in (s1, s2, s3))
    burned = snap["total_mass"] - f["m_liftoff"]                          # сгорело на фиксаторах
    F1v, F1s = n1 * e1["vacuum_thrust"], n1 * e1["vacuum_thrust"] * e1["isp_sea_level"] / e1["isp_vacuum"]
    dry_all = s1["dry_mass"] + s2["dry_mass"] + s3["dry_mass"] + st["payload"]
    rows = [
        ("B1", "ТТХ «Saturn V» в KSP (Saturn-V.craft, данные игры: ksp/logs/…/vessel_start.json)", BOLD),
        ("E1", "Двигатели (KSP 1.12.5)", BOLD),
        ("A2", "Ракета-носитель", BOLD),
        ("B3", "Число деталей"), ("C3", snap["parts_count"]),
        ("B4", "Стартовый вес на столе, т"), ("C4", round(snap["total_mass"] / 1e3, 3)),
        ("B5", "Сухие веса ступеней + полезная нагрузка, т"), ("C5", round(dry_all / 1e3, 3)),
        ("D5", "полезная нагрузка (CSM + LM + САС) = C5 − C12 − C24 − C37"),
        ("B6", "Вес при отрыве от стола, т"), ("C6", "=C10+C22+C35+(C5-C12-C24-C37)"),
        ("A7", "ПЕРВАЯ СТУПЕНЬ (S-IC)", BOLD),
        ("B8", "Двигательная установка"), ("C8", f"{n1} × KE-1 «Mastodon»"),
        ("B9", "Топливо в баках, т"), ("C9", round(s1["propellant"] / 1e3, 3)),
        ("D9", "Size4.Tank.04 заправлен на 40 % + адаптер Size4.EngineAdapter.01"),
        ("B10", "Вес при отрыве, т"), ("C10", "=C11+C12"),
        ("B11", "Топливо в полёте, т"), ("C11", round((s1["propellant"] - burned) / 1e3, 3)),
        ("D11", f"{burned / 1e3:.2f} т сгорает за {f['t_hold']:.1f} с работы на фиксаторах (events.csv)"),
        ("B12", "Сухой вес, т"), ("C12", round(s1["dry_mass"] / 1e3, 3)),
        ("B17", "Тяга у земли, тс"), ("C17", round(F1s / TF, 3)), ("D17", f"{F1s / 1e3:.1f} кН"),
        ("B18", "Тяга в вакууме, тс"), ("C18", round(F1v / TF, 3)), ("D18", f"{F1v / 1e3:.1f} кН"),
        ("B19", "Продолжительность работы, с"), ("C19", "=C11*G3/C17"),
        ("A20", "ВТОРАЯ СТУПЕНЬ (S-II)", BOLD),
        ("B21", "Двигательная установка"), ("C21", f"{n2} × RE-I2 «Skiff»"),
        ("B22", "Стартовый вес, т"), ("C22", "=C24+C26"),
        ("B24", "Сухой вес, т"), ("C24", round(s2["dry_mass"] / 1e3, 3)),
        ("D24", "с межступенчатым обтекателем fairingSize4"),
        ("B26", "Вес топлива, т"), ("C26", round(s2["propellant"] / 1e3, 3)), ("D26", "Size4.Tank.03 заправлен на 40 %"),
        ("B30", "Тяга в вакууме, тс"), ("C30", round(n2 * e2["vacuum_thrust"] / TF, 3)),
        ("D30", f"{n2 * e2['vacuum_thrust'] / 1e3:.1f} кН"),
        ("B31", "Продолжительность работы, с"), ("C31", "=C26*C32/C30"),
        ("B32", "Удельный импульс в вакууме, с"), ("C32", e2["isp_vacuum"]),
        ("A33", "ТРЕТЬЯ СТУПЕНЬ (S-IVB)", BOLD),
        ("B34", "Двигательная установка"), ("C34", f"{n3} × RE-I2 «Skiff»"),
        ("B35", "Стартовый вес, т"), ("C35", "=C37+C39"),
        ("B37", "Сухой вес, т"), ("C37", round(s3["dry_mass"] / 1e3, 3)),
        ("D37", "с обтекателем SLA fairingSize3 и развязывателем LM"),
        ("B39", "Вес топлива, т"), ("C39", round(s3["propellant"] / 1e3, 3)), ("D39", "Kerbodyne S3-7200"),
        ("B42", "Тяга в вакууме, тс"), ("C42", round(n3 * e3["vacuum_thrust"] / TF, 3)),
        ("D42", f"{n3 * e3['vacuum_thrust'] / 1e3:.1f} кН"),
        ("B43", "Продолжительность работы, с"), ("C43", "=C39*C44/C42"),
        ("B44", "Удельный импульс в вакууме, с"), ("C44", e3["isp_vacuum"]),
        ("E2", "KE-1 «Mastodon» (S-IC)", BOLD),
        ("F3", "Удельный импульс у земли, с"), ("G3", e1["isp_sea_level"]),
        ("F4", "Удельный импульс в вакууме, с"), ("G4", e1["isp_vacuum"]),
        ("F5", "Тяга в вакууме одного двигателя, кН"), ("G5", e1["vacuum_thrust"] / 1e3),
        ("E7", "RE-I2 «Skiff» (S-II, S-IVB)", BOLD),
        ("F8", "Удельный импульс у земли, с"), ("G8", e2["isp_sea_level"]),
        ("F9", "Удельный импульс в вакууме, с"), ("G9", e2["isp_vacuum"]),
        ("F10", "Тяга в вакууме одного двигателя, кН"), ("G10", e2["vacuum_thrust"] / 1e3),
        ("E12", "Корабль (полезная нагрузка)", BOLD),
        ("F13", "CSM: RE-J10 «Wolfhound», тяга, кН"), ("G13", 375.0),
        ("F14", "LM, посадочная ступень: LV-909 «Terrier», кН"), ("G14", 60.0),
        ("F15", "LM, взлётная ступень: 48-7S «Spark», кН"), ("G15", 20.0),
        ("F16", "Масса полезной нагрузки, т"), ("G16", round(st["payload"] / 1e3, 3)),
    ]
    for item in rows:
        addr, v = item[0], item[1]
        put(ws, addr, v, item[2] if len(item) > 2 else FONT)
    for c in ("C11", "C12", "C17", "C18", "C24", "C26", "C30", "C32", "C37", "C39", "C42", "C44", "C5", "G3"):
        ws[c].fill = PatternFill("solid", fgColor="E2EFDA")  # ячейки, которые читает saturn_tli.py
    ws.column_dimensions["B"].width = 44
    ws.column_dimensions["D"].width = 58
    ws.column_dimensions["F"].width = 44


def write_data(wb, snap, f):
    ws = wb["Данные для расчетов"]
    K, M = snap["bodies"]["Kerbin"], snap["bodies"]["Mun"]
    atm = atmosphere(snap)
    T0 = atm[0][3]
    vals = {
        "C3": G0, "C4": K["gravitational_parameter"] / 1e9, "C5": M["gravitational_parameter"] / 1e9,
        "C6": K["equatorial_radius"] / 1e3, "C7": M["equatorial_radius"] / 1e3, "C8": K["rotational_speed"],
        "C9": "-", "C10": M["sphere_of_influence"] / 1e3, "C11": "-", "C12": atm[0][2], "C13": atm[0][1],
        "C14": T0, "C15": 0.0, "C16": atm[0][4], "C17": M["orbit_semi_major_axis"] / 1e3, "C18": 0.0,
    }
    labels = {
        "A4": ("Гравитационный параметр Кербина", "μК, км^3/с^2"), "A5": ("Гравитационный параметр Муны", "μМ, км^3/с^2"),
        "A6": ("Радиус Кербина", "RК, км"), "A7": ("Радиус Муны", "RМ, км"), "A8": ("Угловая скорость Кербина", "ω, рад/с"),
        "A9": ("2-я зональная гармоника (в KSP нет)", "J2, -"), "A10": ("Радиус сферы действия Муны", "Rsoi, км"),
        "A11": ("Гравитационный параметр Солнца (не нужен)", "μС"),
        "A12": ("Плотность атмосферы Кербина у поверхности", "ρ0, кг/м^3"),
        "A13": ("Давление атмосферы Кербина у поверхности", "P0, Па"), "A14": ("Температура у поверхности", "Т0, К"),
        "A15": ("Температурный градиент (не используется: атмосфера по таблице)", "L, К/м"),
        "A16": ("Скорость звука у поверхности", "a0, м/с"), "A17": ("Радиус орбиты Муны", "D, км"),
        "A18": ("Высота тропопаузы (не используется: атмосфера по таблице)", "Hтр, м"),
    }
    for a, (lab, unit) in labels.items():
        ws[a].value = lab
        ws["B" + a[1:]].value = unit
    for a, v in vals.items():
        ws[a].value = v
    put(ws, "A20", "Центральное тело", BOLD)
    put(ws, "C20", "Кербин")
    put(ws, "A21", "Спутник", BOLD)
    put(ws, "C21", "Муна")
    put(ws, "A22", "Источник констант: kRPC, CelestialBody (vessel_start.json)")
    # площадка и миссия
    pad = {
        "F3": ("KSC, стартовый стол", "Космический центр Кербина"),
        "F4": ("0°5′50″ ю. ш.", "−0,0972°"),
        "F5": ("74°33′27″ з. д.", "−74,5576°"),
        "F6": (92, "высота центра масс ракеты на столе (telemetry.csv)"),
        "F7": (round(f["ut_liftoff"], 2), "UT отрыва от стола (время игры), с"),
        "F8": (None, "в KSP календаря нет - время задаётся UT игры"),
        "F9": ("-", ""),
        "F10": (LAUNCH_AZ, "автопилот: LAUNCH_AZ (Муна в плоскости экватора)"),
        "F11": (PARKING_ALT_KM, "автопилот: PARKING_ALT"),
        "F12": (round(f["t_kick"], 1), "telemetry.csv: тангаж ушёл от вертикали на 0,5°"),
        "F13": (round(f["t_tli"], 1), "events.csv: включение S-IVB на TLI"),
        "F14": (T_FLY_H, "апоцентр после TLI как в полёте (13 084 км); в полёте Муна поймана на 2-м витке"),
        "F15": (LUNAR_ALT_KM, "автопилот: LUNAR_ALT"),
    }
    names = {"E7": "UT старта, с", "E8": "Время старта UTC", "E9": "Юлианская дата"}
    for a, t in names.items():
        ws[a].value = t
    for a, (v, note) in pad.items():
        ws[a].value = v
        ws["G" + a[1:]].value = note
    ws["F7"].number_format = "0.00"
    # габариты: только мидели (S-IC - характерная площадь сопротивления)
    sec = [("S-IC (1-я ступень)", 5.0, 5.0, "Цилиндр"), ("S-II (2-я ступень)", 5.0, 5.0, "Цилиндр"),
           ("Переходник S-II/S-IVB", 5.0, 3.75, "Конус"), ("S-IVB (3-я ступень)", 3.75, 3.75, "Цилиндр"),
           ("SLA (обтекатель LM)", 3.75, 3.75, "Цилиндр"), ("SM (SM-25)", 2.5, 2.5, "Цилиндр"),
           ("CM (Mk1-3)", 2.5, 1.25, "Конус"), ("Защитный кожух CM", 1.25, 1.25, "Цилиндр"), ("LES (башня САС)", 1.25, 0.2, "Конус")]
    for k, (name, d1, d2, form) in enumerate(sec):
        r = 3 + k
        for c, v in zip("IJKLMNO", (k + 1, name, "-", d1, d2, form, "-")):
            ws[f"{c}{r}"].value = v
        ws[f"P{r}"].value = "-"
        ws[f"Q{r}"].value = f"=(PI()*L{r}^2)/4"
        ws[f"R{r}"].value = f"=(PI()*M{r}^2)/4" if d1 != d2 else "-"
    # Cx(M)
    for r in range(15, 40):
        ws[f"I{r}"].value = ws[f"J{r}"].value = None
    ws["I13"].value = "Сопротивление: Cx(M), отнесён к миделю S-IC 5 м; по силе сопротивления из telemetry.csv (медиана по интервалам M)"
    for k, (m, cx) in enumerate(f["cx"]):
        ws[f"I{15 + k}"].value, ws[f"J{15 + k}"].value = m, cx
        for c in "IJ":
            ws[f"{c}{15 + k}"].font, ws[f"{c}{15 + k}"].border = FONT, BOX
    # атмосфера Кербина
    put(ws, "T1", "Атмосфера Кербина (kRPC: pressure_at, density_at; T = p/(ρR), a = √(γRT))", BOLD)
    for c, h in zip("TUVWX", ("h, км", "p, Па", "ρ, кг/м³", "T, К", "a, м/с")):
        put(ws, f"{c}2", h, BOLD).border = BOX
        ws[f"{c}2"].fill = HEAD
        ws[f"{c}2"].alignment = Alignment(horizontal="center")
    for k, row in enumerate(atm):
        for c, v, fmt in zip("TUVWX", row, ("0", "0.000", "0.000000E+00", "0.00", "0.00")):
            put(ws, f"{c}{3 + k}", v, fmt=fmt).border = BOX
    for c, w in zip("TUVWX", (8, 12, 14, 9, 9)):
        ws.column_dimensions[c].width = w


def main(log=None):
    log = log or latest_log()
    snap = json.load(open(os.path.join(log, "vessel_start.json"), encoding="utf-8"))
    f = flight_facts(log)
    st = stages(snap)
    wb = load_workbook(SRC)
    for name in list(wb.sheetnames):
        if name not in ("ТТХ", "Данные для расчетов"):
            del wb[name]
    write_ttx(wb, snap, st, f)
    write_data(wb, snap, f)
    wb.save(DST)
    print(f"лог: {os.path.relpath(log, ROOT)}")
    print(f"масса при отрыве {f['m_liftoff'] / 1e3:.3f} т (на фиксаторах {f['t_hold']:.1f} с), "
          f"полезная нагрузка {st['payload'] / 1e3:.3f} т, начало разворота T+{f['t_kick']:.1f} с, TLI T+{f['t_tli']:.1f} с")
    print("Cx(M):", ", ".join(f"{m:g}: {c:.3f}" for m, c in f["cx"]))
    print("записано:", os.path.relpath(DST, ROOT))


if __name__ == "__main__":
    main(*sys.argv[1:2])
