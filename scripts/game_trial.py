"""Isolate travel time after binding game to the actual wildlife pool."""
import argparse
from pathlib import Path
from scripts.joint_audit import run


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("output", type=Path)
    p.add_argument("--travel", type=float, default=1)
    args = p.parse_args()

    def configure(cfg):
        cfg.agents.tuning.gathering.actions["hunt"].target_node = "game_trail"
        for edge in cfg.spatial.distance_edges:
            edge.one_way_tu = round(edge.one_way_tu * args.travel, 5)

    run(args.output, 20261121, 60, configure=configure)
