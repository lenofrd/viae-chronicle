"""Independent end-of-day household balances and transaction evidence."""
from collections import Counter, defaultdict
import json


class Audit:
    def __init__(self):
        self.balances = {}
        self.events = []
        self.omitted_actions = 0
        self.births = {}
        self.homes = {}
        self.routes = []
        self.loans = {}

    def snapshot(self, world, day):
        if not self.balances:
            from vale.core.calendar import start_day_of_year
            cfg = world.config
            initial = cfg.natural_params.climate_initial
            self.schedule = dict(start=cfg.world.start_tick,
                                 first=start_day_of_year(initial.season, initial.season_progress or 0),
                                 windows={name: season.work_window_tu for name, season in
                                          cfg.natural_params.climate_evolution.seasons.items()})
            self.roads = [[edge.from_id, edge.to_id, edge.one_way_tu]
                          for edge in cfg.spatial.distance_edges]
            self.roads.extend([node.id, "well", node.travel_cost_from_well_tu]
                              for node in cfg.spatial.nodes if node.travel_cost_from_well_tu is not None)
        human = world.state.human
        tuning = world.config.agents.tuning
        self.fields = list(tuning.physiology.food_fields)
        self.resources = list(dict.fromkeys([*self.fields, "coin", "water", "cloth",
                                             "firewood", "hardwood", "herbs"]))
        self.water = tuning.water.water_per_meal
        self.cost = tuning.physiology.eat_grain_cost
        self.relief = tuning.physiology.eat_hunger_reduction
        self.minor = tuning.consumption.minor_food_share
        self.age = tuning.dependency.max_age
        self.births.update({k: a.birth_tick for k, a in human.agents.items()})
        totals = Counter()
        homes = {}
        loans = []
        for h in human.households.values():
            stock = Counter()
            for f in self.resources:
                stock[f] = cents(getattr(h, f))
            for debt in h.debts:
                stock["debt/" + debt.resource] += cents(debt.amount)
                loans.append([debt.debt_id, h.household_id, debt.creditor_household_id,
                              debt.resource, cents(debt.amount)])
            totals.update(stock)
            homes[h.household_id] = dict(stock)
        self.homes[str(day)] = homes
        self.loans[str(day)] = loans
        self.balances[str(day)] = dict(totals)

    def record(self, day, kind, raw, action=None):
        if kind == "assisted_meal":
            action = json.loads(raw)
            self.routes.append([day, action["helper"], "care", *([action["home_node"]] * 4),
                                0, action["duration"], action["remaining"], 0, 0])
            kind = "agent_action_taken"
        if kind == "market_day_summary":
            summary = json.loads(raw)
            for visitor in summary["participants"]:
                self.routes.append([day, visitor["agent_id"], "market", visitor["home_node"],
                                    visitor["origin_node"], summary["market_node"], visitor["home_node"],
                                    visitor["travel_tu"], visitor["travel_tu"], None, 0, 0])
        if kind == "agent_action_taken" and action and "origin_node" in action:
            self.routes.append([day, *[action[k] for k in (
                "agent_id", "action", "home_node", "origin_node", "target_node", "location_after",
                "round_trip_tu", "tu_spent", "tu_remaining", "uncommitted_idle_tu", "return_reserved_tu")]])
        if kind.startswith(("water_", "debt_", "inheritance_", "trade_", "community_")) or kind in (
            "household_registered", "agent_action_taken", "gather_success", "household_split",
            "marriage_assets_transferred", "weave_success", "construction_project_created"
        ):
            p = action if action is not None else json.loads(raw)
            if kind == "agent_action_taken":
                # Other actions remain in the population trace. Only these enter the ledger.
                if p["action"] not in ("eat", "harvest", "collect_water"):
                    self.omitted_actions += 1
                    return
                if p["action"] == "eat":
                    from vale.domains.society.agents.demographics import age_years
                    minor = age_years(self.births[p["agent_id"]], day) < self.age
                    p["meal_cost"] = self.cost * (self.minor if minor else 1)
                p = {k: v for k, v in p.items() if k in (
                    "agent_id", "household_id", "action", "meal_cost", "crop", "expected_yield",
                    "hunger_before", "hunger_after") or k.endswith(("_before", "_after"))
                    and k.rsplit("_", 1)[0] in [*self.fields, "water", "coin"]}
            self.events.append([day, kind, p])


def cents(value):
    return round(value * 100)


def audit_routes(data):
    """Rebuild shortest paths independently of the runtime Dijkstra index."""
    from vale.core.calendar import calendar_from_tick, season_for_month

    roads = data["roads"]
    nodes = sorted({n for a, b, _ in roads for n in (a, b)})
    dist = {a: {b: 0 if a == b else float("inf") for b in nodes} for a in nodes}
    for a, b, weight in roads:
        if weight < 0:
            raise ValueError("negative travel time")
        dist[a][b] = dist[b][a] = min(dist[a][b], weight)
    for k in nodes:
        for a in nodes:
            for b in nodes:
                dist[a][b] = min(dist[a][b], dist[a][k] + dist[k][b])
    schedule = data["schedule"]
    errors = []
    today = {}
    last = None
    for day, who, job, home, origin, target, end, travel, spent, left, idle, reserve in data["routes"]:
        if day != last:
            today.clear()
            month = calendar_from_tick(day, schedule["start"], schedule["first"])[1]
            window = schedule["windows"][season_for_month(month).value]
            last = day
        location, available = today.get(who, (home, window))
        if origin != location or end != (home if job in ("collect_water", "market") else target):
            errors.append([day, who, job, "location", location, origin, target, end])
        if not all(n in dist and dist[n][home] < float("inf") for n in (origin, target, end)):
            errors.append([day, who, job, "disconnected"])
            continue
        extra = dist[origin][target] + dist[target][home] - dist[origin][home]
        if abs(extra - travel) > 0.001 or abs(dist[end][home] - reserve) > 0.001:
            errors.append([day, who, job, "route", extra, travel, reserve])
        if (spent < travel or idle < 0 or idle > spent or spent > available + 0.0011
                or (left is not None and abs(available - spent - left) > 0.0011)):
            errors.append([day, who, job, "budget", available, spent, left, idle])
        today[who] = (end, (left if left is not None else available - spent) + idle)
    return errors


def audit_loans(data):
    """Rebuild each obligation from events, separating debt from the stock it financed."""
    by_day = defaultdict(list)
    for day, kind, p in data["events"]:
        if kind.startswith("debt_") or kind == "household_split":
            by_day[day].append((kind, p))
    errors = []
    ledger = Counter()
    issued = set()
    for day in sorted(map(int, data["loans"])):
        for kind, p in by_day[day]:
            if kind == "household_split":
                for record in p["new_debt_records"]:
                    child = record["debt_id"]
                    parent = child.rsplit("/", 1)[0]
                    tail = record["creditor_household_id"], record["resource"]
                    amount = cents(record["amount"])
                    ledger[parent, p["source_household_id"], *tail] -= amount
                    ledger[child, p["new_household_id"], *tail] += amount
                continue
            loan = p.get("debt_id")
            resource = p.get("resource") or p.get("debt_type")
            if not loan or not resource:
                errors.append([day, kind, "untyped", loan])
                continue
            creditor = p["creditor_household_id"]
            debtor = p.get("debtor_household_id")
            if kind == "debt_transferred":
                amount = cents(p["amount"])
                if debtor:
                    ledger[loan, debtor, p["from_household_id"], resource] -= amount
                    ledger[loan, debtor, p["to_household_id"], resource] += amount
                else:
                    ledger[loan, p["from_household_id"], creditor, resource] -= amount
                    ledger[loan, p["to_household_id"], creditor, resource] += amount
                continue
            key = loan, debtor, creditor, resource
            if kind == "debt_formed":
                if loan in issued or debtor == creditor:
                    errors.append([day, kind, "duplicate or self", loan])
                issued.add(loan)
                ledger[key] += cents(p["amount"])
            elif kind in ("debt_collected", "debt_repaid", "debt_forgiven", "debt_written_off"):
                ledger[key] -= cents(p["amount_paid"] if kind == "debt_collected" else p["amount"])
                if ledger[key] < 0 or ("remaining" in p and ledger[key] != cents(p["remaining"])):
                    errors.append([day, kind, list(key), ledger[key]])
            elif ledger[key] <= 0:
                errors.append([day, kind, "unknown obligation", loan])
        snapshot = Counter()
        for *key, value in data["loans"][str(day)]:
            if not key[0] or key[1] == key[2] or value <= 0 or tuple(key) in snapshot:
                errors.append([day, "invalid record", key, value])
            snapshot[tuple(key)] = value
        if snapshot != ledger:
            for key in sorted(set(ledger) | set(snapshot), key=str):
                if ledger[key] != snapshot[key]:
                    errors.append([day, list(key), ledger[key], snapshot[key]])
        ledger = snapshot
    return errors


def reconcile(data):
    fields = data["fields"]
    resources = data.get("resources", [*fields, "water", "coin"])
    flows = defaultdict(Counter)
    household_flows = defaultdict(Counter)
    counts = Counter()
    if data.get("omitted_actions"):
        counts["agent_action_taken"] = data["omitted_actions"]
    issues = defaultdict(list)
    if data.get("loans"):
        loan_errors = audit_loans(data)
        if loan_errors:
            issues["contract"] = loan_errors
    if data.get("routes"):
        route_errors = audit_routes(data)
        if route_errors:
            issues["route"] = route_errors
    meals = Counter()
    withdrawals = Counter()
    unknown_by_day = Counter()
    for day, kind, p in data["events"]:
        counts[kind] += 1
        flow = flows[day]
        opening_flow = flow.copy() if data.get("homes") else None
        if kind == "household_registered":
            for f in resources:
                flow[f] += cents(p.get("assets", {}).get(f, 0))
        elif kind == "agent_action_taken":
            action = p["action"]
            if action == "eat":
                stocks = [cents(p[f + "_before"]) for f in fields]
                for f, before in zip(fields, stocks):
                    flow[f] += cents(p[f + "_after"]) - before
                taken = sum(stocks) - sum(cents(p[f + "_after"]) for f in fields)
                cost = cents(p["meal_cost"])
                due = min(sum(stocks), cost)
                meals["count"] += 1
                meals["due"] += due
                meals["taken"] += taken
                if "relief" in data:
                    reduction = data["relief"] * taken / cost if cost else 0
                    expected = max(0, p["hunger_before"] - reduction)
                    if abs(expected - p["hunger_after"]) > 0.010001:
                        issues["nutrition"].append([day, p["agent_id"], taken, cost, expected, p["hunger_after"]])
                if taken != due or (taken == 0 and p["hunger_after"] < p["hunger_before"]):
                    issues["meal"].append(dict(day=day, agent=p["agent_id"], stocks=stocks,
                                               cost=cost, taken=taken, due=due,
                                               mixed=max(stocks) < cost <= sum(stocks)))
                water = cents(data["water"])
                flow["water"] -= water
                if cents(p["water_before"]) - cents(p["water_after"]) != water:
                    issues["cooking"].append([day, p["agent_id"]])
            elif action == "collect_water":
                withdrawals[day, p["household_id"]] -= cents(p["water_after"]) - cents(p["water_before"])
            elif action == "harvest":
                flow[p["crop"]] += cents(p["expected_yield"])
        elif kind == "gather_success" and p["output_field"] in resources:
            flow[p["output_field"]] += cents(p["amount"])
        elif kind == "weave_success" and "cloth" in resources:
            flow["cloth"] += cents(p["amount"])
        elif kind == "construction_project_created":
            for item, cost in p["project"]["materials_required"].items():
                if item in resources:
                    flow[item] -= cents(cost)
        elif kind in ("water_withdrawn", "water_source_regenerated", "water_consumed"):
            amount = cents(p["amount"])
            if kind == "water_consumed":
                flow["water"] -= amount
                if cents(p["before"]) - cents(p["after"]) != amount:
                    issues["drinking"].append([day, p["household_id"]])
            else:
                sign = -1 if kind == "water_withdrawn" else 1
                if sign == -1:
                    flow["water"] += amount
                    withdrawals[day, p["requester_id"]] += amount
                if abs(p["stock_after"] - p["stock_before"] - sign * p["amount"]) > 1e-6:
                    issues["source"].append([day, kind])
        elif kind == "inheritance_escheated" and p["item"] in resources:
            flow[p["item"]] -= cents(p["amount"])
        elif kind in ("debt_formed", "debt_repaid", "debt_collected", "debt_forgiven", "debt_written_off"):
            f = p.get("resource", p.get("debt_type"))
            amount = cents(p["amount_paid"] if kind == "debt_collected" else p["amount"])
            if not f:
                unknown_by_day[day] += amount
                issues["untyped_debt"].append(dict(day=day, kind=kind, amount=amount,
                                                   reason=p.get("reason"), debtor=p.get("debtor_household_id"),
                                                   creditor=p.get("creditor_household_id")))
            flow["debt/" + (f or "?")] += amount if kind == "debt_formed" else -amount
            if kind == "debt_formed" and f:
                for side, sign in (("creditor", -1), ("debtor", 1)):
                    key = side + "_" + f
                    if key + "_before" in p and (
                        cents(p[key + "_after"]) - cents(p[key + "_before"]) != sign * amount
                    ):
                        issues["loan"].append([day, side, f, amount])
        elif kind in ("trade_executed", "marriage_assets_transferred", "household_split"):
            if kind == "household_split":
                before = [p["assets_before"]]
                after = [p["source_assets_after"], p["new_assets"]]
            else:
                sides = ("seller_inv", "buyer_inv") if kind == "trade_executed" else (
                    "from_inventory", "to_inventory")
                before = [p[s + "_before"] for s in sides]
                after = [p[s + "_after"] for s in sides]
            for f in resources:
                delta = sum(cents(a.get(f, 0)) for a in after) - sum(cents(a.get(f, 0)) for a in before)
                if delta:
                    issues["transfer"].append([day, kind, f, delta])

        if opening_flow is not None:
            delta = flow.copy()
            delta.subtract(opening_flow)
            home = p.get("household_id") or p.get("deceased_household_id") or p.get("requester_id")
            if kind == "construction_project_created":
                home = p["project"]["household_id"]
            if any(delta.values()):
                household_flows[day, home].update(delta)
            if kind in ("debt_formed", "debt_collected", "debt_repaid"):
                paid = amount if kind == "debt_formed" else -amount
                household_flows[day, p["debtor_household_id"]][f] += paid
                household_flows[day, p["creditor_household_id"]][f] -= paid
            if kind == "inheritance_executed" and p["item"] in resources:
                moved = cents(p["amount"])
                household_flows[day, p["deceased_household_id"]][p["item"]] -= moved
                household_flows[day, p["heir_household_id"]][p["item"]] += moved
            if kind == "debt_transferred" and not p.get("debtor_household_id"):
                key = "debt/" + p["resource"]
                moved = cents(p["amount"])
                household_flows[day, p["from_household_id"]][key] -= moved
                household_flows[day, p["to_household_id"]][key] += moved
            if kind in ("trade_executed", "marriage_assets_transferred", "household_split"):
                left, right = {
                    "trade_executed": ("seller", "buyer"),
                    "marriage_assets_transferred": ("from", "to"),
                    "household_split": ("source", "new"),
                }[kind]
                for field in resources:
                    change = cents(after[0].get(field, 0)) - cents(before[0].get(field, 0))
                    household_flows[day, p[left + "_household_id"]][field] += change
                    household_flows[day, p[right + "_household_id"]][field] -= change

            if kind == "household_split":
                for record in p["new_debt_records"]:
                    key = "debt/" + record["resource"]
                    amount = cents(record["amount"])
                    household_flows[day, p["source_household_id"]][key] -= amount
                    household_flows[day, p["new_household_id"]][key] += amount

    for day, worker, employer, cost, *_ in data.get("contracts", []):
        household_flows[day, employer]["grain"] -= cost
        household_flows[day, worker]["grain"] += cost
    for day, crop, owner, gross, shares in data.get("distributions", []):
        household_flows[day, owner][crop] -= gross
        for recipient, share in shares.items():
            household_flows[day, recipient][crop] += share
    for (day, home), amount in withdrawals.items():
        if amount:
            issues["withdrawal"].append([day, home, amount])
    ambiguous = {}
    balances = {int(d): Counter(v) for d, v in data["balances"].items()}
    for day in range(min(balances) + 1, max(balances) + 1):
        if data.get("homes"):
            prev = data["homes"][str(day-1)]
            curr = data["homes"][str(day)]
            for home in sorted(set(prev) | set(curr)):
                diff = Counter(curr.get(home, {}))
                diff.subtract(prev.get(home, {}))
                diff.subtract(household_flows[day, home])
                for field, value in diff.items():
                    if value:
                        issues["household"].append([day, home, field, value])
        residual = balances[day].copy()
        residual.subtract(balances[day - 1])
        residual.subtract(flows[day])
        # A matching aggregate does not identify the resource of each write-off.
        if day in unknown_by_day:
            typed = {k: -v for k, v in residual.items() if k.startswith("debt/") and k != "debt/?" and v}
            if (all(n > 0 for n in typed.values())
                    and sum(typed.values()) == residual["debt/?"] == unknown_by_day[day]):
                ambiguous[day] = typed
                for name in [*typed, "debt/?"]:
                    del residual[name]
        for key, value in residual.items():
            if value:
                issues["daily"].append([day, key, value])
    return dict(meals=meals, counts=counts, untyped_reconciliation=ambiguous, issues=dict(issues), opening=balances[min(balances)],
                closing=balances[max(balances)], days=len(balances)-1)
