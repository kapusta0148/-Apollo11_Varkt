"""Saturn V: выведение на опорную орбиту, TLI и перелёт к Луне.

    python saturn_tli.py + книга.xlsx = [результат.xlsx]

Все исходные данные читаются из листов «ТТХ» и «Данные для расчетов». Скрипт записывает листы
«Траектория» (пошаговое интегрирование формулами Excel) и «Расчет TLI» (формулы) и подбирает то, что
формулами не решается: программу тангажа, длительности включений S-IVB и точку входа в сферу действия Луны.
Для подбора в Python повторена та же разностная схема, что записана в формулах листа «Траектория».

Модель: плоское движение материальной точки в плоскости орбиты, вращающаяся Земля, атмосфера с
сопротивлением, перелёт к Луне - метод сопряжённых конических сечений.
"""



import re
import sys
from bisect import bisect_right
from math import asin, acos, atan2, cos, sin, sinh, acosh, sqrt, pi, radians, degrees, hypot, exp, log, ceil

from openpyxl import load_workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter as col
from scipy.optimize import brentq, fsolve, minimize_scalar

TTX, DAT, CALC, TRAJ = "ТТХ", "Данные для расчетов", "Расчет TLI", "Траектория"
T, DT, TR, CL = (f"'{n}'!" for n in (TTX, DAT, TRAJ, CALC))
# ячейки листа «Данные для расчетов»
C = dict(g0="C3", mu="C4", mu_m="C5", Re="C6", Rm="C7", Rsoi="C10", rho0="C12", P0="C13", T0="C14", L="C15", a0="C16",
         D="C17", Htr="C18", h_pad="F6", az="F10", h_po="F11", t_kick="F12", t_tli="F13", t_fly="F14", h_per="F15")
CD_ROWS = (15, 23)  # таблица Cx(M): столбцы I (M) и J (Cx); последняя строка уточняется по книге
X = {k: DT + "$" + v[0] + "$" + v[1:] for k, v in C.items()}  # ссылки для формул
CDM, CDC = (f"{DT}${c}${CD_ROWS[0]}:${c}${CD_ROWS[1]}" for c in "IJ")
# Таблица атмосферы (необязательная): столбцы T..X листа «Данные для расчетов» со строки 3 - h (км), p (Па),
# ρ (кг/м³), T (К), скорость звука (м/с). Если она есть (книга для KSP: атмосфера Кербина из игры), давление,
# плотность, температура и скорость звука берутся линейной интерполяцией по ней, а не по формуле с градиентом.
ATM_COLS, ATM_ROW0 = ("T", "U", "V", "W", "X"), 3
ATM = None  # диапазоны столбцов таблицы для формул (заполняет read_inputs)
NAMES = None  # (центральное тело, спутник) из ячеек C20, C21 - для KSP-книги: («Кербин», «Муна»)
STEP = 1.0  # номинальный шаг интегрирования на участках S-IC и S-II, с
N_SIVB, N_TLI = 50, 150  # число шагов на включениях S-IVB
FONT, HEAD, YELLOW = Font(name="Arial", size=10), PatternFill("solid", fgColor="D9E1F2"), PatternFill("solid", fgColor="FFFF00")
THIN = Side(style="thin")
# ширины столбцов листа «Траектория» (остальные - 13) и листа «Расчет TLI»
TRAJ_W = dict(A=30, I=22.2, L=17.8, M=22.3, N=18, P=17.5, R=17.5, S=25.8, U=21.3, W=24.3, X=31.8, Y=16.2, Z=16.7, AA=16.7, AB=13.5, AC=35.7, AE=17, AF=17.8)
CALC_W = dict(A=48, B=14, C=11, D=46, E=3, F=48, G=16, H=14, I=14, J=14, K=14, L=16, M=18, N=18, O=3, P=52, Q=14, R=11, S=54)


def num(v):
    """'7,292115*10^-5' -> 7.292115e-05"""
    return float(str(v).replace(",", ".").replace("*10^", "e")) if isinstance(v, str) else float(v)


def table_rows(ws, column, first):
    """Последняя заполненная строка таблицы в столбце column, начиная со строки first."""
    r = first
    while ws[f"{column}{r + 1}"].value is not None:
        r += 1
    return r


def read_inputs(wb):
    global CD_ROWS, CDM, CDC, ATM, NAMES
    t, d = wb[TTX], wb[DAT]
    p = {}
    CD_ROWS = (CD_ROWS[0], table_rows(d, "I", CD_ROWS[0]))
    CDM, CDC = (f"{DT}${c}${CD_ROWS[0]}:${c}${CD_ROWS[1]}" for c in "IJ")
    p["ksp"] = isinstance(d[f"{ATM_COLS[0]}{ATM_ROW0}"].value, (int, float))
    if p["ksp"]:
        last = table_rows(d, ATM_COLS[0], ATM_ROW0)
        ATM = [f"{DT}${c}${ATM_ROW0}:${c}${last}" for c in ATM_COLS]
        tab = [[num(d[f"{c}{r}"].value) for r in range(ATM_ROW0, last + 1)] for c in ATM_COLS]
        p["atm"] = dict(h=[v * 1e3 for v in tab[0]], P=tab[1], rho=tab[2], T=tab[3], a=tab[4])
    else:
        ATM = None
    NAMES = (d["C20"].value, d["C21"].value) if d["C20"].value else None
    for k, a in C.items():
        assert d[a].value is not None, f"нет исходного значения в «{DAT}»!{a} ({k})"
        p[k] = num(d[a].value)
    deg, mnt, sec = map(float, re.findall(r"\d+", d["F4"].value)[:3])
    p.update(lat=radians(deg + mnt / 60 + sec / 3600), w=num(d["C8"].value), S=pi * num(d["L3"].value) ** 2 / 4,
             cd_m=[num(d[f"I{r}"].value) for r in range(CD_ROWS[0], CD_ROWS[1] + 1)],
             cd=[num(d[f"J{r}"].value) for r in range(CD_ROWS[0], CD_ROWS[1] + 1)],
             dry=[num(t[c].value) * 1e3 for c in ("C12", "C24", "C37")],
             fuel=[num(t[c].value) * 1e3 for c in ("C11", "C26", "C39")],
             F_sl=num(t["C17"].value) * 1e3, F=[num(t[c].value) * 1e3 for c in ("C18", "C30", "C42")],  # кгс
             isp=[num(t["G3"].value) * num(t["C18"].value) / num(t["C17"].value), num(t["C32"].value), num(t["C44"].value)])
    for k in ("mu", "mu_m"):
        p[k] *= 1e9
    for k in ("Re", "Rm", "Rsoi"):
        p[k] *= 1e3
    p["payload"] = num(t["C5"].value) * 1e3 - sum(p["dry"])
    p["mdot"] = [p["F"][i] / p["isp"][i] for i in range(3)]
    p["tb"] = [p["fuel"][i] / p["mdot"][i] for i in range(3)]
    p["m0"] = sum(p["dry"]) + sum(p["fuel"]) + p["payload"]
    p["wp"] = p["w"] * cos(acos(cos(p["lat"]) * sin(radians(p["az"]))))  # вращение атмосферы в плоскости орбиты
    p["Rg"] = p["P0"] / (p["rho0"] * p["T0"])
    p["r_po"] = p["Re"] + p["h_po"] * 1e3
    return p


def phases(p, par):
    """Участки полёта: имя, ступень, закон управления, длительность, число шагов."""
    return [("S-IC, вертикальный участок", 0, "vert", p["t_kick"], ceil(p["t_kick"] / STEP)),
            ("S-IC, гравитационный разворот", 0, "grav", p["tb"][0] - p["t_kick"], ceil((p["tb"][0] - p["t_kick"]) / STEP)),
            ("S-II", 1, "lin", p["tb"][1], ceil(p["tb"][1] / STEP)),
            ("S-IVB, 1-е включение", 2, "lin", par.get("t3"), N_SIVB),
            ("S-IVB, 2-е включение (TLI)", 2, "pro", par.get("t5"), N_TLI)]



def atm_table(a, h):
    """T, p, ρ, a по таблице атмосферы: высота ограничивается диапазоном таблицы, интерполяция линейная
    (как ПОИСКПОЗ(...;1) + ИНДЕКС на листе «Траектория»)."""
    hs = a["h"]
    hc = min(max(h, hs[0]), hs[-1])
    k = min(bisect_right(hs, hc), len(hs) - 1)
    w = (hc - hs[k - 1]) / (hs[k] - hs[k - 1])
    return tuple(a[c][k - 1] + w * (a[c][k] - a[c][k - 1]) for c in ("T", "P", "rho", "a"))


def derive(p, s, st, mode, par, t_ref):
    """По состоянию (столбцы B..G) считает остальные столбцы строки."""
    t, r, phi, vr, vt, m = (s[c] for c in "BCDEFG")
    h = r - p["Re"]
    if p["ksp"]:  # таблица атмосферы (Кербин): линейная интерполяция, выше таблицы - вакуум
        Tk, P, rho, snd = atm_table(p["atm"], h)
    else:
        # shortcut: выше тропопаузы изотермическая атмосфера; уточнять (ГОСТ 4401-81), если важны q и нагрев выше 30 км
        Tk = p["T0"] + p["L"] * min(h, p["Htr"])
        P = p["P0"] * (Tk / p["T0"]) ** (-p["g0"] / (p["L"] * p["Rg"])) * exp(-p["g0"] * max(h - p["Htr"], 0) / (p["Rg"] * Tk))
        rho, snd = P / (p["Rg"] * Tk), p["a0"] * sqrt(Tk / p["T0"])
    ut = vt - p["wp"] * r
    u = hypot(vr, ut)
    k = bisect_right(p["cd_m"], u / snd)  # номер интервала таблицы Cx(M), как ПОИСКПОЗ(...;1)
    cd = p["cd"][k - 1] + (u / snd - p["cd_m"][k - 1]) * (p["cd"][k] - p["cd"][k - 1]) / (p["cd_m"][k] - p["cd_m"][k - 1])
    q = rho * u * u / 2
    drag = q * cd * p["S"]
    F = (p["F"][st] - (p["F"][0] - p["F_sl"]) * P / p["P0"] * (st == 0)) * p["g0"]
    if mode == "vert":
        th = pi / 2
    elif mode == "grav":  # гравитационный разворот: тяга по воздушной скорости
        th = atan2(vr, ut)
    elif mode == "lin":  # тангаж к местному горизонту - линейная функция времени от включения S-II
        th = radians(par["a"] + par["b"] * (t - p["tb"][0]))
    else:  # "pro": тяга по инерциальной скорости
        th = atan2(vr, vt)
    g = p["mu"] / r**2
    s.update(H=h / 1e3, I=Tk, J=P, K=rho, L=snd, M=ut, N=u, O=u / snd, P=k, Q=cd, R=q, S=drag, T=F, U=th, V=g,
             W=(F * sin(th) - drag * vr / max(u, 1e-9)) / m - g + vt**2 / r,
             X=(F * cos(th) - drag * ut / max(u, 1e-9)) / m - vr * vt / r,
             AB=hypot(vr, vt), AC=degrees(atan2(vr, vt)), AD=degrees(th), AE=F / (m * p["g0"]),
             AF=p["Re"] * (phi - p["wp"] * (t - t_ref)) / 1e3)
    # правые части: r, phi, vr, vt, dV характеристическая, гравитационные потери, аэродинамические потери
    s["f"] = (vr, vt / r, s["W"], s["X"], F / m, g * (1 if u < 1e-9 else vr / u), drag / m)
    return s


def fly(p, par, s, phs, t_ref=0.0):
    """Интегрирует участки phs от строки-состояния s. Возвращает [(участок, строки)]."""
    out = []
    for name, st, mode, dur, n in phs:
        rows = [derive(p, s, st, mode, par, t_ref)]
        dt = dur / n
        for i in range(n):
            a, b = rows[-1], rows[-2] if i else None
            # Адамс-Бэшфорт 2-го порядка; первый шаг участка - Эйлер (на стыке участков ускорение разрывно)
            y = [a[c] + dt * (1.5 * fa - 0.5 * fb if b else fa) for c, fa, fb in zip(STATE, a["f"], b["f"] if b else a["f"])]
            s = dict(zip(STATE, y), B=a["B"] + dt, G=a["G"] - p["mdot"][st] * dt)
            rows.append(derive(p, s, st, mode, par, t_ref))
        out.append(((name, st, mode, dur, n), rows))
        s = {c: rows[-1][c] for c in ("B", "G", "N") + STATE}
    return out


STATE = ("C", "D", "E", "F", "Y", "Z", "AA")  # столбцы, интегрируемые по правым частям


def ascent(p, par, stage1=None):
    """Старт -> отсечка S-IVB на опорной орбите."""
    ph = phases(p, par)
    if stage1 is None:
        r0 = p["Re"] + p["h_pad"]
        s = dict(B=0.0, C=r0, D=0.0, E=0.0, F=p["wp"] * r0, G=p["m0"], Y=0.0, Z=0.0, AA=0.0)
        stage1 = fly(p, par, s, ph[:1])
        s = dict(stage1[0][1][-1])  # поворот вектора воздушной скорости на угол kick
        s["E"], s["F"] = s["N"] * cos(radians(par["kick"])), p["wp"] * s["C"] + s["N"] * sin(radians(par["kick"]))
        stage1 += fly(p, par, s, ph[1:2])
    s = dict(stage1[-1][1][-1])
    s["G"] -= p["dry"][0]
    s2 = fly(p, par, s, ph[2:3])
    s = dict(s2[-1][1][-1])
    s["G"] -= p["dry"][1]
    return stage1 + s2 + fly(p, par, s, ph[3:4])


def solve_ascent(p):
    """Подбор программы тангажа: круговая орбита h_po при минимальном расходе топлива S-IVB."""
    vc = sqrt(p["mu"] / p["r_po"])
    best = {}

    def cost(kick):
        par = dict(kick=kick)
        stage1 = ascent(p, dict(par, a=0, b=0, t3=1))[:2]

        def res(x):
            s = ascent(p, dict(par, a=x[0], b=x[1], t3=x[2]), stage1)[-1][1][-1]
            return [(s["C"] - p["r_po"]) / 1e3, s["E"], s["F"] - vc]

        for x0 in guesses(stage1):
            x, _, ok, _ = fsolve(res, x0, full_output=True)
            if ok == 1 and max(abs(v) for v in res(x)) <= 0.1 and 0 < x[2] <= p["tb"][2]:
                best[kick] = dict(par, a=x[0], b=x[1], t3=x[2])
                return x[2]
        return 1e9

    def guesses(stage1):
        yield [25.0, -25 / 450, 150.0]  # подобрано для Saturn V
        # общее начальное приближение: тангаж = угол траектории в конце S-IC, к отсечке S-IVB - ноль
        th0 = stage1[-1][1][-1]["AC"]
        for f in (0.5, 0.25, 0.75):
            t3 = f * p["tb"][2]
            yield [th0, -th0 / (p["tb"][1] + t3), t3]

    if not p["ksp"]:
        # начальный импульс разворота задаётся на малой скорости, поэтому рабочий диапазон угла узкий
        bounds = (0.2, 0.36)
    else:
        # другая ракета: рабочий диапазон угла ищется перебором, затем уточняется
        grid = [0.05 * 1.25 ** k for k in range(20)]
        ok = [k for k in grid if cost(k) < 1e9]
        assert ok, "программа тангажа не сошлась ни при одном начальном угле разворота"
        k0 = min(ok, key=cost)
        bounds = (k0 / 1.25, k0 * 1.25)
    kick = minimize_scalar(cost, bounds=bounds, method="bounded", options={"xatol": 2e-3}).x
    assert cost(kick) < 1e9, "программа тангажа не сошлась"
    return best[kick]


def conic(p, r0, v0, fpa0, lam):
    """Сопряжённые конические сечения (Bate, Mueller, White, гл. 7). Возвращает словарь величин, СИ."""
    mu, mum, D, Rs = p["mu"], p["mu_m"], p["D"] * 1e3, p["Rsoi"]
    E, h = v0**2 / 2 - mu / r0, r0 * v0 * cos(fpa0)
    r1 = sqrt(D**2 + Rs**2 - 2 * D * Rs * cos(lam))
    v1 = sqrt(2 * (E + mu / r1))
    fpa1 = acos(h / (r1 * v1))
    gam1 = asin(Rs / r1 * sin(lam))
    prm, a = h**2 / mu, -mu / (2 * E)
    e = sqrt(1 - prm / a)
    assert e < 1, "переходная орбита не эллипс"

    def t_peri(r, out):  # время от перигея, эллипс
        nu = acos((prm - r) / (e * r)) * (1 if out else -1)
        Ea = 2 * atan2(sqrt(1 - e) * sin(nu / 2), sqrt(1 + e) * cos(nu / 2))
        return sqrt(a**3 / mu) * (Ea - e * sin(Ea)), nu

    (ta, nu0), (tb, nu1) = t_peri(r0, fpa0 >= 0), t_peri(r1, True)
    vm = sqrt((mu + mum) / D)
    v2 = sqrt(v1**2 + vm**2 - 2 * v1 * vm * cos(fpa1 - gam1))
    eps2 = asin(vm / v2 * cos(lam) - v1 / v2 * cos(lam + gam1 - fpa1))
    E2, h2 = v2**2 / 2 - mum / Rs, Rs * v2 * abs(sin(eps2))
    e2 = sqrt(1 + 2 * E2 * h2**2 / mum**2)
    rp = h2**2 / mum / (1 + e2)
    a2 = mum / (2 * E2)  # > 0, гипербола
    t_soi = sqrt(a2**3 / mum) * (e2 * sinh(acosh((1 + Rs / a2) / e2)) - acosh((1 + Rs / a2) / e2))
    return dict(rp=rp, t_all=tb - ta + t_soi, eps2=eps2)


def solve_tli(p, par, s):
    """Длительность TLI и точка входа в сферу действия Луны под заданные периселений и время перелёта."""
    s = dict(s, B=p["t_tli"], D=0.0)

    def tli(t5):
        return fly(p, par, dict(s), phases(p, dict(par, t5=t5))[4:], p["t_tli"])

    def res(x):
        y = tli(x[0])[0][1][-1]
        c = conic(p, y["C"], y["AB"], radians(y["AC"]), radians(x[1]))
        return [(c["rp"] - p["Rm"] - p["h_per"] * 1e3) / 1e6, (c["t_all"] - p["t_fly"] * 3600) / 3600]

    if not p["ksp"]:
        # корень с eps2 < 0: облёт Луны против её вращения, как у Apollo
        x, _, ok, msg = fsolve(res, [305.0, 45.0], full_output=True)
        assert ok == 1 and max(abs(v) for v in res(x)) < 1e-3, "TLI не сошлось: " + msg
    else:
        # Нужен корень с ε2 < 0: облёт против вращения Муны, орбита у Муны ретроградная - как в полёте KSP.
        # fsolve по двум переменным здесь уходит из области определения, поэтому подбор вложенный:
        # для длительности t5 - угол λ1 на ветви ε2 < 0 под высоту периселения, затем t5 под время перелёта.
        r0, D = p["r_po"], p["D"] * 1e3
        dv = sqrt(p["mu"] / r0) * (sqrt(2 * D / (r0 + D)) - 1)  # гомановский импульс - для диапазона t5
        t0 = s["G"] / p["mdot"][2] * (1 - exp(-dv / (p["isp"][2] * p["g0"])))

        def lam_for(t5):
            y = tli(t5)[0][1][-1]
            c = lambda lam: conic(p, y["C"], y["AB"], radians(y["AC"]), radians(lam))
            f = lambda lam: c(lam)["rp"] - p["Rm"] - p["h_per"] * 1e3
            grid = []
            for k in range(1, 179):
                try:
                    if c(k * 0.5)["eps2"] < 0:
                        grid.append(k * 0.5)
                except (ValueError, AssertionError):
                    pass
            for a, b in zip(grid, grid[1:]):
                if b - a < 0.6 and f(a) * f(b) < 0:
                    return brentq(f, a, b, xtol=1e-10)
            raise AssertionError(f"TLI: при t5 = {t5:.1f} с нет пролёта с ε2 < 0 на высоте периселения")

        def t_err(t5):
            y = tli(t5)[0][1][-1]
            return conic(p, y["C"], y["AB"], radians(y["AC"]), radians(lam_for(t5)))["t_all"] - p["t_fly"] * 3600

        pts = []
        for k in range(50):  # перебор длительности от гомановской вверх: время перелёта убывает с ростом t5
            t5 = t0 * (0.95 + 0.01 * k)
            try:
                pts.append((t5, t_err(t5)))
            except AssertionError:
                continue
            if len(pts) > 1 and pts[-2][1] * pts[-1][1] < 0:
                break
        else:
            raise AssertionError("TLI: время перелёта вне диапазона - проверьте «Данные для расчетов»!F14")
        t5 = brentq(t_err, pts[-2][0], pts[-1][0], xtol=1e-9)
        x = (t5, lam_for(t5))
    return dict(par, t5=x[0], lam=x[1]), tli(x[0])


# --- запись в Excel ---

def atm_formulas(i):
    """Столбцы I..L листа «Траектория» по таблице атмосферы: высота ограничивается диапазоном таблицы,
    номер интервала - ПОИСКПОЗ(...;1) (не дальше предпоследней строки), интерполяция линейная."""
    h, n = ATM[0], f"ROWS({ATM[0]})"
    hc = f"MIN(MAX(H{i},INDEX({h},1)),INDEX({h},{n}))"
    k = f"MIN(MATCH({hc},{h},1),{n}-1)"
    lin = lambda c: (f"=INDEX({c},{k})+({hc}-INDEX({h},{k}))*(INDEX({c},{k}+1)-INDEX({c},{k}))"
                     f"/(INDEX({h},{k}+1)-INDEX({h},{k}))")
    return dict(I=lin(ATM[3]), J=lin(ATM[1]), K=lin(ATM[2]), L=lin(ATM[4]))


def write_traj(wb, flight, K):
    """Лист «Траектория»: все ячейки, кроме названий участков, - формулы. Возвращает {участок: (первая, последняя строка)}."""
    ws = wb.create_sheet(TRAJ)
    ws.append(["Участок", "t, с", "r, м", "φ, рад", "Vr, м/с", "Vt, м/с", "m, кг", "h, км", "T воздуха, К", "p, Па", "ρ, кг/м³",
               "Скорость звука, м/с", "Vt отн. воздуха, м/с", "V отн. воздуха, м/с", "Число M", "Интервал таблицы Cx", "Cx",
               "Скоростной напор q, Па", "Сила сопротивления, Н", "Тяга, Н", "Тангаж тяги к горизонту, рад", "g, м/с²",
               "Ускорение радиальное, м/с²", "Ускорение трансверсальное, м/с²", "ΔV характ., м/с", "Грав. потери, м/с",
               "Аэрод. потери, м/с", "V инерц., м/с", "Угол наклона траектории (инерц.), град", "Тангаж, град",
               "Перегрузка от тяги", "Дальность, км"])
    rate = dict(C="E{0}", D="F{0}/C{0}", E="W{0}", F="X{0}", Y="T{0}/G{0}", Z="V{0}*IF(N{0}<1E-9,1,E{0}/N{0})", AA="S{0}/G{0}")
    rows, i, prev_st = {}, 1, 0
    for k, ((name, st, mode, _, n), _) in enumerate(flight):
        dt, j = K["dt"][k], i  # j - последняя строка предыдущего участка
        for step in range(n + 1):
            i += 1
            f = {"A": name}
            if k == 0 and step == 0:  # начальные условия
                f.update(B="=0", C=f"={X['Re']}*1000+{X['h_pad']}", D="=0", E="=0", F=f"={K['wp']}*C{i}", G=f"={K['m0']}*1000", Y="=0", Z="=0", AA="=0")
            elif step == 0:  # стык участков
                f.update({c: f"={c}{j}" for c in "BCDEFGYZ"}, AA=f"=AA{j}")
                if mode == "grav":  # поворот вектора воздушной скорости на начальный угол разворота
                    f.update(E=f"=N{j}*COS(RADIANS({K['kick']}))", F=f"={K['wp']}*C{j}+N{j}*SIN(RADIANS({K['kick']}))")
                if st != prev_st:  # отделение отработавшей ступени
                    f["G"] = f"=G{j}-{K['dry'][prev_st]}*1000"
                if mode == "pro":  # пассивный полёт по опорной орбите не интегрируется
                    f.update(B=f"={X['t_tli']}", D="=0")
            else:  # шаг интегрирования: Адамс-Бэшфорт 2-го порядка, первый шаг участка - Эйлер
                f.update(B=f"=B{i - 1}+{dt}", G=f"=G{i - 1}-{K['mdot'][st]}*1000*{dt}")
                for c, r in rate.items():
                    f[c] = f"={c}{i - 1}+{dt}*" + (r.format(i - 1) if step == 1 else f"(1.5*{r.format(i - 1)}-0.5*{r.format(i - 2)})")
            thrust = f"{K['F'][st]}*1000*{X['g0']}" if st else f"({K['F'][0]}-({K['F'][0]}-{T}$C$17)*J{i}/{X['P0']})*1000*{X['g0']}"
            pitch = {"vert": "=PI()/2", "grav": f"=ATAN2(M{i},E{i})", "pro": f"=ATAN2(F{i},E{i})",
                     "lin": f"=RADIANS({K['pa']}+{K['pb']}*(B{i}-{K['tb'][0]}))"}[mode]
            f.update(
                H=f"=(C{i}-{X['Re']}*1000)/1000",
                **(atm_formulas(i) if ATM else dict(
                    I=f"={X['T0']}+{X['L']}*MIN(H{i}*1000,{X['Htr']})",
                    J=f"={X['P0']}*(I{i}/{X['T0']})^(-{X['g0']}/({X['L']}*{K['Rg']}))*EXP(-{X['g0']}*MAX(H{i}*1000-{X['Htr']},0)/({K['Rg']}*I{i}))",
                    K=f"=J{i}/({K['Rg']}*I{i})",
                    L=f"={X['a0']}*SQRT(I{i}/{X['T0']})")),
                M=f"=F{i}-{K['wp']}*C{i}",
                N=f"=SQRT(E{i}^2+M{i}^2)",
                O=f"=N{i}/L{i}",
                P=f"=MATCH(O{i},{CDM},1)",
                Q=f"=INDEX({CDC},P{i})+(O{i}-INDEX({CDM},P{i}))*(INDEX({CDC},P{i}+1)-INDEX({CDC},P{i}))/(INDEX({CDM},P{i}+1)-INDEX({CDM},P{i}))",
                R=f"=K{i}*N{i}^2/2",
                S=f"=R{i}*Q{i}*{K['S']}",
                T="=" + thrust, U=pitch,
                V=f"={X['mu']}*1E9/C{i}^2",
                W=f"=(T{i}*SIN(U{i})-S{i}*E{i}/MAX(N{i},1E-9))/G{i}-V{i}+F{i}^2/C{i}",
                X=f"=(T{i}*COS(U{i})-S{i}*M{i}/MAX(N{i},1E-9))/G{i}-E{i}*F{i}/C{i}",
                AB=f"=SQRT(E{i}^2+F{i}^2)", AC=f"=DEGREES(ATAN2(F{i},E{i}))", AD=f"=DEGREES(U{i})",
                AE=f"=T{i}/(G{i}*{X['g0']})",
                AF=f"={X['Re']}*(D{i}-{K['wp']}*" + (f"(B{i}-{X['t_tli']}))" if mode == "pro" else f"B{i})"))
            for c, v in f.items():
                ws[f"{c}{i}"] = v
        rows[name], prev_st = (j + 1, i), st
    fmt = dict(B="0.00", C="0", D="0.00000", G="0", H="0.00", J="0.0", K="0.0000E+00", P="0", Q="0.000", R="0", S="0", T="0",
               U="0.0000", V="0.000", W="0.000", X="0.000", AE="0.00")
    for column in ws.iter_cols(min_row=2):
        for c in column:
            c.font, c.number_format = FONT, fmt.get(c.column_letter, "0.0")
    for c in ws[1]:
        c.font, c.fill, c.alignment = Font(name="Arial", size=16, bold=True), HEAD, Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[c.column_letter].width = TRAJ_W.get(c.column_letter, 13)
    ws.row_dimensions[1].height = 54
    ws.freeze_panes = "C2"
    return rows


def write_calc(wb, p, par, flight):
    """Лист «Расчет TLI»: блоки в рамках, как на листе исходных данных. Возвращает (адреса ячеек, строки участков)."""
    ws = wb.create_sheet(CALC)
    R = {}
    LEFT, MID, RIGHT = 1, 6, 16  # левые столбцы трёх полос блоков: A:D, F:N, P:S
    WIDTH = {LEFT: 4, MID: 9, RIGHT: 4}
    nxt = {LEFT: 3, MID: 3, RIGHT: 3}  # следующая свободная строка в каждой полосе
    top = {}

    def line(left, cells, fmt=None, fill=None, align="right", kind="body"):
        """Строка блока. cells: значения или (значение, число объединяемых столбцов)."""
        r, c = nxt[left], left
        for item in cells:
            v, span = item if isinstance(item, tuple) else (item, 1)
            cell = ws.cell(r, c, v)
            number = isinstance(v, (int, float)) or str(v).startswith("=")
            cell.font = FONT if kind == "body" else Font(name="Arial", size=12 if kind == "title" else 10, bold=kind == "title")
            cell.alignment = Alignment(horizontal="center" if kind != "body" else align if number else "left", vertical="center",
                                       indent=int(kind == "body" and not number))  # отступ отделяет текст от рамки и единицу от числа
            if kind == "title":
                cell.fill = HEAD
            if number and kind == "body":
                cell.number_format = fmt or "General"
                if fill:
                    cell.fill = fill
            if span > 1:
                ws.merge_cells(start_row=r, start_column=c, end_row=r, end_column=c + span - 1)
            c += span
        for k in range(left, left + WIDTH[left]):  # линии сверху и снизу у заголовков, как на листе исходных данных
            if kind != "body":
                ws.cell(r, k).border = Border(top=THIN, bottom=THIN)
        nxt[left] = r + 1
        return r

    def block(left, title, *heads):
        nxt[left] += left in top  # пустая строка между блоками одной полосы
        top[left] = nxt[left]
        line(left, [(title, WIDTH[left])], kind="title")
        line(left, heads, kind="head")

    def close(left):
        """Внешняя рамка блока."""
        c0, c1 = left, left + WIDTH[left] - 1
        for r in range(top[left], nxt[left]):
            for c in range(c0, c1 + 1):
                b = ws.cell(r, c).border
                ws.cell(r, c).border = Border(left=THIN if c == c0 else None, right=THIN if c == c1 else None,
                                              top=THIN if r == top[left] else b.top, bottom=THIN if r == nxt[left] - 1 else b.bottom)

    PARAM = lambda left: ("Параметр", "Значение", "Ед.", ("Пояснение", WIDTH[left] - 3))

    def put(left, key, label, val, unit="", note="", fmt="0.00", fill=None):
        r = line(left, [label, val, unit, (note, WIDTH[left] - 3)], fmt, fill)
        R[key] = f"${col(left + 1)}${r}"

    def put3(key, label, f, unit, note="", fmt="0.00"):
        r = line(MID, [label, *f, unit, (note, 4)], fmt, align="center")
        R[key] = [f"${col(MID + 1 + i)}${r}" for i in range(3)]

    m = lambda k, r: f"{col(MID + k)}{r}"  # ячейка средней полосы: k-й столбец от её левого края
    tr = lambda column, row, k="": f"={TR}{column}{row}{k}"

    ws.cell(1, 1, "Расчёт полёта Saturn V: старт - опорная орбита - TLI - Луна")
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=RIGHT + WIDTH[RIGHT] - 1)
    ws["A1"].font, ws["A1"].fill, ws["A1"].alignment = Font(name="Arial", size=16, bold=True), HEAD, Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 28

    block(LEFT, "1. Производные исходные параметры", *PARAM(LEFT))
    put(LEFT, "lat", "Широта старта", degrees(p["lat"]), "град", f"число из текста «{DAT}»!F4", "0.0000", YELLOW)
    put(LEFT, "w", "Угловая скорость Земли", p["w"], "рад/с", f"число из текста «{DAT}»!C8", "0.000000E+00", YELLOW)
    put(LEFT, "inc", "Наклонение орбиты", f"=DEGREES(ACOS(COS(RADIANS({R['lat']}))*SIN(RADIANS({X['az']}))))", "град", "cos i = cos φ · sin A", "0.000")
    put(LEFT, "wp", "Угловая скорость атмосферы в плоскости орбиты", f"={R['w']}*COS(RADIANS({R['inc']}))", "рад/с", "ω·cos i", "0.000000E+00")
    put(LEFT, "v_rot", "Скорость от вращения Земли в плоскости орбиты", f"={R['wp']}*{X['Re']}*1000", "м/с", "ω·cos i · R", "0.0")
    put(LEFT, "Rg", "Газовая постоянная воздуха", f"={X['P0']}/({X['rho0']}*{X['T0']})", "Дж/(кг·К)", "p0 / (ρ0·T0)")
    put(LEFT, "S", "Площадь миделя (S-IC)", f"={DT}$Q$3", "м²", "характерная площадь для силы сопротивления")
    put(LEFT, "r_po", "Радиус опорной орбиты", f"={X['Re']}+{X['h_po']}", "км", "радиус Земли + высота орбиты", "0.0")
    put(LEFT, "v_c", "Круговая скорость на опорной орбите", f"=SQRT({X['mu']}/{R['r_po']})*1000", "м/с", "√(μ / r)", "0.0")
    put(LEFT, "T_po", "Период обращения", f"=2*PI()*SQRT({R['r_po']}^3/{X['mu']})/60", "мин", "2π·√(r³ / μ)")
    put(LEFT, "payload", "Полезная нагрузка (КК + ЛМ + IU + адаптер)", f"={T}C5-{T}C12-{T}C24-{T}C37", "т", "сухой вес ракеты минус сухие веса ступеней")
    close(LEFT)

    block(MID, "2. Массы и ступени", "Параметр", "S-IC", "S-II", "S-IVB", "Ед.", ("Пояснение", 4))
    put3("dry", "Сухой вес ступени", [f"={T}C12", f"={T}C24", f"={T}C37"], "т")
    put3("fuel", "Топливо", [f"={T}C11", f"={T}C26", f"={T}C39"], "т")
    put3("F", "Тяга в пустоте", [f"={T}C18", f"={T}C30", f"={T}C42"], "тс")
    put3("isp", "Удельный импульс в пустоте", [f"={T}G3*{T}C18/{T}C17", f"={T}C32", f"={T}C44"], "с",
         "S-IC: Iуд на уровне моря x тяга в пустоте / тяга у земли", "0.0")
    put3("mdot", "Секундный расход", [f"={R['F'][i]}/{R['isp'][i]}" for i in range(3)], "т/с", "тяга / Iуд", "0.0000")
    put3("tb", "Время работы до полной выработки", [f"={R['fuel'][i]}/{R['mdot'][i]}" for i in range(3)], "с", "топливо / расход", "0.0")
    r = nxt[MID]
    put3("m_a", "Масса ракеты в начале работы ступени",
         [f"=SUM({R['dry'][0]}:{R['dry'][2]})+SUM({R['fuel'][0]}:{R['fuel'][2]})+{R['payload']}",
          f"={m(1, r)}-{R['fuel'][0]}-{R['dry'][0]}", f"={m(2, r)}-{R['fuel'][1]}-{R['dry'][1]}"], "т")
    put3("m_b", "Масса в конце (полная выработка)", [f"={R['m_a'][i]}-{R['fuel'][i]}" for i in range(3)], "т")
    put3("tw", "Тяговооружённость в начале работы",
         [f"={T}C17/{R['m_a'][0]}", f"={R['F'][1]}/{R['m_a'][1]}", f"={R['F'][2]}/{R['m_a'][2]}"], "-", "S-IC: тяга у земли", "0.000")
    put3("dv", "Идеальная ΔV (Циолковский, пустота)", [f"={R['isp'][i]}*{X['g0']}*LN({R['m_a'][i]}/{R['m_b'][i]})" for i in range(3)], "м/с", "Iуд·g·ln(m нач / m кон)", "0")
    r = line(MID, ["Суммарная идеальная ΔV", (f"=SUM({R['dv'][0]}:{R['dv'][2]})", 3), "м/с", ("сумма по трём ступеням", 4)], "0", align="center")
    close(MID)

    block(MID, "3. Участки интегрирования и программа тангажа", "Участок", "Длительность, с", "Число шагов", "Шаг, с", ("Закон управления тягой", 5))
    law = dict(vert="вертикально", grav="по вектору воздушной скорости (гравитационный разворот)",
               lin="тангаж = a + b·(t - t включения S-II)", pro="по вектору инерциальной скорости")
    dur = [f"={X['t_kick']}", f"={R['tb'][0]}-{X['t_kick']}", f"={R['tb'][1]}", par["t3"], par["t5"]]
    R["dt"] = []
    for (name, _, mode, _, steps), d in zip((f[0] for f in flight), dur):
        fitted = not str(d).startswith("=")
        r = nxt[MID]
        line(MID, [name, d, steps, f"={m(1, r)}/{m(2, r)}", (law[mode] + ("; длительность подобрана" if fitted else ""), 5)], "0.000", align="center")
        ws[m(2, r)].number_format = "0"
        if fitted:
            ws[m(1, r)].fill = YELLOW
        R["dt"].append(f"{CL}${col(MID + 3)}${r}")
    line(MID, PARAM(MID), kind="head")
    put(MID, "kick", "Начальный угол разворота (подобран)", par["kick"], "град", "поворот вектора воздушной скорости в конце вертикального участка", "0.0000", YELLOW)
    put(MID, "pa", "Тангаж a в момент включения S-II (подобран)", par["a"], "град", "жёлтые ячейки подбирает скрипт saturn_tli.py", "0.000", YELLOW)
    put(MID, "pb", "Скорость изменения тангажа b (подобрана)", par["b"], "град/с", "после изменения исходных данных скрипт нужно запустить заново", "0.00000", YELLOW)
    close(MID)

    K = {k: v if k == "dt" else [CL + a for a in v] if isinstance(v, list) else CL + v for k, v in R.items()}
    K["m0"] = K["m_a"][0]
    rows = write_traj(wb, flight, K)
    ph = list(rows)

    block(MID, "4. Выведение (лист «Траектория»), значения на конец участка", "Участок", "t начала, с", "t конца, с", "h, км", "V инерц., м/с",
          "Масса, т", "ΔV характ., м/с", "Грав. потери, м/с", "Аэрод. потери, м/с")
    r0 = nxt[MID]
    for name in ph:
        a, b = rows[name]
        loss = [f"={TR}{c}{b}-{TR}{c}{a}" for c in ("Y", "Z", "AA")]
        line(MID, [name, tr("B", a), tr("B", b), tr("H", b), tr("AB", b), tr("G", b, "/1000"), *(loss if name != ph[-1] else [loss[0], "-", "-"])], "0.0", align="center")
    r1 = nxt[MID] - 2  # последняя строка выведения (без TLI)
    for c in (ws[m(7, r1 + 1)], ws[m(8, r1 + 1)]):
        c.alignment = Alignment(horizontal="center", vertical="center")
    a, b = rows[ph[0]][0], rows[ph[-2]][1]
    line(MID, PARAM(MID), kind="head")
    put(MID, "dv_asc", "ΔV характеристическая выведения", f"=SUM({m(6, r0)}:{m(6, r1)})", "м/с", "сумма по участкам выведения", "0")
    put(MID, "grav", "Гравитационные потери", f"=SUM({m(7, r0)}:{m(7, r1)})", "м/с", "∫g·sinθ dt, θ - относительно вращающейся Земли", "0")
    put(MID, "drag", "Аэродинамические потери", f"=SUM({m(8, r0)}:{m(8, r1)})", "м/с", "∫X/m dt, X - сила сопротивления", "0")
    put(MID, "steer", "Потери на управление (невязка баланса)", f"={R['dv_asc']}-{R['grav']}-{R['drag']}-({m(4, r1)}-{R['v_rot']})", "м/с",
        "ΔV характ. - потери - (V орбиты - V вращения)", "0")
    put(MID, "back", "Потери на противодавление S-IC", f"={R['dv'][0]}-{m(6, r0)}-{m(6, r0 + 1)}", "м/с", "ΔV в пустоте минус фактическая", "0")
    put(MID, "t_po", "Выход на орбиту (отсечка S-IVB)", f"={m(2, r1)}", "с", "конец 1-го включения S-IVB", "0.0")
    put(MID, "vr_po", "Радиальная скорость в момент выхода на орбиту", tr("E", b), "м/с", "0 = орбита круговая", "0.000")
    put(MID, "dv_po", "Отличие скорости от круговой", f"={m(4, r1)}-{R['v_c']}", "м/с", "0 = орбита круговая", "0.000")
    put(MID, "fuel_po", "Остаток топлива S-IVB на орбите", f"={m(5, r1)}-{R['dry'][2]}-{R['payload']}", "т", "масса на орбите - сухой вес S-IVB - полезная нагрузка")
    put(MID, "qmax", "Максимальный скоростной напор", f"=MAX({TR}R{a}:R{b})/1000", "кПа", "", "0.0")
    put(MID, "t_q", "Момент максимального скоростного напора", f"=INDEX({TR}B{a}:B{b},MATCH(MAX({TR}R{a}:R{b}),{TR}R{a}:R{b},0))", "с", "", "0")
    put(MID, "xmax", "Максимальная сила сопротивления", f"=MAX({TR}S{a}:S{b})/1000/{X['g0']}", "тс", "", "0.0")
    put(MID, "nmax", "Максимальная перегрузка от тяги", f"=MAX({TR}AE{a}:AE{b})", "ед.", "без отключения центрального ЖРД")
    close(MID)

    block(LEFT, "5. TLI - второе включение S-IVB", *PARAM(LEFT))
    a, b = rows[ph[-1]]
    put(LEFT, "t_ign", "Включение", tr("B", a), "с", "от старта", "0.0")
    put(LEFT, "t_cut", "Отсечка", tr("B", b), "с", "от старта", "0.0")
    put(LEFT, "dur", "Длительность работы", f"={R['t_cut']}-{R['t_ign']}", "с", "подобрана (раздел 3)", "0.0")
    put(LEFT, "h0", "Высота в момент отсечки", tr("H", b), "км", "", "0.0")
    put(LEFT, "v0", "Скорость в момент отсечки (инерц.)", tr("AB", b), "м/с", "", "0.0")
    put(LEFT, "fpa0", "Угол наклона траектории", tr("AC", b), "град")
    put(LEFT, "m_tli_a", "Масса до включения", tr("G", a, "/1000"), "т")
    put(LEFT, "m_tli_b", "Масса после отсечки", tr("G", b, "/1000"), "т")
    put(LEFT, "dv_tli", "ΔV характеристическая", f"={R['isp'][2]}*{X['g0']}*LN({R['m_tli_a']}/{R['m_tli_b']})", "м/с", "формула Циолковского", "0.0")
    put(LEFT, "E", "Удельная энергия орбиты после TLI", f"=({R['v0']}/1000)^2/2-{X['mu']}/({X['Re']}+{R['h0']})", "км²/с²", "V²/2 - μ/r", "0.0000")
    put(LEFT, "dv_imp", "ΔV импульсная (с опорной орбиты)", f"=SQRT(2*({R['E']}+{X['mu']}/{R['r_po']}))*1000-{R['v_c']}", "м/с", "та же энергия орбиты мгновенным импульсом", "0.0")
    put(LEFT, "dv_gl", "Гравитационные потери TLI", f"={R['dv_tli']}-{R['dv_imp']}", "м/с", "из-за конечной длительности работы", "0.0")
    put(LEFT, "fuel_tli", "Израсходовано топлива", f"={R['m_tli_a']}-{R['m_tli_b']}", "т")
    put(LEFT, "fuel_left", "Остаток топлива S-IVB", f"={R['m_tli_b']}-{R['dry'][2]}-{R['payload']}", "т", "отрицательный = топлива не хватает")
    put(LEFT, "dv_left", "Запас ΔV по остатку топлива", f"={R['isp'][2]}*{X['g0']}*LN({R['m_tli_b']}/({R['dry'][2]}+{R['payload']}))", "м/с", "", "0")
    close(LEFT)

    block(RIGHT, "6. Перелёт Земля - Луна (сопряжённые конические сечения)", *PARAM(RIGHT))
    MU, MUM, RS, D = X["mu"], X["mu_m"], X["Rsoi"], X["D"]
    rad = lambda k: f"RADIANS({R[k]})"
    put(RIGHT, "r0", "Радиус в момент отсечки r0", f"={X['Re']}+{R['h0']}", "км", "", "0.0")
    put(RIGHT, "lam", "Точка входа в сферу действия Луны λ1 (подобрана)", par["lam"], "град", "угол при Луне от линии Луна - Земля; подбирает скрипт", "0.000", YELLOW)
    put(RIGHT, "hh", "Момент количества движения", f"={R['r0']}*{R['v0']}/1000*COS({rad('fpa0')})", "км²/с", "", "0")
    put(RIGHT, "pp", "Фокальный параметр", f"={R['hh']}^2/{MU}", "км", "", "0")
    put(RIGHT, "a", "Большая полуось", f"=-{MU}/(2*{R['E']})", "км", "", "0")
    put(RIGHT, "e", "Эксцентриситет", f"=SQRT(1-{R['pp']}/{R['a']})", "-", "", "0.00000")
    put(RIGHT, "ra", "Радиус апогея переходной орбиты", f"={R['a']}*(1+{R['e']})", "км", "выше орбиты Луны: быстрый перелёт", "0")
    put(RIGHT, "r1", "Геоцентрический радиус входа в сферу действия r1", f"=SQRT({D}^2+{RS}^2-2*{D}*{RS}*COS({rad('lam')}))", "км", "", "0")
    put(RIGHT, "v1", "Скорость на входе (геоцентр.) v1", f"=SQRT(2*({R['E']}+{MU}/{R['r1']}))", "км/с", "", "0.0000")
    put(RIGHT, "fpa1", "Угол наклона траектории φ1", f"=DEGREES(ACOS({R['hh']}/({R['r1']}*{R['v1']})))", "град")
    put(RIGHT, "gam1", "Фазовый угол точки входа γ1", f"=DEGREES(ASIN({RS}/{R['r1']}*SIN({rad('lam')})))", "град")
    put(RIGHT, "nu0", "Истинная аномалия в момент отсечки", f"=SIGN({R['fpa0']})*DEGREES(ACOS(({R['pp']}-{R['r0']})/({R['e']}*{R['r0']})))", "град")
    put(RIGHT, "nu1", "Истинная аномалия на входе в сферу действия", f"=DEGREES(ACOS(({R['pp']}-{R['r1']})/({R['e']}*{R['r1']})))", "град")
    for k, nu in (("EA0", "nu0"), ("EA1", "nu1")):
        put(RIGHT, k, "Эксцентрическая аномалия " + ("в момент отсечки" if k == "EA0" else "на входе"),
            f"=2*ATAN2(SQRT(1+{R['e']})*COS({rad(nu)}/2),SQRT(1-{R['e']})*SIN({rad(nu)}/2))", "рад", "", "0.00000")
    put(RIGHT, "t1", "Время полёта до сферы действия", f"=SQRT({R['a']}^3/{MU})*(({R['EA1']}-{R['e']}*SIN({R['EA1']}))-({R['EA0']}-{R['e']}*SIN({R['EA0']})))/3600", "ч", "уравнение Кеплера")
    put(RIGHT, "vm", "Орбитальная скорость Луны", f"=SQRT(({MU}+{MUM})/{D})", "км/с", "", "0.0000")
    put(RIGHT, "gam0", "Фазовый угол Луны в момент отсечки", f"={R['nu1']}-{R['nu0']}-{R['gam1']}-DEGREES({R['vm']}/{D}*{R['t1']}*3600)", "град",
        "на сколько Луна должна опережать аппарат")
    put(RIGHT, "v2", "Скорость относительно Луны на входе v2", f"=SQRT({R['v1']}^2+{R['vm']}^2-2*{R['v1']}*{R['vm']}*COS(RADIANS({R['fpa1']}-{R['gam1']})))", "км/с", "", "0.0000")
    put(RIGHT, "eps2", "Угол между v2 и направлением на центр Луны ε2",
        f"=DEGREES(ASIN({R['vm']}/{R['v2']}*COS({rad('lam')})-{R['v1']}/{R['v2']}*COS(RADIANS({R['lam']}+{R['gam1']}-{R['fpa1']}))))", "град",
        "ε2 < 0: облёт Луны против её вращения, как у Apollo")
    put(RIGHT, "E2", "Удельная энергия относительно Луны", f"={R['v2']}^2/2-{MUM}/{RS}", "км²/с²", "> 0: гипербола", "0.0000")
    put(RIGHT, "h2", "Момент количества движения относительно Луны", f"={RS}*{R['v2']}*ABS(SIN({rad('eps2')}))", "км²/с", "", "0")
    put(RIGHT, "e2", "Эксцентриситет гиперболы", f"=SQRT(1+2*{R['E2']}*{R['h2']}^2/{MUM}^2)", "-", "", "0.0000")
    put(RIGHT, "rp", "Радиус периселения", f"={R['h2']}^2/{MUM}/(1+{R['e2']})", "км", "", "0.0")
    put(RIGHT, "hp", "Высота периселения", f"={R['rp']}-{X['Rm']}", "км", f"цель: «{DAT}»!F15", "0.0")
    put(RIGHT, "vp", "Скорость в периселении", f"=SQRT(2*({R['E2']}+{MUM}/{R['rp']}))", "км/с", "", "0.0000")
    put(RIGHT, "a2", "Действительная полуось гиперболы", f"={MUM}/(2*{R['E2']})", "км", "", "0")
    put(RIGHT, "F2", "Гиперболическая аномалия на границе сферы действия", f"=ACOSH((1+{RS}/{R['a2']})/{R['e2']})", "рад", "", "0.00000")
    put(RIGHT, "t_soi", "Время от входа в сферу действия до периселения", f"=SQRT({R['a2']}^3/{MUM})*({R['e2']}*SINH({R['F2']})-{R['F2']})/3600", "ч")
    put(RIGHT, "t_all", "Время перелёта: отсечка TLI - периселений", f"={R['t1']}+{R['t_soi']}", "ч", f"цель: «{DAT}»!F14")
    put(RIGHT, "get", "Полётное время в периселении", f"={R['t_cut']}/3600+{R['t_all']}", "ч", "от старта")
    if p["ksp"]:  # в KSP календаря нет: время - UT игры в секундах (F7 - UT отрыва от стола)
        put(RIGHT, "utc", "UT периселения (время игры)", f"={DT}F7+{R['get']}*3600", "с", "UT старта + полётное время", "0")
    else:
        put(RIGHT, "utc", "Дата и время периселения, UTC", f"={DT}F7+{DT}F8+{R['get']}/24", "", "дата и время старта + полётное время", "dd.mm.yyyy hh:mm")
    put(RIGHT, "dv_loi", "ΔV торможения на круговую орбиту Луны", f"=({R['vp']}-SQRT({MUM}/{R['rp']}))*1000", "м/с",
        "справочно: выполняет двигатель корабля, не S-IVB", "0")
    close(RIGHT)

    for letter, width in CALC_W.items():
        ws.column_dimensions[letter].width = width
    if NAMES:
        rename_bodies(wb)
    return R, rows


# Подписи «Земля/Луна» -> названия тел из книги (KSP: «Кербин/Муна»). Только текст, формулы не трогаются.
BODY_WORDS = {"Кербин": (("Земля", "Кербин"), ("Земли", "Кербина"), ("Земле", "Кербину"), ("Землю", "Кербин"),
                         ("Землёй", "Кербином"), ("Земной", "Кербина")),
              "Муна": (("Луна", "Муна"), ("Луны", "Муны"), ("Луне", "Муне"), ("Луну", "Муну"), ("Луной", "Муной"),
                       ("лунн", "мунн"))}


def rename_bodies(wb):
    planet, moon = NAMES
    pairs = list(BODY_WORDS.get(planet, ())) + list(BODY_WORDS.get(moon, ()))
    pairs += [("как у Apollo", "как у Apollo 11"), ("выполняет двигатель корабля, не S-IVB", "в полёте KSP её выполнила S-IVB")]
    for name in (CALC, TRAJ):
        for row in wb[name].iter_rows():
            for c in row:
                if isinstance(c.value, str) and not c.value.startswith("="):
                    v = c.value
                    for a, b in pairs:
                        v = v.replace(a, b)
                    c.value = v


def main(src, dst):
    wb = load_workbook(src)
    for name in (CALC, TRAJ):  # повторный запуск по уже рассчитанной книге
        if name in wb:
            del wb[name]
    p = read_inputs(wb)
    par = solve_ascent(p)
    flight = ascent(p, par)
    orbit = flight[-1][1][-1]
    par, tli = solve_tli(p, par, {c: orbit[c] for c in ("B", "G", "N") + STATE})
    flight += tli
    end = flight[-1][1][-1]
    left = end["G"] - p["dry"][2] - p["payload"]

    # самопроверка схемы: в пустоте характеристическая скорость S-II должна совпасть с формулой Циолковского
    s2 = flight[2][1]
    assert abs(s2[-1]["Y"] - s2[0]["Y"] - p["isp"][1] * p["g0"] * log(s2[0]["G"] / s2[-1]["G"])) < 2, "шаг интегрирования велик"
    assert abs(orbit["AB"] - sqrt(p["mu"] / p["r_po"])) < 0.2 and abs(orbit["C"] - p["r_po"]) < 200 and abs(orbit["E"]) < 0.2

    R, rows = write_calc(wb, p, par, flight)
    wb.save(dst)
    print(f"Cx(M): строки {CD_ROWS[0]}-{CD_ROWS[1]}; атмосфера: " + ("таблица" if p["ksp"] else "формула"))
    print(f"орбита {p['h_po']:.0f} км: t = {orbit['B']:.1f} с, топлива S-IVB осталось {(orbit['G'] - p['dry'][2] - p['payload']) / 1e3:.1f} т")
    print(f"TLI: {par['t5']:.1f} с, V = {end['AB']:.1f} м/с, остаток топлива {left / 1e3:.2f} т" + ("" if left >= 0 else "  <-- ТОПЛИВА НЕ ХВАТАЕТ"))
    print("записано:", dst, "- откройте в Excel, формулы пересчитаются при открытии")
    return p, par, flight, R, rows


if __name__ == "__main__":
    import os
    src = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "Saturn-V_TLI.xlsx")
    main(src, sys.argv[2] if len(sys.argv) > 2 else src)
