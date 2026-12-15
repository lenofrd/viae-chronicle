from scripts.review_world import summarize
from vale.core.event_log import EventLog


def test_review_counts_individuals_and_preserves_first_harvest():
    log = EventLog()
    assert summarize(log.conn)["events"] == 0
    log.append(1, "wildlife_died", {"cause": "natural", "count": 8})
    log.append(1, "wildlife_predated", {"count": 2})
    log.append(1, "agent_died", {"cause": "hunger"})
    for tick in (2, 3):
        log.append(tick, "agent_action_taken", {
            "action": "harvest", "crop": "grain", "moisture": 0.8,
            "grain_before": 0, "grain_after": tick,
        })
    log.conn.execute("PRAGMA query_only = ON")
    report = summarize(log.conn)
    assert report["events"] == 5
    assert report["bird_counts"] == {"death_natural": 8, "wildlife_predated": 2}
    assert report["human_deaths"] == {"hunger": 1}
    assert report["predation_tick_range"] == [1, 1]
    assert report["harvest_actions"] == {"grain moisture=0.8": 2}
    assert report["first_harvest_by_group"]["grain moisture=0.8"]["grain_after"] == 2
    log.conn.close()
