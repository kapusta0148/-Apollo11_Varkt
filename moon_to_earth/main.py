"""Участок Луна -> Земля: пересчитать книгу Apollo-11_Return.xlsx и построить графики в results/.

    python moon_to_earth/main.py
"""
import os

import apollo_return
import plots

if __name__ == "__main__":
    p, par, asc, rdv, tei, q, ent, R = apollo_return.main()
    q = dict(q, lam_deg=par["tei"]["lam"], dv=tei[0][1][-1]["P"])
    out = os.path.normpath(os.path.join(apollo_return.HERE, "..", "results"))
    for f in plots.make_all(p, asc, tei, q, ent, out):
        print("график:", os.path.relpath(f, os.path.join(apollo_return.HERE, "..")))
