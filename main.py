"""Apollo 11: весь расчёт проекта одной командой.

    python main.py          Земля -> Луна и Луна -> Земля: книги Excel и графики results/20-23
    python main.py --ksp    то же + расчёт в параметрах KSP и сравнение с полётом (results/30-33)
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
KSP = "--ksp" in sys.argv
if KSP:
    sys.argv.remove("--ksp")  # apollo_return выбирает режим по sys.argv при импорте
sys.path.insert(0, os.path.join(ROOT, "moon_to_earth"))


def step(title):
    print(f"\n=== {title} ===", flush=True)


def run(title, *args):
    step(title)
    done = subprocess.run([sys.executable, *args], cwd=ROOT)
    if done.returncode:
        sys.exit(f"ошибка на шаге «{title}»")


def moon_to_earth():
    import apollo_return
    import plots
    step("Луна -> Земля")
    p, par, asc, rdv, tei, q, ent, R = apollo_return.main()
    q = dict(q, lam_deg=par["tei"]["lam"], dv=tei[0][1][-1]["P"])
    for f in plots.make_all(p, asc, tei, q, ent, os.path.join(ROOT, "results")):
        print("график:", os.path.relpath(f, ROOT))


if __name__ == "__main__":
    run("Земля -> Луна", "earth_to_moon/saturn_tli.py")
    moon_to_earth()
    if KSP:
        run("Кербин -> Муна (KSP)", "earth_to_moon/saturn_tli.py", "earth_to_moon/Saturn-V_TLI_KSP.xlsx")
        run("Муна -> Кербин (KSP)", "moon_to_earth/apollo_return.py", "--ksp")
        run("Сравнение модели с полётом в KSP", "ksp/compare_with_model.py")
