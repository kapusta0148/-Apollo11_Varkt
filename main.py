"""Apollo 11, от старта до посадки на Луну: весь расчёт проекта одной командой.

    python main.py          Земля -> Луна и посадка на Луну: книги Excel и график results/20_lunar_landing.png
    python main.py --ksp    то же + расчёт в параметрах KSP и сравнение с полётом (results/30-33)
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))


def run(title, *args):
    print(f"\n=== {title} ===", flush=True)
    done = subprocess.run([sys.executable, *args], cwd=ROOT)
    if done.returncode:
        sys.exit(f"ошибка на шаге «{title}»")


if __name__ == "__main__":
    run("Земля -> Луна", "earth_to_moon/saturn_tli.py")
    run("Посадка на Луну", "moon_landing/lunar_landing.py")
    if "--ksp" in sys.argv:
        run("Кербин -> Муна (KSP)", "earth_to_moon/saturn_tli.py", "earth_to_moon/Saturn-V_TLI_KSP.xlsx")
        run("Посадка на Муну (KSP)", "moon_landing/lunar_landing.py", "--ksp")
        run("Сравнение модели с полётом в KSP", "ksp/compare_with_model.py")
