"""Графики участка Луна -> Земля в results/ (номера 20-23; у расчёта Земля -> Луна - 10-19)."""
import os
from math import pi, cos, sin, sqrt, atan2, sinh, atanh, tan, degrees

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

SURFACE, INK, INK2, MUTED = "#fcfcfb", "#0b0b0b", "#52514e", "#898781"
GRID, AXIS = "#e1e0d9", "#c3c2b7"
C1, C2, C3 = "#2a78d6", "#eb6834", "#1baf7a"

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


def _note(ax, x, y, text, dx=4, dy=0, ha="left", color=INK2):
    ax.annotate(text, (x, y), xytext=(dx, dy), textcoords="offset points", color=color, fontsize=9, ha=ha, va="center")


def _col(rows, key):
    return np.array([r[key] for r in rows])


def _save(fig, out, name):
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, name)
    fig.savefig(path, dpi=170, bbox_inches="tight")
    plt.close(fig)
    return path


def ascent(asc, p, out):
    rows = [r for _, seg in asc for r in seg]
    t = _col(rows, "B")
    fig, axs = plt.subplots(2, 2, figsize=(10, 6.4))
    for ax, key, title, f in ((axs[0, 0], "H", "Высота над Луной, км", 1), (axs[0, 1], "N", "Скорость, м/с", 1),
                              (axs[1, 0], "P", "Тангаж, град", 1), (axs[1, 1], "G", "Масса взлётной ступени, кг", 1)):
        y = _col(rows, key) * f
        ax.plot(t, y, color=C1)
        ax.plot(t[-1], y[-1], "o", ms=6, color=C1, mec=SURFACE, mew=1.5)
        ax.set_title(title)
        ax.set_xlabel("Время от старта, с")
    z = rows[-1]
    _note(axs[0, 0], t[-1], z["H"], f"{z['H']:.1f} км", dx=-8, dy=10, ha="right")
    _note(axs[0, 1], t[-1], z["N"], f"{z['N']:.0f} м/с", dx=-8, dy=8, ha="right")
    _note(axs[1, 1], t[-1], z["G"], f"{z['G']:.0f} кг, выключение на {t[-1]:.0f} с", dx=-10, dy=-4, ha="right")
    axs[1, 0].axvline(p["t_vert"], color=AXIS, lw=1)
    _note(axs[1, 0], p["t_vert"], 60, "конец вертикального\nподъёма", dx=6)
    fig.suptitle(f"Взлёт с Луны: орбита {z['U']:.1f} × {z['T']:.1f} км за {t[-1]:.0f} с (Apollo 11: 17,6 × 87,6 км, 435 с)",
                 x=0.01, ha="left", fontsize=12, fontweight="bold", color=INK)
    fig.tight_layout()
    return _save(fig, out, "20_lunar_ascent.png")


def transearth(p, tei, q, out):
    """Слева - отлёт от Луны (селеноцентрическая гипербола), справа - перелёт к Земле."""
    fig, axs = plt.subplots(1, 2, figsize=(12, 5.4))
    # --- у Луны: координаты в момент выхода из сферы действия, x - от Земли к Луне
    th2 = pi + np.radians(q["lam_deg"])
    thp = th2 + q["nu_x"]  # направление периселения гиперболы (движение по часовой стрелке)
    nu = np.linspace(q["nu_c"], q["nu_x"], 400)
    r = q["p2"] / (1 + q["e2"] * np.cos(nu))
    ax = axs[0]
    k = 1e3
    ang = np.linspace(0, 2 * pi, 300)
    ax.fill(p["Rm"] / k * np.cos(ang), p["Rm"] / k * np.sin(ang), color=GRID)
    ax.plot(p["r_orb"] / k * np.cos(ang), p["r_orb"] / k * np.sin(ang), color=MUTED, lw=1)
    ax.plot(r / k * np.cos(thp - nu), r / k * np.sin(thp - nu), color=C1)
    rows = tei[0][1]
    th_cut = thp - q["nu_c"]
    phi = _col(rows, "D")
    th = th_cut + (phi[-1] - phi)
    ax.plot(_col(rows, "C") / k * np.cos(th), _col(rows, "C") / k * np.sin(th), color=C2, lw=3.5)
    _note(ax, rows[0]["C"] / k * cos(th[0]), rows[0]["C"] / k * sin(th[0]), "TEI: включение SPS\n(обратная сторона Луны)", dx=10, dy=6)
    ax.annotate("", xy=(-9000, 0), xytext=(-4500, 0), arrowprops=dict(arrowstyle="->", color=INK2))
    _note(ax, -9000, 0, "к Земле", dy=10)
    ax.set_xlim(-11000, 4500); ax.set_ylim(-9000, 4500)
    ax.set_aspect("equal")
    ax.set_title("Отлёт от Луны: импульс TEI и гипербола")
    ax.set_xlabel("км (Луна в центре)")
    _note(ax, 0, -p["r_orb"] / k, f"орбита CSM {p['h_orb'] / 1e3:.0f} км", dy=-10, ha="center", color=MUTED)

    # --- у Земли: геоцентрическая орбита от выхода из сферы действия до входа в атмосферу
    ax = axs[1]
    k = 1e6
    om = atan2(q["y3"], q["x3"]) - q["nu3"]
    nu = np.linspace(q["nu3"], q["nu4"], 600)
    r = q["p3"] / (1 + q["e3"] * np.cos(nu))
    ax.plot(r / k * np.cos(om + nu), r / k * np.sin(om + nu), color=C1)
    # участок в сфере действия: Луна движется, поэтому точки = Луна(t) + положение относительно Луны
    nu_s = np.linspace(q["nu_c"], q["nu_x"], 200)
    F = 2 * np.arctanh(np.sqrt((q["e2"] - 1) / (q["e2"] + 1)) * np.tan(nu_s / 2))
    tt = np.sqrt(q["a2"] ** 3 / p["mu_m"]) * (q["e2"] * np.sinh(F) - F)
    dt = tt[-1] - tt  # время до выхода
    rs = q["p2"] / (1 + q["e2"] * np.cos(nu_s))
    mang = -p["n_moon"] * dt
    xm, ym = p["D"] * np.cos(mang), p["D"] * np.sin(mang)
    ax.plot((xm + rs * np.cos(thp - nu_s)) / k, (ym + rs * np.sin(thp - nu_s)) / k, color=C1)  # система у Луны не вращается
    ax.plot(p["D"] / k * np.cos(ang), p["D"] / k * np.sin(ang), color=AXIS, lw=1)
    ax.plot(0, 0, "o", ms=8, color=C1, mec=SURFACE)
    _note(ax, 0, 0, "Земля", dx=8)
    ax.plot(xm[0] / k, ym[0] / k, "o", ms=6, color=INK2)
    _note(ax, xm[0] / k, ym[0] / k, "Луна при TEI", dx=-8, dy=-12, ha="right")
    ax.plot(p["D"] / k, 0, "o", ms=6, color=INK2)
    _note(ax, p["D"] / k, 0, "Луна при выходе\nиз сферы действия", dx=8)
    ax.set_aspect("equal")
    ax.set_xlim(-60, 470); ax.set_ylim(-200, 120)
    ax.set_title("Перелёт к Земле (невращающаяся система, центр - Земля)")
    ax.set_xlabel("тыс. км")
    fig.suptitle(f"Перелёт Луна → Земля: импульс {q['dv']:.0f} м/с, {q['t_fl'] / 3600:.1f} ч до входа, "
                 f"V вх = {q['v_ei']:.0f} м/с", x=0.01, ha="left", fontsize=12, fontweight="bold", color=INK)
    fig.tight_layout()
    return _save(fig, out, "21_transearth.png")


def entry(ent, p, out):
    rows = [r for _, seg in ent[:2] for r in seg]
    t = _col(rows, "B")
    fig, axs = plt.subplots(2, 2, figsize=(10.5, 7))
    for ax, key, title, f in ((axs[0, 0], "H", "Высота, км", 1), (axs[0, 1], "M", "Скорость относительно воздуха, км/с", 1e-3),
                              (axs[1, 0], "X", "Перегрузка, g", 1), (axs[1, 1], "Y", "Тепловой поток в критической точке, МВт/м²", 1e-6)):
        ax.plot(t, _col(rows, key) * f, color=C1)
        ax.set_title(title)
        ax.set_xlabel("Время от входа в атмосферу (121,9 км), с")
    n = _col(rows, "X")
    t1 = ent[0][1][-1]["B"]
    for mask in (t <= t1, t > t1):
        i = np.argmax(np.where(mask, n, -1))
        axs[1, 0].plot(t[i], n[i], "o", ms=6, color=C1, mec=SURFACE, mew=1.5)
        _note(axs[1, 0], t[i], n[i], f"{n[i]:.1f} g", dy=9)
    for v, txt in ((p["n1"], "Apollo 11: 6,5 g"), (p["n2"], "6,0 g")):
        axs[1, 0].axhline(v, color=INK2, lw=0.8, ls=(0, (4, 3)))
    _note(axs[1, 0], 165, p["n1"], "Apollo 11: 6,5 и 6,0 g", dy=9)
    axs[0, 0].axvline(t1, color=AXIS, lw=1)
    _note(axs[0, 0], t1, 100, "крен σ = 0 → σ₂", dx=6)
    fig.suptitle("Вход командного модуля в атмосферу: управление креном держит перегрузку около 6,5 g",
                 x=0.01, ha="left", fontsize=12, fontweight="bold", color=INK)
    fig.tight_layout()
    return _save(fig, out, "22_entry.png")


def parachutes(ent, p, out):
    rows = [r for _, seg in ent[2:] for r in seg]
    h, v = _col(rows, "H"), _col(rows, "M")
    fig, ax = plt.subplots(figsize=(9, 4.4))
    ax.plot(h, v, color=C1)
    ax.invert_xaxis()
    ax.set_xlabel("Высота, км (время идёт слева направо)")
    ax.set_title("Скорость спуска на парашютах, м/с")
    vmax = v.max()
    for alt, text, y, dx, ha in ((p["h_dr"], "ввод тормозных\n2 × Ø5 м", 0.25 * vmax, 8, "left"),
                                 (p["h_mn"], "ввод основных\n3 × Ø25,5 м", 0.85 * vmax, -8, "right")):
        ax.axvline(alt / 1e3, color=AXIS, lw=1)
        _note(ax, alt / 1e3, y, text, dx=dx, ha=ha)
    ax.axhline(p["v_spl"], color=INK2, lw=1)
    _note(ax, 0.0, p["v_spl"], f"Apollo 11: {p['v_spl']:.1f} м/с", dx=-4, dy=8, ha="right")
    ax.plot(0, v[-1], "o", ms=6, color=C1, mec=SURFACE, mew=1.5)
    _note(ax, 0.0, v[-1], f"модель: {v[-1]:.1f} м/с", dx=-4, dy=-9, ha="right")
    ax.set_ylim(0, vmax * 1.05)
    fig.tight_layout()
    return _save(fig, out, "23_parachutes.png")


def make_all(p, asc, tei, q, ent, out):
    return [ascent(asc, p, out), transearth(p, tei, q, out), entry(ent, p, out), parachutes(ent, p, out)]
