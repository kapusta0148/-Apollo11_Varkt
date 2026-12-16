"""Сравнение модели с полётом в KSP: графики и таблица ключевых величин.

    python ksp/compare_with_model.py [папка_лога]       по умолчанию - последняя папка в ksp/logs

Модель посадки считается по тому же логу, с которым идёт сравнение.

Сравниваются выведение на опорную орбиту, импульс TLI и посадка на Муну.
Результат: results/30_ksp_ascent.png, 31_ksp_tli.png, 32_ksp_landing.png, 33_ksp_landing_autopilot.png
и results/30_ksp_comparison.csv.
"""

import contextlib
import csv
import io
import os
import sys
import tempfile
from math import log

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, ".."))
OUT = os.path.join(ROOT, "results")
TLI_BOOK = os.path.join(ROOT, "earth_to_mun", "Saturn-V_TLI.xlsx")
G0 = 9.80665
ROCKET, LM = "saturn V", "Eagle"  # названия кораблей в телеметрии (KSP переименовывает их после расстыковки)

SURFACE, INK, INK2, MUTED = "#fcfcfb", "#0b0b0b", "#52514e", "#898781"
GRID, AXIS = "#e1e0d9", "#c3c2b7"
C_MODEL, C_KSP, C_AUTO = "#2a78d6", "#eb6834", "#7a3fc4"
plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 10,
    "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
    "axes.edgecolor": AXIS, "axes.linewidth": 0.8, "axes.labelcolor": INK2,
    "axes.titlesize": 11, "axes.titleweight": "bold", "axes.titlecolor": INK, "axes.titlelocation": "left",
    "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True,
    "grid.color": GRID, "grid.linewidth": 0.6, "xtick.color": MUTED, "ytick.color": MUTED,
    "xtick.labelcolor": INK2, "ytick.labelcolor": INK2, "lines.linewidth": 2.0,
    "legend.frameon": False, "legend.labelcolor": INK2,
})


def latest_log():
    """Последняя папка в ksp/logs, где записана посадка (в events.csv есть касание «-> landed»)."""
    logs = os.path.join(HERE, "logs")
    for d in sorted(os.listdir(logs), reverse=True):
        ev = os.path.join(logs, d, "events.csv")
        if os.path.isfile(ev) and "-> landed" in open(ev, encoding="utf-8").read():
            return os.path.join(logs, d)
    raise SystemExit("в ksp/logs нет записи полёта с посадкой")


class Flight:
    """telemetry.csv как столбцы numpy + events.csv списком."""

    NUM = ("met", "mass", "thrust", "altitude", "speed_surface", "vertical_speed", "speed_orbital", "g_force",
           "dynamic_pressure", "pitch", "apoapsis", "periapsis", "latitude", "longitude", "throttle", "horizontal_speed")

    def __init__(self, log):
        with open(os.path.join(log, "telemetry.csv"), encoding="utf-8") as fh:
            rows = [r for r in csv.DictReader(fh) if r["met"]]
        self.vessel = np.array([r["vessel"] for r in rows])
        self.body = np.array([r["body"] for r in rows])
        for k in self.NUM:
            setattr(self, k, np.array([float(r[k]) if r[k] else np.nan for r in rows]))
        with open(os.path.join(log, "events.csv"), encoding="utf-8") as fh:
            self.events = [e for e in csv.DictReader(fh) if e["met"]]

    def part(self, t0, t1, vessel=None):
        """Маска строк в интервале MET [t0, t1] (и корабля, если задан)."""
        m = (self.met >= t0) & (self.met <= t1)
        return m & (self.vessel == vessel) if vessel else m

    def event_met(self, kind, after=-1e9, vessel=None):
        for e in self.events:
            if e["event"] == kind and float(e["met"]) >= after and (vessel is None or e["vessel"] == vessel):
                return float(e["met"])
        raise LookupError(f"в events.csv нет события {kind} после T+{after:.0f} с")

    def mass_at(self, t):
        i = np.nanargmin(np.abs(self.met - t))
        return self.mass[i]


def run_model(log):
    """Расчёты в параметрах KSP (saturn_tli.py и lunar_landing.py); книги пишутся во временную папку."""
    sys.path[:0] = [os.path.join(ROOT, "earth_to_mun"), os.path.join(ROOT, "mun_landing")]
    import saturn_tli
    import lunar_landing
    with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
        p1, par1, flight, _, _ = saturn_tli.main(TLI_BOOK, os.path.join(tmp, "tli.xlsx"))
        p3, par3, land = lunar_landing.main(path=os.path.join(tmp, "landing.xlsx"), verbose=False, log_dir=log)
    k_ap, land_ap = lunar_landing.autopilot_check(p3)
    return dict(p1=p1, par1=par1, flight=flight, p3=p3, par3=par3, land=land, k_ap=k_ap, land_ap=land_ap)


def col(segs, key, f=1.0):
    return np.array([r[key] for _, seg in segs for r in seg]) * f


def _save(fig, name):
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, name)
    fig.savefig(path, dpi=170, bbox_inches="tight")
    plt.close(fig)
    return path


def _pair(ax, tm, ym, tk, yk, title, xlabel):
    ax.plot(tk, yk, color=C_KSP, lw=2.6, alpha=0.85, label="KSP")
    ax.plot(tm, ym, color=C_MODEL, lw=1.6, label="модель")
    ax.set_title(title)
    ax.set_xlabel(xlabel)


def _legend(fig, axs):
    axs.flat[0].legend(loc="best")


def _vlines(ax, ts, label=None):
    for t in ts:
        ax.axvline(t, color=AXIS, lw=0.9, ls=(0, (4, 3)))


def plot_ascent(m, fl):
    segs = [(meta, rows) for meta, rows in m["flight"] if meta[1] != 2 or meta[2] != "pro"]  # без TLI
    t = col(segs, "B")
    g0 = m["p1"]["g0"]
    T, X, M = col(segs, "T"), col(segs, "S"), col(segs, "G")
    k = fl.part(-1, 360, ROCKET)
    tk = fl.met[k]
    seps = [float(e["met"]) for e in fl.events if e["event"] == "parts" and 1 < float(e["met"]) < 360]
    fig, axs = plt.subplots(2, 3, figsize=(14, 7.4))
    xl = "Время от старта с Кербина, с"
    _pair(axs[0, 0], t, col(segs, "H"), tk, fl.altitude[k] / 1e3, "Высота, км", xl)
    _pair(axs[0, 1], t, col(segs, "AB"), tk, fl.speed_orbital[k], "Скорость (инерциальная), м/с", xl)
    _pair(axs[0, 2], t, M / 1e3, tk, fl.mass[k] / 1e3, "Масса, т", xl)
    _pair(axs[1, 0], t, col(segs, "R") / 1e3, tk, fl.dynamic_pressure[k] / 1e3, "Скоростной напор, кПа", xl)
    _pair(axs[1, 1], t, (T - X) / (M * g0), tk, fl.g_force[k], "Перегрузка, g", xl)
    _pair(axs[1, 2], t, col(segs, "AD"), tk, fl.pitch[k], "Тангаж, град", xl)
    for ax in axs.flat:
        _vlines(ax, seps)
    axs[1, 1].set_ylim(0, 5)
    _legend(fig, axs)
    fig.suptitle("Выведение на орбиту 100 км: модель и полёт в KSP (пунктир - отделения в полёте)",
                 x=0.01, ha="left", fontsize=12, fontweight="bold", color=INK)
    fig.tight_layout(rect=(0, 0, 1, 0.97))
    return _save(fig, "30_ksp_ascent.png")


def plot_tli(m, fl, d):
    tli = [(meta, rows) for meta, rows in m["flight"] if meta[2] == "pro"]
    tm = col(tli, "B") - tli[0][1][0]["B"]
    k = fl.part(d["tli_on"] - 5, d["tli_off"] + 5, ROCKET)
    xl = "Время от включения S-IVB, с"
    fig, axs = plt.subplots(1, 2, figsize=(11, 4))
    _pair(axs[0], tm, col(tli, "AB"), fl.met[k] - d["tli_on"], fl.speed_orbital[k],
          "Скорость относительно Кербина, м/с", xl)
    _pair(axs[1], tm, col(tli, "G", 1e-3), fl.met[k] - d["tli_on"], fl.mass[k] / 1e3, "Масса, т", xl)
    _legend(fig, axs)
    fig.suptitle("Импульс отлёта к Муне (TLI, S-IVB)", x=0.01, ha="left", fontsize=12, fontweight="bold", color=INK)
    fig.tight_layout(rect=(0, 0, 1, 0.97))
    return _save(fig, "31_ksp_tli.png")


def _landing(m, fl, land, label, color, title, name):
    p = m["p3"]
    t = col(land, "B")
    k = fl.part(p["get_pdi"] - 2, p["get_land"] + 2, LM)
    tk = fl.met[k] - p["get_pdi"]
    xl = "Время от включения двигателя, с"
    bounds = [seg[-1]["B"] for _, seg in land[:-1]]
    fig, axs = plt.subplots(2, 3, figsize=(15, 7.6))
    panels = [(axs[0, 0], "H", 1, fl.altitude[k] - p["h_site"], "Высота над местом посадки, м"),
              (axs[0, 1], "O", 1, fl.horizontal_speed[k], "Горизонтальная скорость (отн. поверхности), м/с"),
              (axs[0, 2], "E", 1, fl.vertical_speed[k], "Вертикальная скорость, м/с"),
              (axs[1, 0], "G", 1, fl.mass[k], "Масса LM, кг"),
              (axs[1, 1], "R", 100, fl.throttle[k] * 100, "Тяга, % от максимальной"),
              (axs[1, 2], "P", 1, fl.pitch[k], "Тангаж, град")]
    for ax, key, f, yk, ttl in panels:
        ax.plot(tk, yk, color=C_KSP, lw=2.6, alpha=0.85, label="KSP")
        ax.plot(t, col(land, key, f), color=color, lw=1.6, label=label)
        ax.set_title(ttl)
        ax.set_xlabel(xl)
        _vlines(ax, bounds)
    _legend(fig, axs)
    fig.suptitle(title, x=0.01, ha="left", fontsize=12, fontweight="bold", color=INK)
    fig.tight_layout(rect=(0, 0, 1, 0.97))
    return _save(fig, name)


def plot_landing(m, fl):
    return _landing(m, fl, m["land"], "модель (линейный тангаж)", C_MODEL,
                    "Посадка на Муну: модель и полёт в KSP (пунктир - конец торможения и начало вертикального спуска в модели)",
                    "32_ksp_landing.png")


def plot_landing_autopilot(m, fl):
    return _landing(m, fl, m["land_ap"], "модель с законом автопилота", C_AUTO,
                    f"Посадка на Муну: модель с законом торможения автопилота (k = {m['k_ap']:.3f}) и полёт в KSP",
                    "33_ksp_landing_autopilot.png")


def key_times(fl):
    d = {}
    d["orbit"] = next(float(e["met"]) for e in fl.events if e["details"] == "sub_orbital -> orbiting")
    d["tli_on"] = fl.event_met("engine_on", d["orbit"] + 60)
    d["tli_off"] = fl.event_met("engine_off", d["tli_on"])
    d["seco_ascent"] = max(float(e["met"]) for e in fl.events if e["event"] == "engine_off" and float(e["met"]) < d["orbit"] + 30)
    return d


def comparison(m, fl, d):
    """[(участок, величина, модель, KSP, ед.)]."""
    p1 = m["p1"]
    asc_segs = [(meta, rows) for meta, rows in m["flight"] if meta[2] != "pro"]
    tli = [rows for meta, rows in m["flight"] if meta[2] == "pro"][0]
    q = col(asc_segs, "R")
    tq = col(asc_segs, "B")
    ka = fl.part(0, d["orbit"], ROCKET)
    iq = np.nanargmax(fl.dynamic_pressure[ka])
    s1 = [rows for meta, rows in m["flight"] if meta[1] == 0][-1][-1]
    end_asc = asc_segs[-1][1][-1]
    isp3 = p1["isp"][2]
    dv = lambda m0, m1, isp: isp * G0 * log(m0 / m1)
    rows = []
    add = lambda *a: rows.append(a)
    sep1 = fl.event_met("engine_off", 1)
    add("Выведение", "Макс. скоростной напор", q.max() / 1e3, fl.dynamic_pressure[ka][iq] / 1e3, "кПа")
    add("Выведение", "Время макс. скоростного напора", tq[q.argmax()], fl.met[ka][iq], "с")
    add("Выведение", "Выключение S-IC", s1["B"], sep1, "с")
    add("Выведение", "Высота при выключении S-IC", s1["H"], fl.altitude[np.nanargmin(np.abs(fl.met - sep1))] / 1e3, "км")
    add("Выведение", "Скорость при выключении S-IC", s1["AB"], fl.speed_orbital[np.nanargmin(np.abs(fl.met - sep1))], "м/с")
    add("Выведение", "Выход на орбиту 100 км (выключение)", end_asc["B"], d["seco_ascent"], "с")
    add("Выведение", "Масса на орбите", end_asc["G"] / 1e3, fl.mass_at(d["seco_ascent"] + 1) / 1e3, "т")
    m0, m1 = tli[0]["G"], tli[-1]["G"]
    k0, k1 = fl.mass_at(d["tli_on"] - 1), fl.mass_at(d["tli_off"] + 1)
    add("TLI", "Длительность", tli[-1]["B"] - tli[0]["B"], d["tli_off"] - d["tli_on"], "с")
    add("TLI", "Характеристическая скорость", dv(m0, m1, isp3), dv(k0, k1, isp3), "м/с")
    add("TLI", "Скорость после TLI", tli[-1]["AB"], fl.speed_orbital[np.nanargmin(np.abs(fl.met - d["tli_off"] - 2))], "м/с")
    p3, land = m["p3"], m["land"]
    hg, z = land[-3][1][-1], land[-1][1][-1]
    add("Посадка", "Средняя тяга на торможении", m["par3"]["k"] * 100, p3["k_mean"] * 100, "%")
    add("Посадка", "Масса в конце торможения", hg["G"], p3["m_hg"], "кг")
    add("Посадка", "Время от включения до касания", z["B"], p3["get_land"] - p3["get_pdi"], "с")
    add("Посадка", "Масса при касании", z["G"], p3["m_land"], "кг")
    add("Посадка", "Дальность от начала торможения", z["T"], p3["range"] / 1e3, "км")
    ap, rows_ap = m["land_ap"], m["land_ap"][0][1]
    k = fl.part(p3["get_pdi"], p3["get_pdi"] + p3["t_hg"], LM)
    sec = "Посадка, закон автопилота"
    add(sec, "Масса в конце торможения", rows_ap[-1]["G"], p3["m_hg"], "кг")
    add(sec, "Наибольшая скорость снижения", -min(r["E"] for r in rows_ap), -np.nanmin(fl.vertical_speed[k]), "м/с")
    add(sec, "Тяга на 50-й секунде", min(rows_ap, key=lambda r: abs(r["B"] - 50))["R"] * 100,
        fl.throttle[k][np.nanargmin(np.abs(fl.met[k] - p3["get_pdi"] - 50))] * 100, "%")
    add(sec, "Тяга на 100-й секунде", min(rows_ap, key=lambda r: abs(r["B"] - 100))["R"] * 100,
        fl.throttle[k][np.nanargmin(np.abs(fl.met[k] - p3["get_pdi"] - 100))] * 100, "%")
    add(sec, "Масса при касании", ap[-1][1][-1]["G"], p3["m_land"], "кг")
    add(sec, "Дальность от начала торможения", ap[-1][1][-1]["T"], p3["range"] / 1e3, "км")
    return rows


def write_table(rows):
    path = os.path.join(OUT, "30_ksp_comparison.csv")
    os.makedirs(OUT, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["Участок", "Величина", "Модель", "KSP", "Отклонение, %", "Ед."])
        for sec, name, mv, kv, unit in rows:
            w.writerow([sec, name, f"{mv:.4g}", f"{kv:.4g}", f"{(mv - kv) / abs(kv) * 100:+.1f}", unit])
    print("| Участок | Величина | Модель | KSP | Откл. |\n|---|---|---:|---:|---:|")
    for sec, name, mv, kv, unit in rows:
        print(f"| {sec} | {name}, {unit} | {mv:.4g} | {kv:.4g} | {(mv - kv) / abs(kv) * 100:+.1f} % |")
    return path


def main(log=None):
    log = os.path.abspath(log or latest_log())
    fl = Flight(log)
    m = run_model(log)
    d = key_times(fl)
    files = [plot_ascent(m, fl), plot_tli(m, fl, d), plot_landing(m, fl), plot_landing_autopilot(m, fl), write_table(comparison(m, fl, d))]
    print("\nлог:", os.path.relpath(log, ROOT))
    for f in files:
        print("записано:", os.path.relpath(f, ROOT))


if __name__ == "__main__":
    main(*sys.argv[1:2])
