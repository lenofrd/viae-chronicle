import pytest

from scripts.move_experiment import MoveTrial, REVIEW
from vale.core.config_loader import LoadedConfig, load_config
from vale.core.event_log import EventLog
from vale.core.world import World
from vale.domains.society.agents import AgentModule
from vale.domains.society.households import living_households
from vale.world.xigu import build_xigu_agents_config, generate_xigu_town


@pytest.mark.parametrize("mode", ["stay", "all"])
def test_moves_respect_vacancies_and_pay_for_transport(mode):
    base = load_config("brookvale-town-001")
    town = generate_xigu_town(base_spatial=base.spatial)
    cfg = LoadedConfig(
        base.world, base.natural_params, town.spatial,
        build_xigu_agents_config(town, base.agents.tuning, base.agents),
        town.terrain, town.resources,
    )
    log = EventLog()
    try:
        world = World(cfg.world.world_id, log, cfg.world.start_tick, cfg)
        AgentModule()._ensure_agents(world, cfg.agents)
        homes = living_households(world)
        for h in homes:
            h.grain = 10
            h.meat = h.vegetable = h.fish = 0
        need = {h.household_id: 25 for h in homes}
        previous = {h.home_node for h in homes}
        trial = MoveTrial(mode)
        world.current_tick = REVIEW
        trial(world, homes, need)
        assert trial.applicants
        assert bool(trial.moves) == (mode == "all")
        assert len(trial.moves) <= trial.vacancies
        assert len({h.home_node for h in homes}) == len(homes)
        assert sum(h.grain for h in homes) == 10 * len(homes) - 0.25 * len(trial.moves)
        for move in trial.moves:
            assert move["after"] not in previous
            assert move["new_tu"] <= 10 < move["old_tu"]
        assert len(log.by_type("household_relocated")) == len(trial.moves)
    finally:
        log.close()
