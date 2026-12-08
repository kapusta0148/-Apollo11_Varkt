"""Сравнение модели с полётом в KSP: графики «модель против телеметрии» и таблица ключевых величин.

    python ksp/compare_with_model.py [папка_лога]       по умолчанию - последняя папка в ksp/logs

Модель - те же расчёты, что пишут книги Excel, в параметрах KSP:
  * earth_to_moon/saturn_tli.py по книге earth_to_moon/Saturn-V_TLI_KSP.xlsx (выведение, TLI);
  * moon_to_earth/apollo_return.py --ksp (взлёт с Муны, TEI, вход в атмосферу, парашюты).
Книги при этом не перезаписываются: расчёт идёт во временный файл.
Полёт - telemetry.csv и events.csv из папки лога (ksp_logger.py).

Результат в results/: 30_ksp_ascent.png, 31_ksp_burns.png, 32_ksp_lm_ascent.png, 33_ksp_entry.png,
30_ksp_comparison.csv (таблица ключевых величин; она же печатается в консоль).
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
TLI_BOOK = os.path.join(ROOT, "earth_to_moon", "Saturn-V_TLI_KSP.xlsx")
G0 = 9.80665
# названия кораблей в телеметрии (KSP переименовывает части после расстыковки)
ROCKET, LM, CSM = "saturn V", "Eagle", "Columbia"

SURFACE, INK, INK2, MUTED = "#fcfcfb", "#0b0b0b", "#52514e", "#898781"
GRID, AXIS = "#e1e0d9", "#c3c2b7"
C_MODEL, C_KSP = "#2a78d6", "#eb6834"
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


# ---------------------------------------------------------------------------------------------- данные полёта
def latest_log():
    logs = os.path.join(HERE, "logs")
    return os.path.join(logs, sorted(d for d in os.listdir(logs) if os.path.isdir(os.path.join(logs, d)))[-1])


class Flight:
    """telemetry.csv как столбцы numpy + events.csv списком."""

    NUM = ("met", "mass", "thrust", "altitude", "speed_surface", "vertical_speed", "speed_orbital", "g_force",
           "dynamic_pressure", "pitch", "apoapsis", "periapsis", "latitude", "longitude")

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


# ---------------------------------------------------------------------------------------------- модель
def run_models():
    """Расчёты в параметрах KSP; книги пишутся во временную папку, вывод скриптов скрыт."""
    sys.path[:0] = [os.path.join(ROOT, "earth_to_moon"), os.path.join(ROOT, "moon_to_earth")]
    import saturn_tli
    argv = sys.argv
    sys.argv = [argv[0], "--ksp"]  # apollo_return выбирает режим KSP при импорте
    try:
        import apollo_return
    finally:
        sys.argv = argv
    assert apollo_return.KSP, "apollo_return импортирован раньше без --ksp"
    with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
        p1, par1, flight, _, _ = saturn_tli.main(TLI_BOOK, os.path.join(tmp, "tli.xlsx"))
        p2, par2, asc, rdv, tei, q, ent, _ = apollo_return.main(os.path.join(tmp, "return.xlsx"))
    return dict(p1=p1, par1=par1, flight=flight, p2=p2, par2=par2, asc=asc, tei=tei, q=q, ent=ent)


def col(segs, key, f=1.0):
    return np.array([r[key] for _, seg in segs for r in seg]) * f


# ---------------------------------------------------------------------------------------------- графики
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
    xl = "Время от отрыва от стола, с"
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


def plot_burns(m, fl, d):
    tli = [(meta, rows) for meta, rows in m["flight"] if meta[2] == "pro"]
    tm = col(tli, "B") - tli[0][1][0]["B"]
    k = fl.part(d["tli_on"] - 5, d["tli_off"] + 5, ROCKET)
    tei = m["tei"]
    te = col(tei, "B")
    kt = fl.part(d["tei_on"] - 5, d["tei_off"] + 5, CSM)
    fig, axs = plt.subplots(2, 2, figsize=(11, 7.2))
    _pair(axs[0, 0], tm, col(tli, "AB"), fl.met[k] - d["tli_on"], fl.speed_orbital[k],
          "TLI: скорость относительно Кербина, м/с", "Время от включения S-IVB, с")
    _pair(axs[0, 1], tm, col(tli, "G", 1e-3), fl.met[k] - d["tli_on"], fl.mass[k] / 1e3,
          "TLI: масса, т", "Время от включения S-IVB, с")
    _pair(axs[1, 0], te, col(tei, "N"), fl.met[kt] - d["tei_on"], fl.speed_orbital[kt],
          "TEI: скорость относительно Муны, м/с", "Время от включения Wolfhound, с")
    _pair(axs[1, 1], te, col(tei, "G", 1e-3), fl.met[kt] - d["tei_on"], fl.mass[kt] / 1e3,
          "TEI: масса CSM, т", "Время от включения Wolfhound, с")
    _legend(fig, axs)
    fig.suptitle("Импульсы отлёта: TLI (S-IVB) и TEI (CSM)", x=0.01, ha="left", fontsize=12, fontweight="bold", color=INK)
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    return _save(fig, "31_ksp_burns.png")


def plot_lm(m, fl, d):
    asc = m["asc"]
    t = col(asc, "B")
    k = fl.part(d["lm_on"] - 2, d["lm_off"] + 5, LM)
    tk = fl.met[k] - d["lm_on"]
    xl = "Время от включения двигателя Spark, с"
    fig, axs = plt.subplots(2, 2, figsize=(11, 7.2))
    _pair(axs[0, 0], t, col(asc, "H"), tk, fl.altitude[k] / 1e3, "Высота над средним радиусом Муны, км", xl)
    _pair(axs[0, 1], t, col(asc, "N"), tk, fl.speed_orbital[k], "Скорость (инерциальная), м/с", xl)
    _pair(axs[1, 0], t, col(asc, "E"), tk, fl.vertical_speed[k], "Вертикальная скорость, м/с", xl)
    _pair(axs[1, 1], t, col(asc, "G"), tk, fl.mass[k], "Масса взлётной ступени, кг", xl)
    _legend(fig, axs)
    fig.suptitle("Взлёт с Муны до выключения двигателя", x=0.01, ha="left", fontsize=12, fontweight="bold", color=INK)
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    return _save(fig, "32_ksp_lm_ascent.png")


def plot_entry(m, fl, d):
    ent = m["ent"]
    t = col(ent, "B")
    k = fl.part(d["ei"] - 1, d["land"] + 2, CSM)
    tk = fl.met[k] - d["ei"]
    xl = "Время от входа в атмосферу (70 км), с"
    fig, axs = plt.subplots(2, 2, figsize=(11, 7.2))
    _pair(axs[0, 0], t, col(ent, "H"), tk, fl.altitude[k] / 1e3, "Высота, км", xl)
    _pair(axs[0, 1], t, col(ent, "M"), tk, fl.speed_surface[k], "Скорость относительно воздуха, м/с", xl)
    _pair(axs[1, 0], t, col(ent, "X"), tk, fl.g_force[k], "Перегрузка, g", xl)
    hm, vm = col(ent, "H"), col(ent, "M")
    low = hm < 8
    lk = fl.altitude[k] < 8e3
    ax = axs[1, 1]
    _pair(ax, hm[low], vm[low], fl.altitude[k][lk] / 1e3, fl.speed_surface[k][lk],
          "Парашюты: скорость, м/с (пунктир - раскрытие куполов)", "Высота, км (время идёт справа налево)")
    ax.invert_xaxis()
    ax.set_yscale("log")
    p = m["p2"]
    for h in (p["h_dr"], p["h_mn"]):
        ax.axvline(h / 1e3, color=AXIS, lw=0.9, ls=(0, (4, 3)))
    top = max(12, fl.g_force[k].max() * 1.15)
    axs[1, 0].set_ylim(0, top)
    nm = col(ent, "X")
    if nm.max() > top:  # пик модели при раскрытии куполов не помещается: подписать
        i = nm.argmax()
        axs[1, 0].annotate(f"модель: {nm[i]:.1f} g\n(купола раскрываются линейно)", (t[i], top * 0.97), xytext=(12, -6),
                           textcoords="offset points", color=C_MODEL, fontsize=9, va="top")
        j = np.nanargmax(fl.g_force[k])
        axs[1, 0].annotate(f"KSP: {fl.g_force[k][j]:.1f} g", (tk[j], fl.g_force[k][j]), xytext=(-8, 0),
                           textcoords="offset points", color=C_KSP, fontsize=9, ha="right", va="center")
    _legend(fig, axs)
    fig.suptitle("Вход в атмосферу Кербина и спуск на парашютах",
                 x=0.01, ha="left", fontsize=12, fontweight="bold", color=INK)
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    return _save(fig, "33_ksp_entry.png")


# ---------------------------------------------------------------------------------------------- таблица
def key_times(fl, m):
    p = m["p2"]
    d = {}
    d["orbit"] = next(float(e["met"]) for e in fl.events if e["details"] == "sub_orbital -> orbiting")
    d["tli_on"] = fl.event_met("engine_on", d["orbit"] + 60)
    d["tli_off"] = fl.event_met("engine_off", d["tli_on"])
    lift = p["get_lift"]
    d["lm_on"] = fl.event_met("engine_on", lift - 1, LM)
    d["lm_off"] = fl.event_met("engine_off", d["lm_on"], LM)
    d["tei_on"] = fl.event_met("engine_on", p["get_tei"] - 1, CSM)
    d["tei_off"] = fl.event_met("engine_off", d["tei_on"], CSM)
    d["ei"] = p["get_ei"]
    d["land"] = fl.event_met("touchdown", d["ei"])
    d["seco_ascent"] = max(float(e["met"]) for e in fl.events if e["event"] == "engine_off" and float(e["met"]) < d["orbit"] + 30)
    return d


def comparison(m, fl, d):
    """[(участок, величина, модель, KSP, ед.)]."""
    p1, p2 = m["p1"], m["p2"]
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
    a = m["asc"][-1][1][-1]
    i_lm = np.nanargmin(np.abs(fl.met - d["lm_off"]) + (fl.vessel != LM) * 1e9)
    add("Взлёт с Муны", "Длительность", a["B"], d["lm_off"] - d["lm_on"], "с")
    add("Взлёт с Муны", "Скорость при выключении", a["N"], fl.speed_orbital[i_lm], "м/с")
    add("Взлёт с Муны", "Масса при выключении", a["G"], fl.mass[i_lm], "кг")
    t = m["tei"][0][1]
    k0, k1 = fl.mass_at(d["tei_on"] - 1), fl.mass_at(d["tei_off"] + 1)
    add("TEI", "Длительность", t[-1]["B"], d["tei_off"] - d["tei_on"], "с")
    add("TEI", "Характеристическая скорость", dv(t[0]["G"], t[-1]["G"], p2["isp_sps"]), dv(k0, k1, p2["isp_sps"]), "м/с")
    ent = m["ent"]
    ke = fl.part(d["ei"], d["land"], CSM)
    up = ke & (fl.altitude > p2["h_dr"])
    tch = ke & (fl.altitude < p2["h_dr"])
    add("Вход", "Скорость входа (инерц.)", m["q"]["v_ei"], fl.speed_orbital[np.nanargmin(np.abs(fl.met - d["ei"]))], "м/с")
    add("Вход", "Макс. перегрузка до парашютов", max(r["X"] for _, seg in ent[:2] for r in seg), np.nanmax(fl.g_force[up]), "g")
    add("Вход", "Макс. перегрузка на парашютах", max(r["X"] for _, seg in ent[2:] for r in seg), np.nanmax(fl.g_force[tch]), "g")
    add("Вход", "Время от входа до посадки", ent[-1][1][-1]["B"], d["land"] - d["ei"], "с")
    add("Вход", "Дальность от входа до посадки", ent[-1][1][-1]["AC"], p2["range"] / 1e3, "км")
    add("Вход", "Скорость посадки", ent[-1][1][-1]["M"], p2["v_spl"], "м/с")
    return rows


def write_table(rows):
    path = os.path.join(OUT, "30_ksp_comparison.csv")
    os.makedirs(OUT, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["Участок", "Величина", "Модель", "KSP", "Отклонение, %", "Ед."])
        for sec, name, mv, kv, unit in rows:
            w.writerow([sec, name, f"{mv:.4g}", f"{kv:.4g}", f"{(mv - kv) / abs(kv) * 100:+.1f}", unit])
    print(f"| Участок | Величина | Модель | KSP | Откл. |\n|---|---|---:|---:|---:|")
    for sec, name, mv, kv, unit in rows:
        print(f"| {sec} | {name}, {unit} | {mv:.4g} | {kv:.4g} | {(mv - kv) / abs(kv) * 100:+.1f} % |")
    return path


def main(log=None):
    log = log or latest_log()
    fl = Flight(log)
    m = run_models()
    d = key_times(fl, m)
    files = [plot_ascent(m, fl), plot_burns(m, fl, d), plot_lm(m, fl, d), plot_entry(m, fl, d),
             write_table(comparison(m, fl, d))]
    print("\nлог:", os.path.relpath(log, ROOT))
    for f in files:
        print("записано:", os.path.relpath(f, ROOT))


if __name__ == "__main__":
    main(*sys.argv[1:2])
