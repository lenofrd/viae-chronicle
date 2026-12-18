"""Two-store water balance prototype. Depths in mm over the effective catchment."""
from pathlib import Path
import json
from statistics import mean

from vale.world.nature import make_terrain
from vale.world.xigu import XiguGenerationConfig


from vale.core.config_loader import load_config
from vale.domains.environment.hydrology import basin_balance


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    params = load_config("brookvale-town-001").natural_params.hydrology_evolution.catchment
    for label in ("normal", "dry"):
        data = json.loads((args.source / (label + ".json")).read_text())
        terrain = make_terrain(XiguGenerationConfig(seed=data["seed"]))
        slope = mean(cell.slope for cell in terrain)
        for rate in (0.02, 0.05, 0.1):
            settings = params.model_copy(update={"drainage_fraction": rate})
            soil, aquifer = 60, 300
            rows = []
            for row in data["rows"]:
                flux = basin_balance(soil, aquifer, row["rain"], slope, settings)
                flux["error"] = (soil + aquifer + row["rain"] - sum(
                    flux[k] for k in ("soil", "aquifer", "evaporation", "runoff", "outflow")))
                if abs(flux["error"]) > 1e-9:
                    raise ValueError(flux)
                soil, aquifer = flux["soil"], flux["aquifer"]
                rows.append(dict(day=row["day"], **flux))
            result = dict(seed=data["seed"], slope=slope, drainage=rate, rows=rows)
            (args.output / f"{label}-{rate}.json").write_text(json.dumps(result))
            print(label, rate, [(r["day"], round(r["soil"], 2), round(r["aquifer"]/500, 4))
                                for r in rows if r["day"] in (360,450,540,1080)],
                  max(abs(r["error"]) for r in rows))
