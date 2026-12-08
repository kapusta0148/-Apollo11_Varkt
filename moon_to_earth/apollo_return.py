"""Apollo 11: возвращение Луна -> Земля (взлёт с Луны, сближение, TEI, перелёт, вход в атмосферу, приводнение).

    python apollo_return.py [книга.xlsx]          по умолчанию moon_to_earth/Apollo-11_Return.xlsx

Устроено так же, как earth_to_moon/saturn_tli.py:
  * общие константы берутся из книги расчёта Земля -> Луна (Saturn-V_TLI.xlsx, лист «Данные для расчетов»)
    и копируются на лист «Исходные данные»; там же - данные миссии со ссылками на источники;
  * траектории записываются на листы «Взлёт с Луны», «Импульс TEI», «Спуск в атмосфере» формулами Excel
    (пошаговое интегрирование, Адамс-Бэшфорт 2-го порядка, первый шаг участка - Эйлер, как в saturn_tli.py);
  * сводный лист «Расчет Луна-Земля» - формулы; жёлтые ячейки - то, что формулами не решается и подбирает
    скрипт: программа тангажа взлётной ступени, импульс TEI и точка выхода из сферы действия Луны,
    скорость сближения при TPI, угол крена и длительности участков спуска.
Для подбора в Python повторены те же формулы и та же разностная схема, что записаны на листах.

Модель: плоское движение материальной точки; у Луны - центральное поле без атмосферы; перелёт - метод
сопряжённых конических сечений (зеркально разделу 6 «Расчет TLI»); вход - вращающаяся атмосфера (таблица
ГОСТ 4401-81 / US-76), аэродинамическое качество и управление по крену; парашюты - сопротивление куполов.
"""
import os
import re
import sys
from bisect import bisect_right
from datetime import datetime, time as dtime
from math import (asin, acos, atan, atan2, atanh, cos, sin, sinh, tan, tanh, sqrt, pi, radians, degrees, hypot,
                  exp, log)

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter as col
from scipy.optimize import brentq, fsolve

HERE = os.path.dirname(os.path.abspath(__file__))
# --ksp: тот же расчёт в параметрах KSP (Кербин, Муна, корабль из игры) - книги *_KSP.xlsx
KSP = "--ksp" in sys.argv
if KSP:
    sys.argv.remove("--ksp")
SRC = os.path.join(HERE, "..", "earth_to_moon", "Saturn-V_TLI_KSP.xlsx" if KSP else "Saturn-V_TLI.xlsx")  # книга Земля -> Луна
OUT = os.path.join(HERE, "Apollo-11_Return_KSP.xlsx" if KSP else "Apollo-11_Return.xlsx")
SRC_SHEET = "Данные для расчетов"
IN, CALC, ASC, TEI, ENT = "Исходные данные", "Расчет Луна-Земля", "Взлёт с Луны", "Импульс TEI", "Спуск в атмосфере"
if KSP:
    CALC, ASC = "Расчет Муна-Кербин", "Взлёт с Муны"
I_, CL, AS, TE, EN = (f"'{n}'!" for n in (IN, CALC, ASC, TEI, ENT))

FONT, HEAD = Font(name="Arial", size=10), PatternFill("solid", fgColor="D9E1F2")
YELLOW, BLUE = PatternFill("solid", fgColor="FFFF00"), Font(name="Arial", size=10, color="0000FF")
THIN = Side(style="thin")
FT, NMI, LB, LBF = 0.3048, 1852.0, 0.45359237, 4.4482216

# --------------------------------------------------------------------------------------------------
# Исходные данные: (ключ, параметр, значение в источнике, ед. источника, множитель в СИ, ед. СИ, источник)
# Столбец B листа = D * F (СИ). Меняйте только синие значения в столбце D и запускайте скрипт заново.
# --------------------------------------------------------------------------------------------------
MR = "Apollo 11 Mission Report (MSC-00171), 1969"
FP = "Apollo 11 Flight Plan, 1969"
BN = "Bennett F.V., NASA TM X-58040, 1970"
DA = "MSC IN 69-FM-180 (Dispersion Analysis, Vol. II)"
ELS = "CSM Earth Landing Subsystem, NASA"
EPA = "Apollo 11 Entry Postflight Analysis"
SAT = "Saturn-V_TLI.xlsx «Данные для расчетов»!"
SHARED = dict(g0="C3", mu="C4", mu_m="C5", Re="C6", Rm="C7", w="C8", Rsoi="C10", T0="C14", a0="C16", D="C17",
              h_orb="F15")

INPUTS = [
    ("1. Общие константы - из расчёта Земля -> Луна (обновляются при каждом запуске)", [
        ("g0", "Ускорение свободного падения g0", None, "м/с²", 1, "м/с²", SAT + "C3"),
        ("mu", "Гравитационный параметр Земли μЗ", None, "км³/с²", 1e9, "м³/с²", SAT + "C4"),
        ("mu_m", "Гравитационный параметр Луны μЛ", None, "км³/с²", 1e9, "м³/с²", SAT + "C5"),
        ("Re", "Средний радиус Земли", None, "км", 1e3, "м", SAT + "C6"),
        ("Rm", "Средний радиус Луны", None, "км", 1e3, "м", SAT + "C7"),
        ("w", "Угловая скорость Земли", None, "рад/с", 1, "рад/с", SAT + "C8"),
        ("Rsoi", "Радиус сферы действия Луны", None, "км", 1e3, "м", SAT + "C10"),
        ("T0", "Температура у поверхности Земли", None, "К", 1, "К", SAT + "C14"),
        ("a0", "Скорость звука у поверхности Земли", None, "м/с", 1, "м/с", SAT + "C16"),
        ("D", "Среднее расстояние Земля - Луна", None, "км", 1e3, "м", SAT + "C17"),
        ("h_orb", "Высота круговой орбиты CSM у Луны", None, "км", 1e3, "м", SAT + "F15 (периселений расчёта Земля -> Луна)"),
        ("t0", "Старт Saturn V, UTC", None, "дата", 1, "дата", SAT + "F7 + F8"),
    ]),
    ("2. Взлётная ступень лунного модуля «Eagle»", [
        ("m_lm", "Масса при старте с Луны", 10821, "фунт", LB, "кг", "Казаков и др., Инж. журнал, 2022 (по данным NASA)"),
        ("F_aps", "Тяга двигателя APS", 3500, "фунт-сила", LBF, "Н", "Ascent Propulsion System"),
        ("isp_aps", "Удельный импульс APS", 311, "с", 1, "с", "Ascent Propulsion System"),
        ("t_vert", "Вертикальный подъём", 10, "с", 1, "с", BN),
        ("lat_ls", "Широта места посадки", 0.674, "град", 1, "град", "База Спокойствия, 0°40′27″ с. ш."),
        ("T_moon", "Период вращения Луны (сидерический)", 27.321661, "сут", 86400, "с", "справочник"),
        ("h_ins", "Высота в момент выключения двигателя - цель", 60085, "фут", FT, "м", BN),
        ("vr_ins", "Радиальная скорость при выключении - цель", 32.2, "фут/с", FT, "м/с", BN),
        ("apo_ins", "Апоцентр начальной орбиты - цель", 47.3, "мор. миля", NMI, "м", MR),
        ("peri_ins", "Перицентр начальной орбиты (факт)", 9.5, "мор. миля", NMI, "м", MR),
        ("t_aps", "Время работы APS (факт)", 435, "с", 1, "с", BN + ": 7 мин 15 с"),
        ("dv_aps", "Характеристическая скорость (план)", 6060, "фут/с", FT, "м/с", BN),
        ("m_lm_orb", "Масса на орбите (план)", 5894, "фунт", LB, "кг", FP),
        ("get_lift", "Старт с Луны (факт), GET", "124:22:00.8", "ч:мин:с", None, "с", MR),
    ]),
    ("3. Сближение и стыковка (коэллиптическая схема)", [
        ("dH", "Разность высот коэллиптических орбит ΔH", 15, "мор. миля", NMI, "м", MR),
        ("E_tpi", "Угол визирования CSM при TPI", 26.6, "град", 1, "град", MR),
        ("w_tpi", "Угловая дальность перехвата TPI -> встреча", 130, "град", 1, "град", MR),
        ("get_csi", "Манёвр CSI (факт), GET", "125:19:36.0", "ч:мин:с", None, "с", MR),
        ("get_cdh", "Манёвр CDH (факт), GET", "126:17:49.6", "ч:мин:с", None, "с", MR),
    ]),
    ("4. CSM «Columbia»: импульс отлёта к Земле (TEI)", [
        ("m_csm", "Масса CSM перед TEI", 36111.4, "фунт", LB, "кг", FP),
        ("F_sps", "Тяга двигателя SPS", 20880, "фунт-сила", LBF, "Н", DA),
        ("isp_sps", "Удельный импульс SPS", 313.8, "с", 1, "с", DA),
        ("get_tei", "Включение SPS на TEI (факт), GET", "135:23:42.3", "ч:мин:с", None, "с", MR),
        ("t_sps", "Время работы SPS на TEI (факт)", 151.41, "с", 1, "с", "NASA SP-4029: 135:23:42,28 -> 135:26:13,69"),
        ("dv_tei", "Импульс TEI (план)", 3292.7, "фут/с", FT, "м/с", FP),
        ("dv_mcc", "Коррекция MCC-5 на перелёте (факт)", 4.8, "фут/с", FT, "м/с", MR),
    ]),
    ("5. Командный модуль: вход в атмосферу", [
        ("get_ei", "Вход в атмосферу (факт), GET - цель", "195:03:05.7", "ч:мин:с", None, "с", MR),
        ("h_ei", "Условная граница атмосферы", 400000, "фут", FT, "м", MR),
        ("gam_ei", "Угол входа (инерц.) - цель", -6.52, "град", 1, "град", EPA),
        ("v_ei", "Скорость входа (инерц., факт)", 36194.4, "фут/с", FT, "м/с", EPA),
        ("az_ei", "Азимут траектории на входе", 50.18, "град", 1, "град", EPA),
        ("lat_ei", "Широта точки входа", -3.19, "град", 1, "град", EPA),
        ("m_cm", "Масса CM на входе", 12250, "фунт", LB, "кг", "Apollo CSM, масса CM"),
        ("d_cm", "Диаметр миделя CM", 3.91, "м", 1, "м", "Apollo CM"),
        ("K_cm", "Аэродинамическое качество K = L/D", 0.30, "-", 1, "-", "допущение (по данным Apollo 0,30-0,37)"),
        ("Rn", "Радиус сферического днища", 4.69, "м", 1, "м", "184,8 дюйма; для теплового потока"),
        ("range", "Дальность от входа до приводнения - цель", 1500, "мор. миля", NMI, "м", MR),
        ("n1", "Перегрузка, 1-й пик (факт)", 6.5, "g", 1, "g", MR),
        ("n2", "Перегрузка, 2-й пик (факт)", 6.0, "g", 1, "g", MR),
        ("get_spl", "Приводнение (факт), GET", "195:18:35.0", "ч:мин:с", None, "с", MR + "; 13°19′ с. ш., 169°09′ з. д."),
    ]),
    ("6. Парашютная система", [
        ("h_dr", "Ввод тормозных парашютов", 24000, "фут", FT, "м", ELS),
        ("n_dr", "Тормозные парашюты: число", 2, "шт", 1, "шт", ELS),
        ("d_dr", "Тормозные парашюты: диаметр", 16.5, "фут", FT, "м", ELS),
        ("cx_dr", "Тормозной купол: Cx", 0.55, "-", 1, "-", "допущение (конический ленточный купол)"),
        ("fill_dr", "Время наполнения тормозных", 3, "с", 1, "с", "допущение"),
        ("h_mn", "Ввод основных парашютов", 10000, "фут", FT, "м", ELS),
        ("n_mn", "Основные парашюты: число", 3, "шт", 1, "шт", ELS),
        ("d_mn", "Основные парашюты: диаметр", 83.5, "фут", FT, "м", ELS),
        ("cx_mn", "Основной купол: Cx (в связке из трёх)", 0.70, "-", 1, "-", "допущение"),
        ("fill_mn", "Время раскрытия основных (с рифлением)", 10, "с", 1, "с", "допущение"),
        ("m_spl", "Масса CM на парашютах (посадочная)", 4932, "кг", 1, "кг", "Apollo 11: 10 873 фунта"),
        ("v_spl", "Скорость приводнения (факт)", 31, "фут/с", FT, "м/с", ELS),
    ]),
]
# Cx(M) командного модуля и атмосфера: таблицы справа на листе исходных данных
CX_TABLE = [(0, 0.80), (0.8, 0.80), (2, 1.30), (1000, 1.30)]
ATM_TABLE = [(0, 288.15, 1.225), (5, 255.68, 0.73643), (10, 223.25, 0.41351), (11, 216.77, 0.3648),
             (15, 216.65, 0.19475), (20, 216.65, 0.08891), (25, 221.55, 0.040084), (30, 226.51, 0.01841),
             (32, 228.49, 0.013555), (35, 236.51, 0.0084634), (40, 250.35, 0.0039957), (45, 264.16, 0.0019663),
             (47, 269.68, 0.0014965), (50, 270.65, 0.0010269), (51, 270.65, 0.0009069), (55, 260.77, 0.0005681),
             (60, 247.02, 0.00030968), (65, 233.29, 0.00016321), (70, 219.58, 8.2828e-05), (71, 216.85, 7.1965e-05),
             (75, 208.4, 3.9921e-05), (80, 198.64, 1.8458e-05), (85, 188.89, 8.2194e-06), (86, 186.87, 6.958e-06),
             (90, 186.87, 3.416e-06), (100, 195.08, 5.604e-07), (110, 240.0, 9.708e-08), (120, 360.0, 2.222e-08),
             (130, 469.27, 8.152e-09)]

# --------------------------------------------------------------------------------------------------
# Исходные данные для KSP: те же ключи; значения - из записи полёта ksp/logs/2026-12-07_01-38-53
# (events.csv, telemetry.csv, vessel_start.json) и из автопилота. Время - от отрыва от стола (MET).
# --------------------------------------------------------------------------------------------------
LOG = "ksp/logs/2026-12-07_01-38-53/"
EV, TL, VS, AP = LOG + "events.csv", LOG + "telemetry.csv", LOG + "vessel_start.json", "автопилот saturn_v_apollo11.py"
SAT_K = "Saturn-V_TLI_KSP.xlsx «Данные для расчетов»!"
INPUTS_KSP = [
    ("1. Общие константы - из расчёта Кербин -> Муна (обновляются при каждом запуске)", [
        ("g0", "Ускорение g0 (пересчёт Iуд в расход)", None, "м/с²", 1, "м/с²", SAT_K + "C3"),
        ("mu", "Гравитационный параметр Кербина μК", None, "км³/с²", 1e9, "м³/с²", SAT_K + "C4"),
        ("mu_m", "Гравитационный параметр Муны μМ", None, "км³/с²", 1e9, "м³/с²", SAT_K + "C5"),
        ("Re", "Радиус Кербина", None, "км", 1e3, "м", SAT_K + "C6"),
        ("Rm", "Радиус Муны", None, "км", 1e3, "м", SAT_K + "C7"),
        ("w", "Угловая скорость Кербина", None, "рад/с", 1, "рад/с", SAT_K + "C8"),
        ("Rsoi", "Радиус сферы действия Муны", None, "км", 1e3, "м", SAT_K + "C10"),
        ("T0", "Температура у поверхности Кербина", None, "К", 1, "К", SAT_K + "C14"),
        ("a0", "Скорость звука у поверхности Кербина", None, "м/с", 1, "м/с", SAT_K + "C16"),
        ("D", "Радиус орбиты Муны", None, "км", 1e3, "м", SAT_K + "C17"),
        ("h_orb", "Высота круговой орбиты CSM у Муны", None, "км", 1e3, "м", SAT_K + "F15 (" + AP + ": LUNAR_ALT)"),
        ("t0", "Отрыв от стола, UT игры", None, "с", 1, "с", SAT_K + "F7"),
    ]),
    ("2. Взлётная ступень LM «Eagle» (Spark + M.E.M.)", [
        ("m_lm", "Масса при старте с Муны", 2178, "кг", 1, "кг", EV + ": отделение посадочной ступени, T+104 468 с"),
        ("F_aps", "Тяга двигателя 48-7S «Spark»", 20, "кН", 1e3, "Н", VS),
        ("isp_aps", "Удельный импульс в вакууме", 320, "с", 1, "с", VS),
        ("t_vert", "Вертикальный подъём", 6, "с", 1, "с", TL + ": тангаж уходит от вертикали"),
        ("lat_ls", "Широта места посадки", 0.1277, "град", 1, "град", "saturn_v_state.json (land_site)"),
        ("h_ls", "Высота места посадки над средним радиусом", 2576, "м", 1, "м", TL + " (горы Муны)"),
        ("T_moon", "Период вращения Муны (сидерический)", 138984.38, "с", 1, "с", VS),
        ("h_ins", "Высота в момент выключения двигателя - цель", 7475, "м", 1, "м", TL + ": T+104 530,5 с"),
        ("vr_ins", "Радиальная скорость при выключении - цель", 92.0, "м/с", 1, "м/с", TL),
        ("apo_ins", "Апоцентр начальной орбиты - цель", 15.003, "км", 1e3, "м", TL + " (" + AP + ": LM_ORBIT_ALT 15 км)"),
        ("peri_ins", "Перицентр начальной орбиты (факт)", -106.953, "км", 1e3, "м", TL + ": до довыведения в апоцентре"),
        ("t_aps", "Время работы двигателя (факт)", 61.41, "с", 1, "с", EV + ": T+104 469,1 -> 104 530,5"),
        ("dv_aps", "Характеристическая скорость (факт)", 546.0, "м/с", 1, "м/с", "Iуд·g0·ln(2178 / 1830,2)"),
        ("m_lm_orb", "Масса после выключения (факт)", 1830.2, "кг", 1, "кг", TL),
        ("get_lift", "Старт с Муны (факт), MET", "29:01:08.26", "ч:мин:с", None, "с", EV),
    ]),
    ("3. Сближение и стыковка (коэллиптическая схема Apollo в параметрах Муны)", [
        ("dH", "Разность высот орбит CSM и LM ΔH", 15, "км", 1e3, "м", AP + ": LUNAR_ALT 30 км - LM_ORBIT_ALT 15 км"),
        ("E_tpi", "Угол визирования CSM при TPI", 26.6, "град", 1, "град", "как у Apollo 11 (MSC-00171)"),
        ("w_tpi", "Угловая дальность перехвата TPI -> встреча", 130, "град", 1, "град", "как у Apollo 11 (MSC-00171)"),
        ("get_csi", "1-й манёвр CSM при сближении (факт), MET", "29:17:48.92", "ч:мин:с", None, "с",
         EV + "; в KSP сближение выполняла CSM, а не LM"),
        ("get_cdh", "2-й манёвр CSM при сближении (факт), MET", "29:19:19.84", "ч:мин:с", None, "с", EV),
    ]),
    ("4. CSM «Columbia»: импульс отлёта к Кербину (TEI)", [
        ("m_csm", "Масса CSM перед TEI", 11189, "кг", 1, "кг", EV + ": T+108 756 с"),
        ("F_sps", "Тяга RE-J10 «Wolfhound»", 375, "кН", 1e3, "Н", VS),
        ("isp_sps", "Удельный импульс в вакууме", 380, "с", 1, "с", VS),
        ("get_tei", "Включение двигателя на TEI (факт), MET", "30:12:36.08", "ч:мин:с", None, "с", EV),
        ("t_sps", "Время работы на TEI (факт)", 15.54, "с", 1, "с", EV + ": T+108 756,1 -> 108 771,6"),
        ("dv_tei", "Импульс TEI (факт)", 499.3, "м/с", 1, "м/с", "Iуд·g0·ln(11 189 / 9 786); в полёте TEI - с орбиты 14,7 км"),
        ("dv_mcc", "Коррекция на перелёте (факт)", 10.9, "м/с", 1, "м/с", EV + ": T+118 967 с"),
    ]),
    ("5. Командный модуль Mk1-3: вход в атмосферу", [
        ("get_ei", "Вход в атмосферу (факт), MET - цель", "35:29:22.96", "ч:мин:с", None, "с", EV + ": sub_orbital -> flying"),
        ("h_ei", "Граница атмосферы Кербина", 70, "км", 1e3, "м", VS),
        ("gam_ei", "Угол входа (инерц.) - цель", -12.30, "град", 1, "град", TL + ": на высоте 70 км"),
        ("v_ei", "Скорость входа (инерц., факт)", 3170.3, "м/с", 1, "м/с", TL),
        ("az_ei", "Азимут траектории на входе", 270, "град", 1, "град", TL + ": полёт на запад, против вращения Кербина"),
        ("lat_ei", "Широта точки входа", -2.344, "град", 1, "град", TL),
        ("m_cm", "Масса CM на входе", 4378.5, "кг", 1, "кг", TL),
        ("d_cm", "Диаметр миделя CM", 2.5, "м", 1, "м", "Mk1-3 + теплозащита 2,5 м"),
        ("K_cm", "Аэродинамическое качество K = L/D", 0.0, "-", 1, "-", "в KSP у капсулы подъёмной силы практически нет"),
        ("Rn", "Радиус днища (для теплового потока)", 2.5, "м", 1, "м", "допущение"),
        ("h_split", "Конец 1-го участка входа", 35, "км", 1e3, "м", AP + ": ENTRY_PERI - условный перицентр"),
        ("range", "Дальность от входа до посадки (факт)", 459.1, "км", 1e3, "м", TL + ": по широте и долготе"),
        ("n1", "Перегрузка выше 35 км (факт)", 1.84, "g", 1, "g", TL),
        ("n2", "Перегрузка ниже 35 км, до парашютов (факт)", 2.74, "g", 1, "g", TL + ": на высоте 21,7 км"),
        ("get_spl", "Посадка (факт), MET", "35:37:47.38", "ч:мин:с", None, "с", EV + ": touchdown"),
    ]),
    ("6. Парашюты: 3 × Mk2-R (раскрытие в два этапа)", [
        ("h_dr", "Частичное раскрытие (semi-deploy)", 6477, "м", 1, "м", TL + ": скачок силы сопротивления, T+128 012 с"),
        ("n_dr", "Частично раскрытые купола: число", 3, "шт", 1, "шт", VS),
        ("d_dr", "Частично раскрытый купол: эквивалентный диаметр", 1.10, "м", 1, "м",
         "из Cx·S = 1,55 м² (telemetry.csv: X/q минус капсула) при Cx = 0,55"),
        ("cx_dr", "Частично раскрытый купол: Cx", 0.55, "-", 1, "-", "допущение"),
        ("fill_dr", "Время частичного раскрытия", 0.7, "с", 1, "с", TL),
        ("h_mn", "Полное раскрытие", 1889, "м", 1, "м", TL + " (" + AP + ": CHUTE_FULL_ALT 1500 м над грунтом)"),
        ("n_mn", "Купола: число", 3, "шт", 1, "шт", VS),
        ("d_mn", "Полностью раскрытый купол: эквивалентный диаметр", 39.8, "м", 1, "м",
         "из Cx·S = 2 617 м² (telemetry.csv) при Cx = 0,70: в KSP купола условные"),
        ("cx_mn", "Купол: Cx", 0.70, "-", 1, "-", "допущение"),
        ("fill_mn", "Время полного раскрытия", 2.5, "с", 1, "с", TL),
        ("m_spl", "Масса CM на парашютах", 4098.8, "кг", 1, "кг", TL + ": абляционный слой частично выгорел"),
        ("v_spl", "Скорость посадки (факт)", 5.28, "м/с", 1, "м/с", TL),
        ("h_gnd", "Высота места посадки над уровнем моря", 452, "м", 1, "м", TL + ": посадка на сушу"),
        ("n_chute", "Перегрузка при полном раскрытии (факт)", 10.5, "g", 1, "g", TL),
    ]),
]
# Cx(M) капсулы Mk1-3 с теплозащитой: X / (q·S), S = π·2,5²/4, медиана по интервалам M (telemetry.csv, до парашютов)
CX_TABLE_KSP = [(0, 0.642), (0.82, 0.642), (0.91, 0.833), (0.98, 1.55), (1.12, 2.92), (1.30, 2.875), (1.55, 2.478),
                (1.95, 1.855), (2.59, 1.816), (3.5, 1.806), (4.54, 1.824), (5.52, 1.848), (6.5, 1.972), (7.5, 2.167),
                (8.51, 2.378), (9.48, 2.538), (10.51, 2.62), (1000, 2.62)]


def ksp_atmosphere(book):
    """(h км, T, ρ) атмосферы Кербина - с листа «Данные для расчетов» KSP-книги Кербин -> Муна (столбцы T..W).
    Плотность на верхней границе (70 км) в игре 0; для логарифмической интерполяции взято 1e-9."""
    d = load_workbook(book)["Данные для расчетов"]
    out, r = [], 3
    while d[f"T{r}"].value is not None:
        h, rho, T = d[f"T{r}"].value, d[f"V{r}"].value, d[f"W{r}"].value
        out.append((h, T, rho if rho > 0 else 1e-9))
        r += 1
    return out


if KSP:
    INPUTS, CX_TABLE = INPUTS_KSP, CX_TABLE_KSP
    ATM_TABLE = ksp_atmosphere(SRC)
TAB_ROW = 4  # первая строка таблиц (под заголовками)
ATM_COLS, CX_COLS = ("I", "J", "K"), ("M", "N")


def get_s(text):
    """'124:22:00.8' -> секунды."""
    h, m, s = re.match(r"\s*(\d+):(\d+):([\d.,]+)", str(text)).groups()
    return int(h) * 3600 + int(m) * 60 + float(s.replace(",", "."))


def num(v):
    """'7,292115*10^-5' -> 7.292115e-05 (как в saturn_tli.py)"""
    return float(str(v).replace(",", ".").replace("*10^", "e")) if isinstance(v, str) else float(v)


# ==================================================================================================
# Исходные данные
# ==================================================================================================
def layout():
    """Адреса строк исходных данных: {ключ: номер строки}."""
    rows, r = {}, 3
    for title, items in INPUTS:
        r += 2  # заголовок группы + шапка
        for item in items:
            rows[item[0]] = r
            r += 1
        r += 1
    return rows


ROWS = layout()
X = {k: f"{I_}$B${r}" for k, r in ROWS.items()}  # ссылки для формул
ATM = [f"{I_}${c}${TAB_ROW}:${c}${TAB_ROW + len(ATM_TABLE) - 1}" for c in ATM_COLS]
CXT = [f"{I_}${c}${TAB_ROW}:${c}${TAB_ROW + len(CX_TABLE) - 1}" for c in CX_COLS]


def write_inputs(wb, shared):
    """Создаёт (или обновляет) лист исходных данных. shared - значения из книги Земля -> Луна."""
    new = IN not in wb
    ws = wb.create_sheet(IN, 0) if new else wb[IN]
    if new:
        ws["A1"] = ("Исходные данные участка Муна -> Кербин (KSP). Синие значения в столбце D можно менять; столбец B (СИ) - формулы."
                    if KSP else "Исходные данные участка Луна -> Земля. Синие значения в столбце D можно менять; столбец B (СИ) - формулы.")
        ws["A1"].font = Font(name="Arial", size=12, bold=True)
        r = 3
        for title, items in INPUTS:
            ws.cell(r, 1, title).font = Font(name="Arial", size=11, bold=True)
            ws.cell(r, 1).fill = HEAD
            ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=7)
            for i, h in enumerate(("Параметр", "Значение, СИ", "Ед. СИ", "В источнике", "Ед. источника", "Множитель", "Источник / примечание")):
                c = ws.cell(r + 1, 1 + i, h)
                c.font, c.alignment = Font(name="Arial", size=10, bold=True), Alignment(horizontal="center", wrap_text=True)
                c.border = Border(top=THIN, bottom=THIN, left=THIN, right=THIN)
            r += 2
            for key, label, val, unit, factor, si, src in items:
                ws.cell(r, 1, label)
                ws.cell(r, 3, si)
                ws.cell(r, 4, val)
                ws.cell(r, 5, unit)
                ws.cell(r, 6, factor)
                ws.cell(r, 7, src)
                r += 1
            r += 1
        # таблицы
        ws.cell(TAB_ROW - 2, 9, "Атмосфера Кербина (из игры, kRPC)" if KSP else "Атмосфера: ГОСТ 4401-81 / US-76").font = Font(name="Arial", size=11, bold=True)
        ws.cell(TAB_ROW - 2, 13, "Cx(M) капсулы Mk1-3 (по telemetry.csv)" if KSP else "Cx(M) командного модуля (оценка)").font = Font(name="Arial", size=11, bold=True)
        for c, h in zip("IJKMN", ("h, км", "T, К", "ρ, кг/м³", "Число M", "Cx")):
            ws[f"{c}{TAB_ROW - 1}"] = h
            ws[f"{c}{TAB_ROW - 1}"].font = Font(name="Arial", size=10, bold=True)
        for i, (h, T, rho) in enumerate(ATM_TABLE):
            for c, v in zip(ATM_COLS, (h, T, rho)):
                ws[f"{c}{TAB_ROW + i}"] = v
        for i, (m, cx) in enumerate(CX_TABLE):
            for c, v in zip(CX_COLS, (m, cx)):
                ws[f"{c}{TAB_ROW + i}"] = v
        ws.cell(TAB_ROW + len(ATM_TABLE) + 1, 9, "Плотность интерполируется по логарифму, температура - линейно")
        for c, w in dict(A=54, B=20, C=9, D=20, E=13, F=12, G=60, H=3, I=8, J=9, K=12, L=3, M=9, N=8).items():
            ws.column_dimensions[c].width = w
        ws.freeze_panes = "A3"
    # общие константы - всегда из книги Земля -> Луна
    for key, v in shared.items():
        ws.cell(ROWS[key], 4, v)
    # столбец B и оформление
    for title, items in INPUTS:
        for key, label, val, unit, factor, si, src in items:
            r = ROWS[key]
            d = ws.cell(r, 4).value
            if key == "t0":
                fmt = "0.00" if KSP else "dd.mm.yyyy hh:mm:ss"
                ws.cell(r, 2, f"=D{r}").number_format = fmt
                ws.cell(r, 4).number_format = fmt
            elif factor is None:  # полётное время ч:мин:с
                h, m, s = re.match(r"\s*(\d+):(\d+):([\d.,]+)", str(d)).groups()
                ws.cell(r, 2, f"={int(h)}*3600+{int(m)}*60+{float(s.replace(',', '.'))}").number_format = "0.0"
            else:
                v = abs(num(d) * factor)
                ws.cell(r, 2, f"=D{r}*F{r}").number_format = "0.000000E+00" if 0 < v < 0.01 or v >= 1e8 else "General"
            for c in range(1, 8):
                cell = ws.cell(r, c)
                cell.border = Border(top=THIN, bottom=THIN, left=THIN, right=THIN)
                if c != 4:
                    cell.font = FONT
                cell.alignment = Alignment(vertical="center", wrap_text=c in (1, 7), horizontal="center" if c in (3, 5, 6) else None)
            ws.cell(r, 4).font = BLUE if key not in SHARED and key != "t0" else FONT
    for r in range(TAB_ROW, TAB_ROW + len(ATM_TABLE)):
        for c in ATM_COLS:
            ws[f"{c}{r}"].font = BLUE
            ws[f"{c}{r}"].border = Border(top=THIN, bottom=THIN, left=THIN, right=THIN)
    for r in range(TAB_ROW, TAB_ROW + len(CX_TABLE)):
        for c in CX_COLS:
            ws[f"{c}{r}"].font = BLUE
            ws[f"{c}{r}"].border = Border(top=THIN, bottom=THIN, left=THIN, right=THIN)
    return ws


def read_shared(path):
    """Общие константы из книги Земля -> Луна."""
    d = load_workbook(path)[SRC_SHEET]
    out = {k: num(d[a].value) for k, a in SHARED.items()}
    f7, f8 = d["F7"].value, d["F8"].value
    if isinstance(f7, (int, float)):  # KSP: время старта - UT игры в секундах
        out["t0"] = float(f7)
        return out
    out["t0"] = datetime.combine(f7.date() if isinstance(f7, datetime) else f7, f8 if isinstance(f8, dtime) else dtime(0))
    return out


def read_inputs(ws):
    p = {}
    for title, items in INPUTS:
        for key, label, val, unit, factor, si, src in items:
            d = ws.cell(ROWS[key], 4).value
            assert d is not None, f"нет исходного значения: «{IN}»!D{ROWS[key]} ({label})"
            p[key] = d if key == "t0" else get_s(d) if factor is None else num(d) * factor
    p["atm_h"] = [ws[f"I{r}"].value * 1e3 for r in range(TAB_ROW, TAB_ROW + len(ATM_TABLE))]
    p["atm_T"] = [ws[f"J{r}"].value for r in range(TAB_ROW, TAB_ROW + len(ATM_TABLE))]
    p["atm_lnr"] = [log(ws[f"K{r}"].value) for r in range(TAB_ROW, TAB_ROW + len(ATM_TABLE))]
    p["cx_m"] = [ws[f"M{r}"].value for r in range(TAB_ROW, TAB_ROW + len(CX_TABLE))]
    p["cx"] = [ws[f"N{r}"].value for r in range(TAB_ROW, TAB_ROW + len(CX_TABLE))]
    # производные величины (те же формулы - в разделе 1 листа «Расчет Луна-Земля»)
    p["r_orb"] = p["Rm"] + p["h_orb"]
    p["v_orb"] = sqrt(p["mu_m"] / p["r_orb"])
    p["v_rot_m"] = -2 * pi / p["T_moon"] * (p["Rm"] + p.get("h_ls", 0.0)) * cos(radians(p["lat_ls"]))  # орбиты - против вращения Луны
    p["mdot_aps"] = p["F_aps"] / (p["isp_aps"] * p["g0"])
    p["mdot_sps"] = p["F_sps"] / (p["isp_sps"] * p["g0"])
    p["inc"] = acos(cos(radians(p["lat_ei"])) * sin(radians(p["az_ei"])))  # cos i = cos φ · sin A, как в saturn_tli
    p["wp"] = p["w"] * cos(p["inc"])
    p["S_cm"] = pi * p["d_cm"] ** 2 / 4
    p["cxs_dr"] = p["n_dr"] * p["cx_dr"] * pi * p["d_dr"] ** 2 / 4
    p["cxs_mn"] = p["n_mn"] * p["cx_mn"] * pi * p["d_mn"] ** 2 / 4
    p["r_ei"] = p["Re"] + p["h_ei"]
    p["vm"] = sqrt((p["mu"] + p["mu_m"]) / p["D"])
    p["n_moon"] = p["vm"] / p["D"]
    return p


# ==================================================================================================
# Разностная схема (та же, что в saturn_tli.py)
# ==================================================================================================
def fly(p, derive, state, s, phases, mdot):
    """phases: [(имя, режим, длительность, число шагов, параметры)]. Возвращает [(участок, строки)]."""
    out = []
    for k, (name, mode, dur, n, par) in enumerate(phases):
        s = dict(s)
        if "on_start" in par:
            par["on_start"](s)
        rows = [derive(p, s, mode, par)]
        dt = dur / n
        for i in range(n):
            a, b = rows[-1], rows[-2] if i else None
            y = [a[c] + dt * (1.5 * fa - 0.5 * fb if b else fa) for c, fa, fb in zip(state, a["f"], b["f"] if b else a["f"])]
            s = dict(zip(state, y), B=a["B"] + dt, G=a["G"] - mdot(mode) * dt)
            rows.append(derive(p, s, mode, par))
        out.append(((name, mode, dur, n, par), rows))
        s = {c: rows[-1][c] for c in ("B", "G") + state}
    return out


def osc(mu, r, vr, vt):
    """Оскулирующая орбита: энергия, момент, эксцентриситет, полуось."""
    E = (vr * vr + vt * vt) / 2 - mu / r
    h = r * vt
    e = sqrt(max(0.0, 1 + 2 * E * h * h / mu ** 2))
    return E, h, e, -mu / (2 * E)


# --------------------------- 1. Взлёт с Луны ------------------------------------------------------
A_STATE = ("C", "D", "E", "F", "Q", "R")


def derive_ascent(p, s, mode, par):
    t, r, phi, vr, vt, m = (s[c] for c in "BCDEFG")
    th = pi / 2 if mode == "vert" else radians(par["a"] + par["b"] * (t - p["t_vert"]))
    F, g, V = p["F_aps"], p["mu_m"] / r ** 2, hypot(vr, vt)
    E, h, e, a = osc(p["mu_m"], r, vr, vt)
    s.update(H=(r - p["Rm"]) / 1e3, I=th, J=F, K=g, N=V,
             L=F * sin(th) / m - g + vt ** 2 / r, M=F * cos(th) / m - vr * vt / r,
             O=degrees(atan2(vr, vt)), P=degrees(th), S=F / (m * p["g0"]),
             T=(a * (1 + e) - p["Rm"]) / 1e3, U=(a * (1 - e) - p["Rm"]) / 1e3, V=p["Rm"] * phi / 1e3)
    s["f"] = (vr, vt / r, s["L"], s["M"], F / m, g * (1 if V < 1e-9 else vr / V))
    return s


def ascent(p, par):
    s = dict(B=0.0, C=p["Rm"] + p.get("h_ls", 0.0), D=0.0, E=0.0, F=p["v_rot_m"], G=p["m_lm"], Q=0.0, R=0.0)
    ph = [("Вертикальный подъём", "vert", p["t_vert"], 10, par),
          ("Выведение: тангаж = a + b·(t - t верт)", "lin", par["t2"], 430, par)]
    return fly(p, derive_ascent, A_STATE, s, ph, lambda m: p["mdot_aps"])


def solve_ascent(p):
    def res(x):
        y = ascent(p, dict(a=x[0], b=x[1], t2=x[2]))[-1][1][-1]
        return [y["H"] - p["h_ins"] / 1e3, (y["E"] - p["vr_ins"]) / 10, y["T"] - p["apo_ins"] / 1e3]

    guesses = [[40.0, -0.1, 425.0]]  # Apollo 11
    if KSP:  # тангаж от 60° до горизонта за время работы двигателя (факт)
        t2 = p["t_aps"] - p["t_vert"]
        guesses = [[a, -a / t2, t2] for a in (60.0, 45.0, 30.0, 75.0)]
    for x0 in guesses:
        x, _, ok, msg = fsolve(res, x0, full_output=True)
        if ok == 1 and max(abs(v) for v in res(x)) < 1e-6:
            break
    assert ok == 1 and max(abs(v) for v in res(x)) < 1e-6, "взлёт с Луны не сошёлся: " + msg
    return dict(a=x[0], b=x[1], t2=x[2])


# --------------------------- 2. Сближение ---------------------------------------------------------
def kepler_t(mu, a, e, nu):
    """Время от перицентра до истинной аномалии nu (эллипс)."""
    E = 2 * atan2(sqrt(1 - e) * sin(nu / 2), sqrt(1 + e) * cos(nu / 2))
    return sqrt(a ** 3 / mu) * (E - e * sin(E))


def rendezvous(p, peri, apo):
    mu, R = p["mu_m"], p["Rm"]
    r_p, r_a, r_c = R + peri, R + apo, p["r_orb"]
    r_l = r_c - p["dH"]
    vis = lambda r, a: sqrt(mu * (2 / r - 1 / a))
    out = dict(r_p=r_p, r_a=r_a, r_l=r_l, a0=(r_p + r_a) / 2, a1=(r_l + r_a) / 2)
    out["dv_csi"] = vis(r_a, out["a1"]) - vis(r_a, out["a0"])
    out["dv_cdh"] = sqrt(mu / r_l) - vis(r_l, out["a1"])
    E = radians(p["E_tpi"])
    out["phi"] = fsolve(lambda f: r_c * cos(f[0]) - r_l - tan(E) * r_c * sin(f[0]), [0.1])[0]
    th = radians(p["w_tpi"])
    out["tof"] = (th - out["phi"]) / sqrt(mu / r_c ** 3)

    def arrive(v):  # конечная точка перехвата по формулам конического сечения
        vr, vt = v
        En, h, e, a = osc(mu, r_l, vr, vt)
        pp = h * h / mu
        nu0 = atan2(vr * h / mu, pp / r_l - 1)  # e·sin ν = vr·h/μ, e·cos ν = p/r - 1
        nu1 = nu0 + th
        r1 = pp / (1 + e * cos(nu1))
        t = kepler_t(mu, a, e, nu1) - kepler_t(mu, a, e, nu0)
        return r1, t, h, e, nu1, pp

    def res(v):
        r1, t, *_ = arrive(v)
        return [(r1 - r_c) / 1e3, (t - out["tof"]) / 60]

    v = fsolve(res, [3.0, sqrt(mu / r_l) * 1.003], xtol=1e-12)
    r1, t, h, e, nu1, pp = arrive(v)
    out.update(vr_tpi=v[0], vt_tpi=v[1], dv_tpi=hypot(v[0], v[1] - sqrt(mu / r_l)))
    vr1, vt1 = mu / h * e * sin(nu1), h / r1
    out["dv_br"] = hypot(vr1, vt1 - sqrt(mu / r_c))
    return out


# --------------------------- 3. Импульс TEI и перелёт ---------------------------------------------
T_STATE = ("C", "D", "E", "F", "P", "Q")


def derive_tei(p, s, mode, par):
    t, r, phi, vr, vt, m = (s[c] for c in "BCDEFG")
    th, F, g, V = atan2(vr, vt), p["F_sps"], p["mu_m"] / r ** 2, hypot(vr, vt)
    s.update(H=(r - p["Rm"]) / 1e3, I=th, J=F, K=g, N=V, L=F * sin(th) / m - g + vt ** 2 / r,
             M=F * cos(th) / m - vr * vt / r, O=degrees(th))
    s["f"] = (vr, vt / r, s["L"], s["M"], F / m, g * vr / V)
    return s


def tei_burn(p, tb):
    s = dict(B=0.0, C=p["r_orb"], D=0.0, E=0.0, F=p["v_orb"], G=p["m_csm"], P=0.0, Q=0.0)
    return fly(p, derive_tei, T_STATE, s, [("TEI: тяга по скорости", "pro", tb, 150, {})], lambda m: p["mdot_sps"])


def hyp_t(mu, a, e, nu):
    """Время от перицентра (гипербола, a > 0 - действительная полуось)."""
    F = 2 * atanh(sqrt((e - 1) / (e + 1)) * tan(nu / 2))
    return sqrt(a ** 3 / mu) * (e * sinh(F) - F), F


def return_conic(p, cut, lam, ellipse_only=False):
    """Сопряжённые конические сечения на обратном пути. cut - состояние в момент выключения SPS (СИ)."""
    mum, mu, Rs, D = p["mu_m"], p["mu"], p["Rsoi"], p["D"]
    r, vr, vt = cut
    q = {}
    # гипербола относительно Луны
    q["E2"] = (vr * vr + vt * vt) / 2 - mum / r
    q["h2"] = r * vt
    q["e2"] = sqrt(1 + 2 * q["E2"] * q["h2"] ** 2 / mum ** 2)
    q["p2"] = q["h2"] ** 2 / mum
    q["a2"] = mum / (2 * q["E2"])
    q["nu_c"] = atan2(vr * q["h2"] / mum, q["p2"] / r - 1)
    q["nu_x"] = acos((q["p2"] / Rs - 1) / q["e2"])
    tc, q["F_c"] = hyp_t(mum, q["a2"], q["e2"], q["nu_c"])
    tx, q["F_x"] = hyp_t(mum, q["a2"], q["e2"], q["nu_x"])
    q["t_soi"] = tx - tc
    q["v2"] = sqrt(2 * (q["E2"] + mum / Rs))
    q["dlt"] = asin(q["h2"] / (Rs * q["v2"]))  # угол вектора скорости к радиусу на границе сферы действия
    # точка выхода: угол λ2 при Луне от направления на Землю (в сторону, противоположную движению Луны)
    th2 = pi + radians(lam)
    ux, uy = cos(th2), sin(th2)
    q["x3"], q["y3"] = D + Rs * ux, Rs * uy
    # орбита у Луны - против часовой стрелки не идёт: движение по часовой (ретроградное)
    q["v2x"] = q["v2"] * (cos(q["dlt"]) * ux + sin(q["dlt"]) * uy)
    q["v2y"] = q["v2"] * (cos(q["dlt"]) * uy - sin(q["dlt"]) * ux)
    q["v3x"], q["v3y"] = q["v2x"], q["v2y"] + p["vm"]
    # геоцентрический эллипс
    q["r3"] = hypot(q["x3"], q["y3"])
    q["v3"] = hypot(q["v3x"], q["v3y"])
    q["E3"] = q["v3"] ** 2 / 2 - mu / q["r3"]
    q["h3"] = q["x3"] * q["v3y"] - q["y3"] * q["v3x"]
    q["e3"] = sqrt(1 + 2 * q["E3"] * q["h3"] ** 2 / mu ** 2)
    q["p3"] = q["h3"] ** 2 / mu
    q["a3"] = -mu / (2 * q["E3"])
    q["vr3"] = (q["x3"] * q["v3x"] + q["y3"] * q["v3y"]) / q["r3"]
    q["rp3"] = q["p3"] / (1 + q["e3"])
    if ellipse_only:
        return q
    q["nu3"] = -acos((q["p3"] / q["r3"] - 1) / q["e3"])
    q["nu4"] = -acos((q["p3"] / p["r_ei"] - 1) / q["e3"])
    q["t_geo"] = kepler_t(mu, q["a3"], q["e3"], q["nu4"]) - kepler_t(mu, q["a3"], q["e3"], q["nu3"])
    q["v_ei"] = sqrt(2 * (q["E3"] + mu / p["r_ei"]))
    q["gam"] = degrees(atan(q["e3"] * sin(q["nu4"]) / (1 + q["e3"] * cos(q["nu4"]))))
    q["t_fl"] = q["t_soi"] + q["t_geo"]
    return q


def return_conic_ellipse(p, cut, lam):
    return return_conic(p, cut, lam, ellipse_only=True)


def solve_tei(p):
    def run(x):
        y = tei_burn(p, x[0])[0][1][-1]
        return y, return_conic(p, (y["C"], y["E"], y["F"]), x[1])

    def res(x):
        y, q = run(x)
        return [q["gam"] - p["gam_ei"], (p["get_tei"] + x[0] + q["t_fl"] - p["get_ei"]) / 3600]

    if KSP:
        return solve_tei_ksp(p, run)
    # начальное приближение: λ2, при котором условный перигей (без атмосферы) лежит на высоте ~40 км
    tb0 = 153.0
    y0 = tei_burn(p, tb0)[0][1][-1]

    def rp_err(lam):
        q = return_conic_ellipse(p, (y0["C"], y0["E"], y0["F"]), lam)
        return q["p3"] / (1 + q["e3"]) - (p["Re"] + 40e3)

    lam0 = brentq(rp_err, 20.0, 45.0)
    x, _, ok, msg = fsolve(res, [tb0, lam0], full_output=True)
    assert ok == 1 and max(abs(v) for v in res(x)) < 1e-7, "TEI не сошлось: " + msg
    return dict(tb=x[0], lam=x[1])


# --------------------------- 4. Вход в атмосферу и парашюты ---------------------------------------
E_STATE = ("C", "D", "E", "F", "AB")


def solve_tei_ksp(p, run):
    """TEI для KSP. Вход в атмосферу Кербина в полёте шёл на запад: обратная орбита относительно Кербина
    ретроградная (h3 < 0), её даёт только большой импульс - скорость выхода из сферы действия больше скорости
    Муны. Подбор вложенный (fsolve по двум переменным уходит из области определения): для длительности tb -
    угол λ2 под угол входа на первой (меньшей по λ2) ветви h3 < 0, затем tb под время входа."""
    def lam_for(tb):
        y = tei_burn(p, tb)[0][1][-1]
        cut = (y["C"], y["E"], y["F"])

        def gam_err(lam):
            return return_conic(p, cut, lam)["gam"] - p["gam_ei"]

        prev = None
        for k in range(0, 1440):
            lam = -180.0 + 0.25 * k
            try:
                q = return_conic(p, cut, lam)
                cur = (lam, q["gam"] - p["gam_ei"]) if q["h3"] < 0 else None
            except (ValueError, ZeroDivisionError):
                cur = None
            if prev and cur and prev[1] * cur[1] < 0:
                return brentq(gam_err, prev[0], cur[0], xtol=1e-12)
            prev = cur
        raise ValueError(f"TEI: при tb = {tb:.2f} с нет обратной орбиты с углом входа {p['gam_ei']}°")

    def t_err(tb):
        q = run((tb, lam_for(tb)))[1]
        return (p["get_tei"] + tb + q["t_fl"] - p["get_ei"]) / 3600

    tb0 = p["m_csm"] / p["mdot_sps"] * (1 - exp(-p["dv_tei"] / (p["isp_sps"] * p["g0"])))
    pts = []
    for k in range(120):  # от 0,7 до 1,9 фактической длительности
        tb = tb0 * (0.7 + 0.01 * k)
        try:
            pts.append((tb, t_err(tb)))
        except ValueError:
            continue
        if len(pts) > 1 and pts[-2][1] * pts[-1][1] < 0:
            break
    else:
        raise AssertionError("TEI: время входа в атмосферу недостижимо - проверьте исходные данные")
    tb = brentq(t_err, pts[-2][0], pts[-1][0], xtol=1e-10)
    assert abs(t_err(tb)) < 1e-6, "TEI не сошлось"
    return dict(tb=tb, lam=lam_for(tb))


def interp(xs, ys, x):
    """Линейная интерполяция по таблице, как ПОИСКПОЗ(...;1) + ИНДЕКС в Excel."""
    k = bisect_right(xs, x)
    return k, ys[k - 1] + (x - xs[k - 1]) * (ys[k] - ys[k - 1]) / (xs[k] - xs[k - 1])


def derive_entry(p, s, mode, par):
    t, r, phi, vr, vt, m = (s[c] for c in "BCDEFG")
    h = r - p["Re"]
    hh = min(max(h, 0.0), p["atm_h"][-1] - 1.0)  # таблица атмосферы: от 0 до верхней строки
    k, Tk = interp(p["atm_h"], p["atm_T"], hh)
    _, lnr = interp(p["atm_h"], p["atm_lnr"], hh)
    rho = exp(lnr)
    snd = p["a0"] * sqrt(Tk / p["T0"])
    ut = vt - p["wp"] * r
    u = hypot(vr, ut)
    kc, cx = interp(p["cx_m"], p["cx"], u / snd)
    q = rho * u * u / 2
    if mode == "dr":
        chute = p["cxs_dr"] * min(1.0, (t - par["t_start"]) / p["fill_dr"])
    elif mode == "mn":
        chute = p["cxs_mn"] * min(1.0, (t - par["t_start"]) / p["fill_mn"])
    else:
        chute = 0.0
    Xd = q * (cx * p["S_cm"] + chute)
    Yl = p["K_cm"] * q * cx * p["S_cm"] * (mode in ("up", "bank"))
    sig = radians(par.get("sigma", 0.0))
    g = p["mu"] / r ** 2
    s.update(H=h / 1e3, I=Tk, J=rho, K=snd, L=ut, M=u, N=u / snd, O=kc, P=cx, Q=q, AD=chute, R=Xd, S=Yl, T=sig, U=g,
             V=(-Xd * vr / u + Yl * cos(sig) * ut / u) / m - g + vt * vt / r,
             W=(-Xd * ut / u - Yl * cos(sig) * vr / u) / m - vr * vt / r,
             X=hypot(Xd, Yl) / (m * p["g0"]), Y=1.7415e-4 * sqrt(rho / p["Rn"]) * u ** 3,
             Z=degrees(atan2(vr, ut)), AA=hypot(vr, vt), AC=p["Re"] * (phi - p["wp"] * t) / 1e3)
    s["f"] = (vr, vt / r, s["V"], s["W"], s["Y"])
    return s


ENTRY_N = (100, 450, 100, 1500)
if KSP:  # купола KSP огромны (Cx·S ≈ 2 600 м²): уравнения жёсткие, на основных парашютах нужен шаг < 0,25 с
    ENTRY_N = (100, 450, 200, 3000)


def entry_phases(p, par):
    if KSP:
        return [("Вход: до высоты условного перицентра", "up", par["t1"], ENTRY_N[0], dict(sigma=0.0)),
                ("Вход: баллистический спуск", "bank", par["t2"], ENTRY_N[1], dict(sigma=par["sigma"])),
                ("Купола раскрыты частично", "dr", par["t3"], ENTRY_N[2], {}),
                ("Купола раскрыты полностью", "mn", par["t4"], ENTRY_N[3], {})]
    return [("Вход: подъёмная сила вверх (σ = 0)", "up", par["t1"], ENTRY_N[0], dict(sigma=0.0)),
            ("Вход: управление креном σ₂", "bank", par["t2"], ENTRY_N[1], dict(sigma=par["sigma"])),
            ("Тормозные парашюты", "dr", par["t3"], ENTRY_N[2], {}),
            ("Основные парашюты", "mn", par["t4"], ENTRY_N[3], {})]


def entry_start(p, v_ei, gam):
    return dict(B=0.0, C=p["r_ei"], D=0.0, E=v_ei * sin(radians(gam)), F=v_ei * cos(radians(gam)), G=p["m_cm"], AB=0.0)


def entry_phase(p, s, k, par):
    """Один участок спуска k (0..3) от состояния s."""
    name, mode, dur, n, extra = entry_phases(p, par)[k]

    def start(st):
        if k == 2:
            st["G"] = p["m_spl"]  # сброс переднего теплозащитного экрана, слив топлива: дальше посадочная масса
        extra["t_start"] = st["B"]

    extra["on_start"] = start
    return fly(p, derive_entry, E_STATE, s, [(name, mode, dur, n, extra)], lambda mode: 0.0)[0]


def end_state(row):
    return {c: row[c] for c in ("B", "G") + E_STATE}


def fly_entry(p, s0, par):
    out, s = [], s0
    for k in range(4):
        seg = entry_phase(p, s, k, par)
        out.append(seg)
        s = end_state(seg[1][-1])
    return out


def solve_entry(p, v_ei, gam):
    """Длительности участков - до событий (выход из погружения, высоты ввода парашютов, вода);
    угол крена - под дальность. Каждый участок интегрируется от конца предыдущего."""
    s0 = entry_start(p, v_ei, gam)
    par = dict(t1=60.0, t2=1.0, t3=1.0, t4=1.0, sigma=0.0)

    def fit(k, s, q, cond, lo, hi):
        f = lambda d: cond(entry_phase(p, s, k, dict(q, **{f"t{k + 1}": d}))[1][-1])
        q[f"t{k + 1}"] = brentq(f, lo, hi, xtol=1e-10)
        return entry_phase(p, s, k, q)[1][-1]

    if not KSP:
        s1 = end_state(fit(0, s0, par, lambda y: y["Z"], 50.0, 150.0))  # угол траектории отн. воздуха = 0
        br = ((100.0, 1500.0), (10.0, 300.0), (50.0, 900.0))
    else:  # KSP: подъёмной силы нет - 1-й участок до высоты условного перицентра, дальше баллистический спуск
        s1 = end_state(fit(0, s0, par, lambda y: y["H"] * 1e3 - p["h_split"], 1.0, 300.0))
        br = ((1.0, 600.0), (0.5, 200.0), (1.0, 600.0))
    h_end = p.get("h_gnd", 0.0)  # KSP: посадка на сушу выше уровня моря

    def tail(sigma):
        q = dict(par, sigma=sigma)
        s2 = end_state(fit(1, s1, q, lambda y: y["H"] * 1e3 - p["h_dr"], *br[0]))
        s3 = end_state(fit(2, s2, q, lambda y: y["H"] * 1e3 - p["h_mn"], *br[1]))
        last = fit(3, s3, q, lambda y: y["H"] * 1e3 - h_end, *br[2])
        return q, last

    if p["K_cm"] == 0:  # без подъёмной силы крен ни на что не влияет: дальность - результат, а не цель
        return tail(0.0)[0]
    sigma = brentq(lambda sg: tail(sg)[1]["AC"] * 1e3 - p["range"], *par_bracket(p, s1, par), xtol=1e-9)
    return tail(sigma)[0]


def par_bracket(p, s1, par):
    """Диапазон углов крена, в котором аппарат не уходит из атмосферы и садится (для подбора)."""
    return 60.0, 110.0


# ==================================================================================================
# Excel: листы траекторий (формулы)
# ==================================================================================================
def style_sheet(ws, widths, fmt):
    for column in ws.iter_cols(min_row=2):
        for c in column:
            c.font, c.number_format = FONT, fmt.get(c.column_letter, "0.000")
    for c in ws[1]:
        c.font, c.fill = Font(name="Arial", size=11, bold=True), HEAD
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[c.column_letter].width = widths.get(c.column_letter, 13)
    ws.row_dimensions[1].height = 58
    ws.freeze_panes = "C2"


def ab2(ws, i, step, dt, rate):
    """Формулы шага: Адамс-Бэшфорт 2-го порядка, первый шаг участка - Эйлер."""
    for c, r in rate.items():
        ws[f"{c}{i}"] = f"={c}{i - 1}+{dt}*" + (r.format(i - 1) if step == 1 else f"(1.5*{r.format(i - 1)}-0.5*{r.format(i - 2)})")


def write_ascent(wb, flight, K):
    ws = wb.create_sheet(ASC)
    ws.append(["Участок", "t, с", "r, м", "φ, рад", "Vr, м/с", "Vt, м/с", "m, кг", "h, км", "Тангаж, рад", "Тяга, Н",
               "g Луны, м/с²", "Ускорение радиальное, м/с²", "Ускорение трансверсальное, м/с²", "V, м/с",
               "Угол наклона траектории, град", "Тангаж, град", "ΔV характ., м/с", "Грав. потери, м/с",
               "Перегрузка от тяги, ед.", "Апоцентр оскулирующей орбиты, км", "Перицентр, км", "Дальность, км"])
    rate = dict(C="E{0}", D="F{0}/C{0}", E="L{0}", F="M{0}", Q="J{0}/G{0}", R="K{0}*IF(N{0}<1E-9,1,E{0}/N{0})")
    rows, i = {}, 1
    for k, ((name, mode, dur, n, par), _) in enumerate(flight):
        j = i
        for step in range(n + 1):
            i += 1
            ws[f"A{i}"] = name
            if k == 0 and step == 0:
                r0 = f"={X['Rm']}+{X['h_ls']}" if "h_ls" in X else f"={X['Rm']}"  # KSP: площадка на высоте над R Муны
                for c, v in dict(B="=0", C=r0, D="=0", E="=0", F=f"={K['v_rot_m']}", G=f"={X['m_lm']}", Q="=0", R="=0").items():
                    ws[f"{c}{i}"] = v
            elif step == 0:
                for c in "BCDEFGQR":
                    ws[f"{c}{i}"] = f"={c}{j}"
            else:
                ws[f"B{i}"] = f"=B{i - 1}+{K['dt'][k]}"
                ws[f"G{i}"] = f"=G{i - 1}-{K['mdot_aps']}*{K['dt'][k]}"
                ab2(ws, i, step, K["dt"][k], rate)
            mu, R = X["mu_m"], X["Rm"]
            pitch = "=PI()/2" if mode == "vert" else f"=RADIANS({K['pa']}+{K['pb']}*(B{i}-{X['t_vert']}))"
            en = f"(N{i}^2/2-{mu}/C{i})"
            ecc = f"SQRT(MAX(0,1+2*{en}*(C{i}*F{i})^2/{mu}^2))"
            for c, v in dict(H=f"=(C{i}-{R})/1000", I=pitch, J=f"={X['F_aps']}", K=f"={mu}/C{i}^2",
                             L=f"=J{i}*SIN(I{i})/G{i}-K{i}+F{i}^2/C{i}", M=f"=J{i}*COS(I{i})/G{i}-E{i}*F{i}/C{i}",
                             N=f"=SQRT(E{i}^2+F{i}^2)", O=f"=DEGREES(ATAN2(F{i},E{i}))", P=f"=DEGREES(I{i})",
                             S=f"=J{i}/(G{i}*{X['g0']})",
                             T=f"=(-{mu}/(2*{en})*(1+{ecc})-{R})/1000", U=f"=(-{mu}/(2*{en})*(1-{ecc})-{R})/1000",
                             V=f"={R}*D{i}/1000").items():
                ws[f"{c}{i}"] = v
        rows[name] = (j + 1, i)
    style_sheet(ws, dict(A=34, L=16, M=18, O=16, T=18, U=14),
                dict(B="0.00", C="0", D="0.000000", G="0.0", H="0.000", I="0.0000", J="0", K="0.0000", N="0.00",
                     O="0.00", P="0.00", Q="0.0", R="0.0", S="0.000", T="0.00", U="0.00", V="0.0"))
    return rows


def write_tei(wb, flight, K):
    ws = wb.create_sheet(TEI)
    ws.append(["Участок", "t от включения, с", "r, м", "φ, рад", "Vr, м/с", "Vt, м/с", "m, кг", "h, км",
               "Направление тяги (по скорости), рад", "Тяга, Н", "g Луны, м/с²", "Ускорение радиальное, м/с²",
               "Ускорение трансверсальное, м/с²", "V, м/с", "Угол наклона траектории, град", "ΔV характ., м/с",
               "Грав. потери, м/с"])
    rate = dict(C="E{0}", D="F{0}/C{0}", E="L{0}", F="M{0}", P="J{0}/G{0}", Q="K{0}*E{0}/N{0}")
    (name, mode, dur, n, par), _ = flight[0]
    for step in range(n + 1):
        i = step + 2
        ws[f"A{i}"] = name
        if step == 0:
            for c, v in dict(B="=0", C=f"={K['r_orb']}", D="=0", E="=0", F=f"={K['v_orb']}", G=f"={X['m_csm']}", P="=0", Q="=0").items():
                ws[f"{c}{i}"] = v
        else:
            ws[f"B{i}"] = f"=B{i - 1}+{K['dt_tei']}"
            ws[f"G{i}"] = f"=G{i - 1}-{K['mdot_sps']}*{K['dt_tei']}"
            ab2(ws, i, step, K["dt_tei"], rate)
        mu = X["mu_m"]
        for c, v in dict(H=f"=(C{i}-{X['Rm']})/1000", I=f"=ATAN2(F{i},E{i})", J=f"={X['F_sps']}", K=f"={mu}/C{i}^2",
                         L=f"=J{i}*SIN(I{i})/G{i}-K{i}+F{i}^2/C{i}", M=f"=J{i}*COS(I{i})/G{i}-E{i}*F{i}/C{i}",
                         N=f"=SQRT(E{i}^2+F{i}^2)", O=f"=DEGREES(I{i})").items():
            ws[f"{c}{i}"] = v
    style_sheet(ws, dict(A=24, B=14, I=18, L=16, M=18, O=16),
                dict(B="0.00", C="0", D="0.000000", G="0.0", H="0.000", I="0.00000", J="0", K="0.0000", N="0.00",
                     O="0.000", P="0.0", Q="0.000"))
    return {name: (2, n + 2)}


def write_entry(wb, flight, K):
    ws = wb.create_sheet(ENT)
    ws.append(["Участок", "t от входа, с", "r, м", "φ, рад", "Vr, м/с", "Vt, м/с", "m, кг", "h, км", "T воздуха, К",
               "ρ, кг/м³", "Скорость звука, м/с", "Vt отн. воздуха, м/с", "V отн. воздуха, м/с", "Число M",
               "Интервал таблицы Cx", "Cx", "Скоростной напор q, Па", "Сила сопротивления X, Н", "Подъёмная сила Y, Н",
               "Угол крена σ, рад", "g, м/с²", "Ускорение радиальное, м/с²", "Ускорение трансверсальное, м/с²",
               "Перегрузка, ед.", "Тепловой поток в крит. точке, Вт/м²", "Угол наклона траектории (отн. воздуха), град",
               "V инерц., м/с", "Тепло на 1 м², Дж/м²", "Дальность, км", "Cx·S парашютов, м²"])
    rate = dict(C="E{0}", D="F{0}/C{0}", E="V{0}", F="W{0}", AB="Y{0}")
    H, Tc, Rc = ATM
    rows, i, starts = {}, 1, {}
    for k, ((name, mode, dur, n, par), _) in enumerate(flight):
        j = i
        for step in range(n + 1):
            i += 1
            ws[f"A{i}"] = name
            if k == 0 and step == 0:
                for c, v in dict(B="=0", C=f"={X['Re']}+{X['h_ei']}", D="=0", E=f"={K['v_ei']}*SIN(RADIANS({K['gam']}))",
                                 F=f"={K['v_ei']}*COS(RADIANS({K['gam']}))", G=f"={X['m_cm']}", AB="=0").items():
                    ws[f"{c}{i}"] = v
            elif step == 0:
                for c in ("B", "C", "D", "E", "F", "G", "AB"):
                    ws[f"{c}{i}"] = f"={c}{j}"
                if mode == "dr":
                    ws[f"G{i}"] = f"={X['m_spl']}"
            else:
                ws[f"B{i}"] = f"=B{i - 1}+{K['dt_e'][k]}"
                ws[f"G{i}"] = f"=G{i - 1}"
                ab2(ws, i, step, K["dt_e"][k], rate)
            if step == 0:
                starts[k] = i
            hk = f"MIN(MAX(H{i},0),INDEX({H},ROWS({H}))-0.001)"
            m_ = f"MATCH({hk},{H},1)"
            itp = lambda tab, v: (f"INDEX({tab},{m_})+({hk}-INDEX({H},{m_}))*(INDEX({tab},{m_}+1)-INDEX({tab},{m_}))"
                                  f"/(INDEX({H},{m_}+1)-INDEX({H},{m_}))")
            lnr = (f"LN(INDEX({Rc},{m_}))+({hk}-INDEX({H},{m_}))*(LN(INDEX({Rc},{m_}+1))-LN(INDEX({Rc},{m_})))"
                   f"/(INDEX({H},{m_}+1)-INDEX({H},{m_}))")
            CM, CC = CXT
            chute = {"dr": f"={X['n_dr']}*{X['cx_dr']}*PI()*{X['d_dr']}^2/4*MIN(1,(B{i}-B${starts[k]})/{X['fill_dr']})",
                     "mn": f"={X['n_mn']}*{X['cx_mn']}*PI()*{X['d_mn']}^2/4*MIN(1,(B{i}-B${starts[k]})/{X['fill_mn']})"}.get(mode, "=0")
            lift = f"={X['K_cm']}*Q{i}*P{i}*{K['S_cm']}" if mode in ("up", "bank") else "=0"
            sigma = "=0" if mode != "bank" else f"=RADIANS({K['sigma']})"
            for c, v in dict(
                    H=f"=(C{i}-{X['Re']})/1000", I="=" + itp(Tc, None), J=f"=EXP({lnr})",
                    K=f"={X['a0']}*SQRT(I{i}/{X['T0']})", L=f"=F{i}-{K['wp']}*C{i}", M=f"=SQRT(E{i}^2+L{i}^2)",
                    N=f"=M{i}/K{i}", O=f"=MATCH(N{i},{CM},1)",
                    P=f"=INDEX({CC},O{i})+(N{i}-INDEX({CM},O{i}))*(INDEX({CC},O{i}+1)-INDEX({CC},O{i}))/(INDEX({CM},O{i}+1)-INDEX({CM},O{i}))",
                    Q=f"=J{i}*M{i}^2/2", AD=chute, R=f"=Q{i}*(P{i}*{K['S_cm']}+AD{i})", S=lift, T=sigma,
                    U=f"={X['mu']}/C{i}^2",
                    V=f"=(-R{i}*E{i}/M{i}+S{i}*COS(T{i})*L{i}/M{i})/G{i}-U{i}+F{i}^2/C{i}",
                    W=f"=(-R{i}*L{i}/M{i}-S{i}*COS(T{i})*E{i}/M{i})/G{i}-E{i}*F{i}/C{i}",
                    X=f"=SQRT(R{i}^2+S{i}^2)/(G{i}*{X['g0']})", Y=f"=1.7415E-4*SQRT(J{i}/{X['Rn']})*M{i}^3",
                    Z=f"=DEGREES(ATAN2(L{i},E{i}))", AA=f"=SQRT(E{i}^2+F{i}^2)",
                    AC=f"={X['Re']}*(D{i}-{K['wp']}*B{i})/1000").items():
                ws[f"{c}{i}"] = v
        rows[name] = (j + 1, i)
    style_sheet(ws, dict(A=34, J=12, L=15, M=15, R=16, S=16, V=16, W=18, Y=18, Z=20, AB=16, AD=14),
                dict(B="0.00", C="0", D="0.000000", G="0.0", H="0.000", I="0.00", J="0.000E+00", K="0.0", L="0.0",
                     M="0.00", N="0.00", O="0", P="0.000", Q="0", R="0", S="0", T="0.0000", U="0.000", V="0.000",
                     W="0.000", X="0.000", Y="0", Z="0.000", AA="0.0", AB="0.000E+00", AC="0.00", AD="0.0"))
    return rows


# Подписи для KSP: тела, парашюты в два этапа, посадка на сушу. Только текст, формулы не трогаются.
KSP_TEXT = [
    ("Участок σ = 0 до выхода из погружения (подобран)", "1-й участок входа: до высоты условного перицентра (подобран)"),
    ("угол траектории отн. воздуха = 0", "до высоты «Исходные данные»: конец 1-го участка входа"),
    ("Угол крена на 2-м участке σ₂ (подобран)", "Угол крена σ₂ (подъёмной силы нет - не влияет)"),
    ("цель: дальность 1500 мор. миль", "K = 0: дальность - результат расчёта"),
    ("Участок с креном до ввода тормозных (подобран)", "2-й участок: баллистический спуск до частичного раскрытия (подобран)"),
    ("до высоты ввода тормозных", "до высоты частичного раскрытия куполов"),
    ("Спуск на тормозных (подобран)", "Спуск на частично раскрытых куполах (подобран)"),
    ("до высоты ввода основных", "до высоты полного раскрытия"),
    ("Спуск на основных (подобран)", "Спуск на полностью раскрытых куполах (подобран)"),
    ("до высоты 0", "до высоты места посадки"),
    ("участок σ = 0", "выше условного перицентра (35 км)"), ("участок с креном", "ниже 35 км, до парашютов"),
    ("Минимальная высота 1-го погружения", "Высота в конце 1-го участка"),
    ("Скорость при вводе тормозных", "Скорость при частичном раскрытии куполов"),
    ("Скорость при вводе основных", "Скорость при полном раскрытии куполов"),
    ("Перегрузка при раскрытии основных", "Перегрузка при полном раскрытии куполов"),
    ("Установившаяся скорость у воды", "Установившаяся скорость у поверхности"),
    ("минус: орбиты Apollo - против вращения Луны", "минус: орбита у Муны ретроградная, как у Apollo"),
    ("проверка: факт 17,6 км", "проверка: факт KSP"), ("цель: факт 195:03:05,7", "цель: факт KSP"),
    ("проверка: факт 11 032 м/с", "проверка: факт KSP"),
    ("ΔV - грав. потери - прирост скорости (начальная -4,6 м/с - против полёта)", "ΔV - грав. потери - прирост скорости"),
    ("(TEI шёл без связи с Землёй)", ""), ("Время работы APS", "Время работы двигателя Spark"),
    ("Секундный расход APS", "Секундный расход Spark (APS)"), ("Секундный расход SPS", "Секундный расход Wolfhound (SPS)"),
    ("Время работы SPS", "Время работы Wolfhound (SPS)"), ("GET", "MET"),
    ("Приводнение", "Посадка"), ("приводнения", "посадки"), ("приводнение", "посадка"), ("Тормозные парашюты", "Частично раскрытые купола"),
    ("Земля", "Кербин"), ("Земли", "Кербина"), ("Земле", "Кербину"), ("Землю", "Кербин"), ("Землёй", "Кербином"),
    ("Луна", "Муна"), ("Луны", "Муны"), ("Луне", "Муне"), ("Луну", "Муну"), ("Луной", "Муной"), ("ЛМ", "LM"),
]


def rename_ksp(wb):
    for name in (CALC, ASC, TEI, ENT):
        for row in wb[name].iter_rows():
            for c in row:
                if isinstance(c.value, str) and not c.value.startswith("="):
                    v = c.value
                    for a, b in KSP_TEXT:
                        v = v.replace(a, b)
                    c.value = v


# ==================================================================================================
# Excel: сводный лист «Расчет Луна-Земля»
# ==================================================================================================
def write_calc(wb, p, par):
    """Лист с формулами блоками в рамках (как «Расчет TLI»). Возвращает адреса ячеек."""
    ws = wb.create_sheet(CALC, 1)
    R = {}
    LEFT, RIGHT = 1, 6
    WIDTH = {LEFT: 4, RIGHT: 4}
    nxt, top = {LEFT: 3, RIGHT: 3}, {}

    def line(left, cells, fmt=None, fill=None, kind="body"):
        r, c = nxt[left], left
        for item in cells:
            v, span = item if isinstance(item, tuple) else (item, 1)
            cell = ws.cell(r, c, v)
            number = isinstance(v, (int, float)) or str(v).startswith("=")
            cell.font = FONT if kind == "body" else Font(name="Arial", size=12 if kind == "title" else 10, bold=True)
            cell.alignment = Alignment(horizontal="center" if kind != "body" else "right" if number else "left",
                                       vertical="center", wrap_text=True, indent=int(kind == "body" and not number))
            if kind == "title":
                cell.fill = HEAD
            if number and kind == "body":
                cell.number_format = fmt or "General"
                if fill:
                    cell.fill = fill
            if span > 1:
                ws.merge_cells(start_row=r, start_column=c, end_row=r, end_column=c + span - 1)
            c += span
        for k in range(left, left + WIDTH[left]):
            if kind != "body":
                ws.cell(r, k).border = Border(top=THIN, bottom=THIN)
        nxt[left] = r + 1
        return r

    def block(left, title):
        nxt[left] += left in top
        top[left] = nxt[left]
        line(left, [(title, WIDTH[left])], kind="title")
        line(left, ["Параметр", "Значение", "Ед.", "Пояснение"], kind="head")

    def close(left):
        c0, c1 = left, left + WIDTH[left] - 1
        for r in range(top[left], nxt[left]):
            for c in range(c0, c1 + 1):
                b = ws.cell(r, c).border
                ws.cell(r, c).border = Border(left=THIN if c == c0 else None, right=THIN if c == c1 else None,
                                              top=THIN if r == top[left] else b.top, bottom=THIN if r == nxt[left] - 1 else b.bottom)

    def put(left, key, label, val, unit="", note="", fmt="0.00", fill=None):
        assert key not in R, f"ключ {key} уже занят"
        r = line(left, [label, val, unit, note], fmt, fill)
        R[key] = f"${col(left + 1)}${r}"

    ws.cell(1, 1, "Расчёт возвращения в KSP: взлёт с Муны - сближение - TEI - перелёт - вход в атмосферу Кербина - посадка" if KSP
            else "Расчёт возвращения Apollo 11: взлёт с Луны - сближение - TEI - перелёт - вход в атмосферу - приводнение")
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=RIGHT + WIDTH[RIGHT] - 1)
    ws["A1"].font, ws["A1"].fill, ws["A1"].alignment = Font(name="Arial", size=16, bold=True), HEAD, Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 28
    return ws, R, (LEFT, RIGHT), (block, put, close, line, nxt)


def fill_calc(wb, ws, R, bands, helpers, p, par, rows):
    LEFT, RIGHT = bands
    block, put, close, line, nxt = helpers
    a_last = rows["asc"][-1][1]
    e = rows["ent"]
    ph = list(e)
    ref = lambda sheet, c, r: f"={sheet}{c}{r}"

    # ---------- 1 -------------------------------------------------------------------------------
    block(LEFT, "1. Связь с расчётом Земля -> Луна, производные параметры")
    put(LEFT, "r_orb", "Радиус круговой орбиты CSM у Луны", f"={X['Rm']}+{X['h_orb']}", "м", "R Луны + высота периселения расчёта Земля -> Луна", "0")
    put(LEFT, "v_orb", "Круговая скорость на орбите CSM", f"=SQRT({X['mu_m']}/{R['r_orb']})", "м/с", "√(μЛ / r)", "0.00")
    put(LEFT, "T_orb", "Период обращения CSM", f"=2*PI()*SQRT({R['r_orb']}^3/{X['mu_m']})/60", "мин", "2π·√(r³ / μЛ)", "0.00")
    put(LEFT, "v_rot_m", "Скорость поверхности Луны в месте старта", f"=-2*PI()/{X['T_moon']}*({X['Rm']}{'+' + X['h_ls'] if 'h_ls' in X else ''})*COS(RADIANS({X['lat_ls']}))", "м/с",
        "минус: орбиты Apollo - против вращения Луны", "0.000")
    put(LEFT, "mdot_aps", "Секундный расход APS", f"={X['F_aps']}/({X['isp_aps']}*{X['g0']})", "кг/с", "P / (Iуд·g0)", "0.0000")
    put(LEFT, "mdot_sps", "Секундный расход SPS", f"={X['F_sps']}/({X['isp_sps']}*{X['g0']})", "кг/с", "P / (Iуд·g0)", "0.0000")
    put(LEFT, "vm", "Орбитальная скорость Луны", f"=SQRT(({X['mu']}+{X['mu_m']})/{X['D']})", "м/с", "как в «Расчет TLI»", "0.00")
    put(LEFT, "inc", "Наклонение плоскости входа к экватору", f"=DEGREES(ACOS(COS(RADIANS({X['lat_ei']}))*SIN(RADIANS({X['az_ei']}))))", "град",
        "cos i = cos φ · sin A", "0.000")
    put(LEFT, "wp", "Угловая скорость атмосферы в плоскости входа", f"={X['w']}*COS(RADIANS({R['inc']}))", "рад/с", "ω·cos i", "0.000000E+00")
    put(LEFT, "S_cm", "Площадь миделя CM", f"=PI()*{X['d_cm']}^2/4", "м²", "π·D²/4", "0.000")
    put(LEFT, "beta", "Баллистический коэффициент на гиперзвуке", f"={X['m_cm']}/({R['S_cm']}*INDEX({CXT[1]},ROWS({CXT[1]})))", "кг/м²", "m / (Cx·S)", "0.0")
    close(LEFT)

    # ---------- 2 -------------------------------------------------------------------------------
    block(LEFT, "2. Взлёт с Луны (лист «Взлёт с Луны»)")
    put(LEFT, "pa", "Тангаж a в конце вертикального участка (подобран)", par["asc"]["a"], "град", "тангаж = a + b·(t - t верт)", "0.0000", YELLOW)
    put(LEFT, "pb", "Скорость изменения тангажа b (подобрана)", par["asc"]["b"], "град/с", "жёлтые ячейки подбирает apollo_return.py", "0.000000", YELLOW)
    put(LEFT, "asc_t2", "Длительность выведения после вертикального участка (подобрана)", par["asc"]["t2"], "с",
        "цели: высота, Vr и апоцентр - из исходных данных", "0.000", YELLOW)
    put(LEFT, "t_b", "Время работы APS", ref(AS, "B", a_last), "с", "", "0.0")
    put(LEFT, "h_cut", "Высота в момент выключения", ref(AS, "H", a_last), "км", "цель: «Исходные данные»", "0.000")
    put(LEFT, "vr_cut", "Радиальная скорость в момент выключения", ref(AS, "E", a_last), "м/с", "цель", "0.000")
    put(LEFT, "v_cut", "Скорость в момент выключения", ref(AS, "N", a_last), "м/с", "", "0.0")
    put(LEFT, "apo", "Апоцентр начальной орбиты", ref(AS, "T", a_last), "км", "цель", "0.000")
    put(LEFT, "peri", "Перицентр начальной орбиты", ref(AS, "U", a_last), "км", "проверка: факт 17,6 км", "0.00")
    put(LEFT, "m_ins", "Масса на орбите", ref(AS, "G", a_last), "кг", "", "0.0")
    put(LEFT, "prop", "Израсходовано топлива", f"={X['m_lm']}-{R['m_ins']}", "кг", "", "0.0")
    put(LEFT, "dv_c", "ΔV характеристическая (Циолковский)", f"={X['isp_aps']}*{X['g0']}*LN({X['m_lm']}/{R['m_ins']})", "м/с",
        "Iуд·g0·ln(m0 / mк)", "0.0")
    put(LEFT, "dv_int", "ΔV характеристическая (интеграл по траектории)", ref(AS, "Q", a_last), "м/с", "∫P/m dt - проверка схемы", "0.0")
    put(LEFT, "grav", "Гравитационные потери", ref(AS, "R", a_last), "м/с", "∫g·sinθ dt", "0.0")
    put(LEFT, "steer", "Потери на управление (невязка баланса)", f"={R['dv_c']}-{R['grav']}-({R['v_cut']}-{R['v_rot_m']})", "м/с",
        "ΔV - грав. потери - прирост скорости (начальная -4,6 м/с - против полёта)", "0.0")
    put(LEFT, "dr", "Дальность участка выведения", ref(AS, "V", a_last), "км", "", "0.0")
    put(LEFT, "get_ins", "Выход на орбиту, GET", f"=({X['get_lift']}+{R['t_b']})/3600", "ч", "старт - по факту", "0.0000")
    close(LEFT)

    # ---------- 3 -------------------------------------------------------------------------------
    rv = par["rdv"]
    block(LEFT, "3. Сближение и стыковка: CSI - CDH - TPI - торможение")
    mu = X["mu_m"]
    put(LEFT, "rp0", "Перицентр начальной орбиты LM, радиус", f"={X['Rm']}+{R['peri']}*1000", "м", "", "0")
    put(LEFT, "ra0", "Апоцентр начальной орбиты LM, радиус", f"={X['Rm']}+{R['apo']}*1000", "м", "", "0")
    put(LEFT, "rl", "Радиус коэллиптической орбиты LM", f"={R['r_orb']}-{X['dH']}", "м", "орбита CSM - ΔH", "0")
    put(LEFT, "a0", "Большая полуось начальной орбиты", f"=({R['rp0']}+{R['ra0']})/2", "м", "", "0")
    put(LEFT, "a1", "Большая полуось после CSI", f"=({R['rl']}+{R['ra0']})/2", "м", "перицентр поднят до орбиты CDH", "0")
    put(LEFT, "dv_csi", "ΔV CSI (в апоцентре)", f"=SQRT({mu}*(2/{R['ra0']}-1/{R['a1']}))-SQRT({mu}*(2/{R['ra0']}-1/{R['a0']}))", "м/с",
        "V = √(μ(2/r - 1/a)), разность скоростей", "0.00")
    put(LEFT, "dv_cdh", "ΔV CDH (скругление, через пол-витка)", f"=SQRT({mu}/{R['rl']})-SQRT({mu}*(2/{R['rl']}-1/{R['a1']}))", "м/с", "", "0.00")
    put(LEFT, "t_cc", "Интервал CSI -> CDH", f"=PI()*SQRT({R['a1']}^3/{mu})/60", "мин", "половина периода", "0.00")
    put(LEFT, "t_cc_f", "Интервал CSI -> CDH (факт)", f"=({X['get_cdh']}-{X['get_csi']})/60", "мин", "", "0.00")
    put(LEFT, "phi", "Фазовый угол при TPI (подобран)", degrees(rv["phi"]), "град",
        "tg E = (r CSM·cos φ - r LM) / (r CSM·sin φ)", "0.00000", YELLOW)
    put(LEFT, "phi_chk", "  проверка: угол визирования", f"=DEGREES(ATAN(({R['r_orb']}*COS(RADIANS({R['phi']}))-{R['rl']})/({R['r_orb']}*SIN(RADIANS({R['phi']})))))",
        "град", "должно быть = исходному", "0.0000")
    put(LEFT, "tof", "Время перехвата TPI -> встреча", f"=RADIANS({X['w_tpi']}-{R['phi']})/SQRT({mu}/{R['r_orb']}^3)", "с",
        "CSM проходит угол (130° - φ)", "0.0")
    put(LEFT, "vr_t", "Vr LM после TPI (подобрана)", rv["vr_tpi"], "м/с", "задача Ламберта решена подбором", "0.0000", YELLOW)
    put(LEFT, "vt_t", "Vt LM после TPI (подобрана)", rv["vt_tpi"], "м/с", "", "0.0000", YELLOW)
    put(LEFT, "h_t", "Момент количества движения после TPI", f"={R['rl']}*{R['vt_t']}", "м²/с", "", "0")
    put(LEFT, "p_t", "Фокальный параметр", f"={R['h_t']}^2/{mu}", "м", "", "0")
    put(LEFT, "esin", "e·sin ν0", f"={R['vr_t']}*{R['h_t']}/{mu}", "-", "", "0.000000")
    put(LEFT, "ecos", "e·cos ν0", f"={R['p_t']}/{R['rl']}-1", "-", "", "0.000000")
    put(LEFT, "e_t", "Эксцентриситет переходной орбиты", f"=SQRT({R['esin']}^2+{R['ecos']}^2)", "-", "", "0.000000")
    put(LEFT, "nu0", "Истинная аномалия при TPI", f"=ATAN2({R['ecos']},{R['esin']})", "рад", "", "0.00000")
    put(LEFT, "nu1", "Истинная аномалия в точке встречи", f"={R['nu0']}+RADIANS({X['w_tpi']})", "рад", "", "0.00000")
    put(LEFT, "r_chk", "  проверка: радиус в точке встречи", f"={R['p_t']}/(1+{R['e_t']}*COS({R['nu1']}))", "м", "должно быть = радиусу орбиты CSM", "0.0")
    ea = lambda nu: f"2*ATAN2(SQRT(1+{R['e_t']})*COS({nu}/2),SQRT(1-{R['e_t']})*SIN({nu}/2))"
    put(LEFT, "a_t", "Большая полуось переходной орбиты", f"={R['p_t']}/(1-{R['e_t']}^2)", "м", "", "0")
    put(LEFT, "t_chk", "  проверка: время перехвата (Кеплер)",
        f"=SQRT({R['a_t']}^3/{mu})*(({ea(R['nu1'])}-{R['e_t']}*SIN({ea(R['nu1'])}))-({ea(R['nu0'])}-{R['e_t']}*SIN({ea(R['nu0'])})))", "с",
        "должно быть = времени перехвата", "0.0")
    put(LEFT, "dv_tpi", "ΔV TPI", f"=SQRT({R['vr_t']}^2+({R['vt_t']}-SQRT({mu}/{R['rl']}))^2)", "м/с", "", "0.00")
    put(LEFT, "dv_br", "ΔV торможения в точке встречи",
        f"=SQRT(({mu}/{R['h_t']}*{R['e_t']}*SIN({R['nu1']}))^2+({R['h_t']}/{R['r_chk']}-{R['v_orb']})^2)", "м/с", "уравнять скорость с CSM", "0.00")
    put(LEFT, "dv_rdv", "Суммарная ΔV сближения", f"={R['dv_csi']}+ABS({R['dv_cdh']})+{R['dv_tpi']}+{R['dv_br']}", "м/с", "CDH - торможение, берём модуль", "0.00")
    close(LEFT)

    # ---------- 4 -------------------------------------------------------------------------------
    block(RIGHT, "4. Импульс отлёта к Земле TEI (лист «Импульс TEI»)")
    last = rows["tei"][1]
    put(RIGHT, "tb", "Время работы SPS (подобрано)", par["tei"]["tb"], "с", "цели: угол входа и время входа - из исходных данных", "0.0000", YELLOW)
    put(RIGHT, "r_c", "Радиус в момент выключения", ref(TE, "C", last), "м", "", "0")
    put(RIGHT, "vr_c", "Vr в момент выключения", ref(TE, "E", last), "м/с", "", "0.000")
    put(RIGHT, "vt_c", "Vt в момент выключения", ref(TE, "F", last), "м/с", "", "0.000")
    put(RIGHT, "m_c", "Масса после TEI", ref(TE, "G", last), "кг", "", "0.0")
    put(RIGHT, "dv_tei", "ΔV характеристическая (Циолковский)", f"={X['isp_sps']}*{X['g0']}*LN({X['m_csm']}/{R['m_c']})", "м/с", "", "0.0")
    put(RIGHT, "prop_tei", "Израсходовано топлива", f"={X['m_csm']}-{R['m_c']}", "кг", "", "0.0")
    put(RIGHT, "E2", "Удельная энергия относительно Луны", f"=({R['vr_c']}^2+{R['vt_c']}^2)/2-{X['mu_m']}/{R['r_c']}", "м²/с²", "> 0: гипербола", "0")
    put(RIGHT, "dv_imp", "ΔV импульсная (та же энергия)", f"=SQRT(2*({R['E2']}+{X['mu_m']}/{R['r_orb']}))-{R['v_orb']}", "м/с",
        "мгновенный импульс с круговой орбиты", "0.0")
    put(RIGHT, "gl_tei", "Гравитационные потери TEI", f"={R['dv_tei']}-{R['dv_imp']}", "м/с", "из-за конечной длительности работы", "0.00")
    put(RIGHT, "arc_tei", "Угол, пройденный за время работы SPS", f"=DEGREES({TE}D{last})", "град", "", "0.00")
    close(RIGHT)

    # ---------- 5 -------------------------------------------------------------------------------
    block(RIGHT, "5. Перелёт Луна -> Земля (сопряжённые конические сечения)")
    mum, MU, RS, D = X["mu_m"], X["mu"], X["Rsoi"], X["D"]
    put(RIGHT, "lam", "Точка выхода из сферы действия λ2 (подобрана)", par["tei"]["lam"], "град",
        "угол при Луне от направления на Землю, в сторону, противоположную движению Луны", "0.00000", YELLOW)
    put(RIGHT, "h2", "Момент количества движения относительно Луны", f"={R['r_c']}*{R['vt_c']}", "м²/с", "", "0")
    put(RIGHT, "e2", "Эксцентриситет гиперболы", f"=SQRT(1+2*{R['E2']}*{R['h2']}^2/{mum}^2)", "-", "", "0.00000")
    put(RIGHT, "p2", "Фокальный параметр гиперболы", f"={R['h2']}^2/{mum}", "м", "", "0")
    put(RIGHT, "a2", "Действительная полуось гиперболы", f"={mum}/(2*{R['E2']})", "м", "", "0")
    put(RIGHT, "rp2", "Радиус периселения гиперболы", f"={R['p2']}/(1+{R['e2']})", "м", "", "0")
    put(RIGHT, "vinf", "Гиперболический избыток скорости V∞", f"=SQRT(2*{R['E2']})", "м/с", "", "0.0")
    put(RIGHT, "nu_c", "Истинная аномалия в момент выключения", f"=ATAN2({R['p2']}/{R['r_c']}-1,{R['vr_c']}*{R['h2']}/{mum})", "рад", "", "0.000000")
    put(RIGHT, "nu_x", "Истинная аномалия на границе сферы действия", f"=ACOS(({R['p2']}/{RS}-1)/{R['e2']})", "рад", "", "0.000000")
    hf = lambda nu: f"2*ATANH(SQRT(({R['e2']}-1)/({R['e2']}+1))*TAN({nu}/2))"
    put(RIGHT, "F_c", "Гиперболическая аномалия в момент выключения", "=" + hf(R["nu_c"]), "рад", "", "0.000000")
    put(RIGHT, "F_x", "Гиперболическая аномалия на границе", "=" + hf(R["nu_x"]), "рад", "", "0.000000")
    put(RIGHT, "t_soi", "Время до выхода из сферы действия", f"=SQRT({R['a2']}^3/{mum})*(({R['e2']}*SINH({R['F_x']})-{R['F_x']})-({R['e2']}*SINH({R['F_c']})-{R['F_c']}))/3600",
        "ч", "уравнение Кеплера для гиперболы", "0.0000")
    put(RIGHT, "v2", "Скорость относительно Луны на границе v2", f"=SQRT(2*({R['E2']}+{mum}/{RS}))", "м/с", "", "0.00")
    put(RIGHT, "dlt", "Угол v2 к радиусу-вектору от Луны", f"=ASIN({R['h2']}/({RS}*{R['v2']}))", "рад", "", "0.000000")
    put(RIGHT, "x3", "Точка выхода: x (от Земли к Луне)", f"={D}+{RS}*COS(PI()+RADIANS({R['lam']}))", "м", "Луна в точке (D; 0)", "0")
    put(RIGHT, "y3", "Точка выхода: y (по скорости Луны)", f"={RS}*SIN(PI()+RADIANS({R['lam']}))", "м", "", "0")
    put(RIGHT, "v3x", "Геоцентрическая скорость: Vx", f"={R['v2']}*(COS({R['dlt']})*COS(PI()+RADIANS({R['lam']}))+SIN({R['dlt']})*SIN(PI()+RADIANS({R['lam']})))",
        "м/с", "v2 (движение по часовой стрелке) + скорость Луны", "0.00")
    put(RIGHT, "v3y", "Геоцентрическая скорость: Vy", f"={R['v2']}*(COS({R['dlt']})*SIN(PI()+RADIANS({R['lam']}))-SIN({R['dlt']})*COS(PI()+RADIANS({R['lam']})))+{R['vm']}",
        "м/с", "", "0.00")
    put(RIGHT, "r3", "Расстояние от Земли на выходе", f"=SQRT({R['x3']}^2+{R['y3']}^2)", "м", "", "0")
    put(RIGHT, "v3", "Геоцентрическая скорость на выходе", f"=SQRT({R['v3x']}^2+{R['v3y']}^2)", "м/с", "", "0.00")
    put(RIGHT, "E3", "Удельная энергия геоцентрической орбиты", f"={R['v3']}^2/2-{MU}/{R['r3']}", "м²/с²", "< 0: эллипс", "0")
    put(RIGHT, "h3", "Момент количества движения", f"={R['x3']}*{R['v3y']}-{R['y3']}*{R['v3x']}", "м²/с", "", "0")
    put(RIGHT, "e3", "Эксцентриситет", f"=SQRT(1+2*{R['E3']}*{R['h3']}^2/{MU}^2)", "-", "", "0.000000")
    put(RIGHT, "p3", "Фокальный параметр", f"={R['h3']}^2/{MU}", "м", "", "0")
    put(RIGHT, "a3", "Большая полуось", f"=-{MU}/(2*{R['E3']})", "м", "", "0")
    put(RIGHT, "hp3", "Высота условного перигея", f"=({R['p3']}/(1+{R['e3']})-{X['Re']})/1000", "км", "перигей без атмосферы", "0.00")
    put(RIGHT, "nu3", "Истинная аномалия на выходе", f"=-ACOS(({R['p3']}/{R['r3']}-1)/{R['e3']})", "рад", "минус: до перигея", "0.000000")
    put(RIGHT, "nu4", "Истинная аномалия на входе в атмосферу", f"=-ACOS(({R['p3']}/({X['Re']}+{X['h_ei']})-1)/{R['e3']})", "рад", "", "0.000000")
    ee = lambda nu: f"2*ATAN2(SQRT(1+{R['e3']})*COS({nu}/2),SQRT(1-{R['e3']})*SIN({nu}/2))"
    put(RIGHT, "t_geo", "Время от выхода до входа в атмосферу",
        f"=SQRT({R['a3']}^3/{MU})*(({ee(R['nu4'])}-{R['e3']}*SIN({ee(R['nu4'])}))-({ee(R['nu3'])}-{R['e3']}*SIN({ee(R['nu3'])})))/3600",
        "ч", "уравнение Кеплера", "0.0000")
    put(RIGHT, "t_fl", "Перелёт: выключение SPS -> вход в атмосферу", f"={R['t_soi']}+{R['t_geo']}", "ч", "", "0.0000")
    put(RIGHT, "get_ei", "Вход в атмосферу, GET", f"=({X['get_tei']}+{R['tb']})/3600+{R['t_fl']}", "ч", "цель: факт 195:03:05,7", "0.00000")
    put(RIGHT, "v_ei", "Скорость входа (инерц.)", f"=SQRT(2*({R['E3']}+{MU}/({X['Re']}+{X['h_ei']})))", "м/с", "проверка: факт 11 032 м/с", "0.0")
    put(RIGHT, "gam", "Угол входа (инерц.)", f"=DEGREES(ATAN({R['e3']}*SIN({R['nu4']})/(1+{R['e3']}*COS({R['nu4']}))))", "град", "цель", "0.0000")
    put(RIGHT, "psi", "Точка включения SPS: угол от направления на Землю",
        f"=MOD(DEGREES(PI()+RADIANS({R['lam']})+({R['nu_x']}-{R['nu_c']}))+{R['arc_tei']}-(180-DEGREES({R['vm']}/{D}*({R['t_soi']}*3600+{R['tb']}))),360)",
        "град", "≈180° = обратная сторона Луны (TEI шёл без связи с Землёй)", "0.0")
    close(RIGHT)

    # ---------- 6 -------------------------------------------------------------------------------
    block(RIGHT, "6. Вход в атмосферу и приводнение (лист «Спуск в атмосфере»)")
    (u1, u2), (b1, b2), (d1, d2), (m1, m2) = (e[k] for k in ph)
    put(RIGHT, "t1", "Участок σ = 0 до выхода из погружения (подобран)", par["ent"]["t1"], "с", "угол траектории отн. воздуха = 0", "0.0000", YELLOW)
    put(RIGHT, "sigma", "Угол крена на 2-м участке σ₂ (подобран)", par["ent"]["sigma"], "град", "цель: дальность 1500 мор. миль", "0.0000", YELLOW)
    put(RIGHT, "t2", "Участок с креном до ввода тормозных (подобран)", par["ent"]["t2"], "с", "до высоты ввода тормозных", "0.0000", YELLOW)
    put(RIGHT, "t3", "Спуск на тормозных (подобран)", par["ent"]["t3"], "с", "до высоты ввода основных", "0.0000", YELLOW)
    put(RIGHT, "t4", "Спуск на основных (подобран)", par["ent"]["t4"], "с", "до высоты 0", "0.0000", YELLOW)
    put(RIGHT, "v_rel0", "Скорость относительно воздуха на входе", ref(EN, "M", u1), "м/с", "атмосфера вращается вместе с Землёй", "0.0")
    put(RIGHT, "g_rel0", "Угол входа относительно воздуха", ref(EN, "Z", u1), "град", "", "0.000")
    put(RIGHT, "n_1", "Перегрузка: 1-й пик", f"=MAX({EN}X{u1}:X{u2})", "g", "участок σ = 0", "0.00")
    put(RIGHT, "n_2", "Перегрузка: 2-й пик", f"=MAX({EN}X{b1}:X{b2})", "g", "участок с креном", "0.00")
    put(RIGHT, "h_n1", "Высота 1-го пика", f"=INDEX({EN}H{u1}:H{u2},MATCH({R['n_1']},{EN}X{u1}:X{u2},0))", "км", "", "0.0")
    put(RIGHT, "qmax", "Максимальный тепловой поток", f"=MAX({EN}Y{u1}:Y{b2})/1E6", "МВт/м²", "Саттон-Грейвс, конвективный", "0.000")
    put(RIGHT, "Qsum", "Тепло на 1 м² за вход", f"={EN}AB{b2}/1E6", "МДж/м²", "", "0.0")
    put(RIGHT, "hmin", "Минимальная высота 1-го погружения", f"={EN}H{u2}", "км", "", "0.00")
    put(RIGHT, "v_dr", "Скорость при вводе тормозных", ref(EN, "M", d1), "м/с", "", "0.0")
    put(RIGHT, "v_mn", "Скорость при вводе основных", ref(EN, "M", m1), "м/с", "", "0.0")
    put(RIGHT, "n_mn", "Перегрузка при раскрытии основных", f"=MAX({EN}X{m1}:X{m2})", "g", "", "0.00")
    put(RIGHT, "v_spl", "Скорость приводнения", ref(EN, "M", m2), "м/с", "", "0.00")
    put(RIGHT, "v_eq", "Установившаяся скорость у воды", f"=SQRT(2*{X['m_spl']}*{X['g0']}/(INDEX({ATM[2]},1)*({X['n_mn']}*{X['cx_mn']}*PI()*{X['d_mn']}^2/4+INDEX({CXT[1]},1)*{R['S_cm']})))",
        "м/с", "√(2mg / ρΣCxS)", "0.00")
    put(RIGHT, "t_ent", "Время от входа до приводнения", ref(EN, "B", m2), "с", "", "0.0")
    put(RIGHT, "rng", "Дальность от входа до приводнения", ref(EN, "AC", m2), "км", "цель", "0.00")
    put(RIGHT, "get_spl", "Приводнение, GET", f"={R['get_ei']}+{R['t_ent']}/3600", "ч", "", "0.00000")
    if KSP:
        put(RIGHT, "utc_spl", "Посадка, UT игры", f"={X['t0']}+{R['get_spl']}*3600", "с", "UT старта + MET", "0")
    else:
        put(RIGHT, "utc_spl", "Приводнение, UTC", f"={X['t0']}+{R['get_spl']}/24", "", "старт Saturn V + GET", "dd.mm.yyyy hh:mm:ss")
    close(RIGHT)

    # ---------- 7: сравнение ----------------------------------------------------------------------
    r0 = max(nxt.values()) + 1
    ws.cell(r0, 1, "7. Сравнение с полётом в KSP (" + LOG.rstrip("/") + ")" if KSP else "7. Сравнение с полётом Apollo 11").font = Font(name="Arial", size=12, bold=True)
    ws.cell(r0, 1).fill = HEAD
    ws.merge_cells(start_row=r0, start_column=1, end_row=r0, end_column=6)
    hdr = ["Параметр", "Модель", "KSP" if KSP else "Apollo 11", "Отклонение", "Ед.", "Примечание"]
    for i, h in enumerate(hdr):
        c = ws.cell(r0 + 1, 1 + i, h)
        c.font, c.alignment = Font(name="Arial", size=10, bold=True), Alignment(horizontal="center", vertical="center")
    comp = [
        ("Время работы APS", R["t_b"], X["t_aps"], "с", "проверка", "0.0"),
        ("Характеристическая скорость взлёта", R["dv_c"], X["dv_aps"], "м/с", "проверка", "0.0"),
        ("Израсходовано топлива при взлёте", R["prop"], f"{X['m_lm']}-{X['m_lm_orb']}", "кг", "проверка (по плановой массе на орбите)", "0.0"),
        ("Перицентр начальной орбиты", R["peri"], f"{X['peri_ins']}/1000", "км", "проверка", "0.00"),
        ("Апоцентр начальной орбиты", R["apo"], f"{X['apo_ins']}/1000", "км", "цель подбора", "0.00"),
        ("Интервал CSI -> CDH", R["t_cc"], R["t_cc_f"], "мин", "проверка", "0.00"),
        ("Импульс TEI (характеристический)", R["dv_tei"], X["dv_tei"], "м/с", "проверка", "0.0"),
        ("Время работы SPS на TEI", R["tb"], X["t_sps"], "с", "проверка", "0.0"),
        ("Время входа в атмосферу, GET", R["get_ei"], f"{X['get_ei']}/3600", "ч", "цель подбора", "0.0000"),
        ("Угол входа (инерц.)", R["gam"], X["gam_ei"], "град", "цель подбора", "0.000"),
        ("Скорость входа (инерц.)", R["v_ei"], X["v_ei"], "м/с", "проверка", "0.0"),
        ("Перегрузка, 1-й пик", R["n_1"], X["n1"], "g", "проверка", "0.00"),
        ("Перегрузка, 2-й пик", R["n_2"], X["n2"], "g", "проверка", "0.00"),
        ("Дальность от входа до приводнения", R["rng"], f"{X['range']}/1000", "км", "цель подбора", "0.0"),
        ("Время от входа до приводнения", R["t_ent"], f"{X['get_spl']}-{X['get_ei']}", "с", "проверка", "0.0"),
        ("Скорость приводнения", R["v_spl"], X["v_spl"], "м/с", "проверка", "0.00"),
    ]
    if KSP:
        comp = [
            ("Время работы двигателя взлётной ступени", R["t_b"], X["t_aps"], "с", "проверка", "0.0"),
            ("Характеристическая скорость взлёта", R["dv_c"], X["dv_aps"], "м/с", "проверка", "0.0"),
            ("Израсходовано топлива при взлёте", R["prop"], f"{X['m_lm']}-{X['m_lm_orb']}", "кг", "проверка", "0.0"),
            ("Перицентр начальной орбиты", R["peri"], f"{X['peri_ins']}/1000", "км", "проверка", "0.00"),
            ("Апоцентр начальной орбиты", R["apo"], f"{X['apo_ins']}/1000", "км", "цель подбора", "0.00"),
            ("Импульс TEI (характеристический)", R["dv_tei"], X["dv_tei"], "м/с", "проверка (в полёте TEI - с орбиты 14,7 км, в модели - 30 км)", "0.0"),
            ("Время работы двигателя на TEI", R["tb"], X["t_sps"], "с", "проверка", "0.0"),
            ("Время входа в атмосферу, MET", R["get_ei"], f"{X['get_ei']}/3600", "ч", "цель подбора", "0.0000"),
            ("Угол входа (инерц.)", R["gam"], X["gam_ei"], "град", "цель подбора", "0.000"),
            ("Скорость входа (инерц.)", R["v_ei"], X["v_ei"], "м/с", "проверка", "0.0"),
            ("Перегрузка выше 35 км", R["n_1"], X["n1"], "g", "проверка", "0.00"),
            ("Перегрузка ниже 35 км", R["n_2"], X["n2"], "g", "проверка", "0.00"),
            ("Перегрузка при полном раскрытии куполов", R["n_mn"], X["n_chute"], "g", "проверка", "0.00"),
            ("Дальность от входа до посадки", R["rng"], f"{X['range']}/1000", "км", "проверка", "0.0"),
            ("Время от входа до посадки", R["t_ent"], f"{X['get_spl']}-{X['get_ei']}", "с", "проверка", "0.0"),
            ("Скорость посадки", R["v_spl"], X["v_spl"], "м/с", "проверка", "0.00"),
        ]
    for i, (label, model, fact, unit, note, fmt) in enumerate(comp):
        r = r0 + 2 + i
        cells = [label, f"={model}", f"={fact}", "цель" if "цель" in note else f"=(B{r}-C{r})/ABS(C{r})", unit, note]
        for j, v in enumerate(cells):
            c = ws.cell(r, 1 + j, v)
            c.font = FONT
            c.border = Border(top=THIN, bottom=THIN, left=THIN, right=THIN)
            c.alignment = Alignment(horizontal="left" if j in (0, 5) else "center", vertical="center", indent=int(j in (0, 5)))
        ws.cell(r, 2).number_format = ws.cell(r, 3).number_format = fmt
        ws.cell(r, 4).number_format = "+0.0%;-0.0%;0.0%"
    for r in range(r0 + 1, r0 + 2):
        for j in range(6):
            ws.cell(r, 1 + j).border = Border(top=THIN, bottom=THIN, left=THIN, right=THIN)
    for letter, width in dict(A=50, B=16, C=12, D=44, E=3, F=56, G=16, H=12, I=50).items():
        ws.column_dimensions[letter].width = width
    R["_comp_row"] = r0 + 2
    return R


# ==================================================================================================
def main(path=OUT, src=SRC):
    wb = load_workbook(path) if os.path.exists(path) else Workbook()
    if "Sheet" in wb.sheetnames and len(wb.sheetnames) == 1:
        del wb["Sheet"]
    for name in (CALC, ASC, TEI, ENT):  # повторный запуск по уже рассчитанной книге
        if name in wb:
            del wb[name]
    write_inputs(wb, read_shared(src))
    p = read_inputs(wb[IN])

    # 1. взлёт с Луны
    pa = solve_ascent(p)
    asc = ascent(p, pa)
    y = asc[-1][1][-1]
    # 2. сближение
    rdv = rendezvous(p, y["U"] * 1e3, y["T"] * 1e3)
    # 3. TEI и перелёт
    pt = solve_tei(p)
    tei = tei_burn(p, pt["tb"])
    c = tei[0][1][-1]
    q = return_conic(p, (c["C"], c["E"], c["F"]), pt["lam"])
    # 4. вход в атмосферу и парашюты: начальное состояние - из перелёта
    pe = solve_entry(p, q["v_ei"], q["gam"])
    ent = fly_entry(p, entry_start(p, q["v_ei"], q["gam"]), pe)

    # самопроверка схемы: в пустоте характеристическая скорость = формула Циолковского
    assert abs(y["Q"] - p["isp_aps"] * p["g0"] * log(p["m_lm"] / y["G"])) < 0.5, "шаг интегрирования велик"
    assert abs(c["P"] - p["isp_sps"] * p["g0"] * log(p["m_csm"] / c["G"])) < 0.5

    par = dict(asc=pa, rdv=rdv, tei=pt, ent=pe)
    # номера строк на листах траекторий: число шагов участков известно заранее
    rows, i = dict(asc=[], tei=(2, 2 + tei[0][0][3]), ent={}), 1
    for (name, mode, dur, n, _), _ in asc:
        rows["asc"].append((i + 1, i + n + 1))
        i += n + 1
    i = 1
    for (name, mode, dur, n, _), _ in ent:
        rows["ent"][name] = (i + 1, i + n + 1)
        i += n + 1
    ws, R, bands, helpers = write_calc(wb, p, par)
    R = fill_calc(wb, ws, R, bands, helpers, p, par, rows)
    K = {k: CL + v for k, v in R.items() if not k.startswith("_")}
    K["dt"] = [f"({X['t_vert']}/{asc[0][0][3]})", f"({K['asc_t2']}/{asc[1][0][3]})"]
    K["dt_tei"] = f"({K['tb']}/{tei[0][0][3]})"
    K["dt_e"] = [f"({K[f't{k}']}/{n})" for k, n in zip((1, 2, 3, 4), ENTRY_N)]
    write_ascent(wb, asc, K)
    write_tei(wb, tei, K)
    write_entry(wb, ent, K)
    if KSP:
        rename_ksp(wb)
    wb.save(path)

    z = ent[-1][1][-1]
    n1 = max(r["X"] for r in ent[0][1])
    n2 = max(r["X"] for r in ent[1][1])
    print(f"взлёт с {'Муны' if KSP else 'Луны'}: {p['t_vert'] + pa['t2']:.1f} с, орбита {y['U']:.1f} x {y['T']:.1f} км, ΔV {y['Q']:.1f} м/с")
    print(f"сближение: CSI {rdv['dv_csi']:.2f}, CDH {rdv['dv_cdh']:.2f}, TPI {rdv['dv_tpi']:.2f}, торможение {rdv['dv_br']:.2f} м/с")
    print(f"TEI: {pt['tb']:.1f} с, ΔV {c['P']:.1f} м/с, λ2 = {pt['lam']:.3f}°, перелёт {q['t_fl'] / 3600:.3f} ч, "
          f"V вх = {q['v_ei']:.1f} м/с, угол {q['gam']:.3f}°")
    print(f"вход: крен {pe['sigma']:.2f}°, перегрузка {n1:.2f} / {n2:.2f} g, дальность {z['AC']:.1f} км, "
          f"{'посадка' if KSP else 'приводнение'} через {z['B']:.1f} с со скоростью {z['M']:.2f} м/с")
    print("записано:", path, "- откройте в Excel, формулы пересчитаются при открытии")
    return p, par, asc, rdv, tei, q, ent, R


if __name__ == "__main__":
    main(*sys.argv[1:2])
