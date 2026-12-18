"""Test habitat sensitivity in the absence of human activity."""
import argparse
import json
from pathlib import Path
from unittest.mock import patch

from scripts.valley_pair import observe
from vale.domains.environment import vegetation
from vale.domains.wildlife import population


def run(output, days, seed, saturation=None, share=None, root_water=False):
    if saturation is not None and not 0 < saturation <= 1:
        raise ValueError("cover at saturation must be in (0,1]")
    output.mkdir(parents=True)
    original = population._capacity

    def capacity(world, params, patch_id, species_id):
        cover = world.state.environment.vegetation_patches[patch_id].cover
        return original(world, params, patch_id, species_id) * min(1, cover / saturation)

    def legacy_gear(world, params):
        return params.water_factor_by_gear[world.state.environment.irrigation_gear]

    with (
        patch.object(population, "_capacity", capacity if saturation is not None else original),
        patch.object(vegetation, "_water_factor", vegetation._water_factor if root_water else legacy_gear),
    ):
        result = observe(seed, days, False, share=share)
    result.update(seed=seed, saturation=saturation, share=share, root_water=root_water)
    (output / "normal.json").write_text(json.dumps(result), encoding="utf8")
    if result["audit"]["errors"]:
        raise ValueError(result["audit"]["errors"][0])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--days", type=int, default=3600)
    parser.add_argument("--seed", type=int, default=20261121)
    parser.add_argument("--saturation", type=float)
    parser.add_argument("--share", type=float)
    parser.add_argument("--root-water", action="store_true")
    run(**vars(parser.parse_args()))
