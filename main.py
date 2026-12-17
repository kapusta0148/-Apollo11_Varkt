"""Копия миссии Apollo 11 в KSP, от старта с Кербина до посадки на Муну: весь расчёт проекта одной командой.

    python main.py                Кербин -> Муна, посадка на Муну и сравнение модели с полётом (results/30-33)
    python main.py ksp/logs/...   то же для выбранной записи полёта (по умолчанию - последняя с посадкой)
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
    log = sys.argv[1:2]
    run("Кербин -> Муна", "earth_to_mun/saturn_tli.py", "earth_to_mun/Saturn-V_TLI.xlsx")
    run("Посадка на Муну", "mun_landing/lunar_landing.py", *log)
    run("Сравнение модели с полётом в KSP", "ksp/compare_with_model.py", *log)
