"""Apollo 11 в KSP, от старта до посадки на Муну: весь расчёт проекта одной командой.

    python main.py          Кербин -> Муна и посадка на Муну: книги Excel и сравнение с полётом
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
    run("Кербин -> Муна (KSP)", "earth_to_mun/saturn_tli.py")
    run("Посадка на Муну (KSP)", "moon_landing/lunar_landing.py", "--ksp")
    run("Сравнение модели с полётом в KSP", "ksp/compare_with_model.py")
