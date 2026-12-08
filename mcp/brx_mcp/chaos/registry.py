"""The three chaos-testing registries: ACTIONS, INVARIANTS and SCENARIOS.

Each is a plain dict filled by a decorator or a constructor, so a new entry is one function or one
declaration in one file, and nothing else in the framework changes (docs/chaos-testing.md).

* An ACTION is one thing that happens to the field (a hit, a node drop, an MC restart). It has two
  halves. `pick(world, rng)` reads the world and returns the concrete parameters, or None when the
  action cannot apply right now. `apply(world, **params)` does it. The runner records every picked
  action with its parameters in the trace, so `replay` runs the same actions without the RNG.
* An INVARIANT is a rule the whole system must keep. `check(world)` raises `InvariantError` on a
  breach. Every invariant runs after every step of every scenario, unless its `when` says otherwise.
* A SCENARIO names a mode, a field size, a step count, action weights (or a fixed script), the
  config and the CI seeds.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable


class InvariantError(AssertionError):
    """An invariant broke. `name` is the invariant; the message says what and where."""

    def __init__(self, name: str, message: str):
        super().__init__(f"[{name}] {message}")
        self.name = name


# --------------------------------------------------------------------------------------- actions
@dataclass
class Action:
    name: str
    pick: Callable[..., dict | None]
    apply: Callable[..., Awaitable[Any]]
    doc: str = ""
    # Does this action end the match? The runner stops picking live actions after one.
    terminal: bool = False


ACTIONS: dict[str, Action] = {}


def action(name: str, *, pick: Callable[..., dict | None], terminal: bool = False):
    """Register an action. Decorate the APPLY coroutine and pass the PICK function:

        def _pick_hit(world, rng):
            return {"victim": 3, "shooter": 5}          # or None: not possible right now

        @action("hit", pick=_pick_hit)
        async def hit(world, victim, shooter): ...
    """
    def deco(apply):
        ACTIONS[name] = Action(name, pick, apply, (apply.__doc__ or "").strip(), terminal)
        return apply
    return deco


# ------------------------------------------------------------------------------------ invariants
@dataclass
class Invariant:
    name: str
    check: Callable[..., None]
    doc: str = ""
    # "step": after every step. "end": once, after the run's last step.
    when: str = "step"


INVARIANTS: dict[str, Invariant] = {}


def invariant(name: str, *, when: str = "step"):
    """Register an invariant. The function takes the world and raises `InvariantError` on a breach."""
    def deco(fn):
        INVARIANTS[name] = Invariant(name, fn, (fn.__doc__ or "").strip(), when)
        return fn
    return deco


# ------------------------------------------------------------------------------------- scenarios
@dataclass
class Scenario:
    name: str
    mode: str
    doc: str = ""
    nodes: int = 12
    steps: int = 30
    time_limit_s: int = 600
    # {action name: weight}. An action absent from the dict is never picked.
    weights: dict[str, float] = field(default_factory=dict)
    # A fixed list of {"name", "params"} steps instead of RNG picks (a regression scenario).
    script: list[dict] | None = None
    # Fixed operator actions before PUSH/START. A `field_join` step joins the player nodes.
    setup_script: list[dict] | None = None
    # Seeded operator actions after setup_script and before PUSH/START.
    setup_weights: dict[str, float] = field(default_factory=dict)
    setup_steps: int = 0
    # How the match ends after the live steps: "end" (operator END), "time" (the time limit),
    # "none" (only a frag cap reached during the steps ends it), or the name of a terminal action.
    finish: str = "end"
    # Extra config patch for `Session.set_config` (frag limit, teams, ...).
    config: dict = field(default_factory=dict)
    # Use USB serials for roster gun ids and BLE sticker names for phone hellos.
    real_armory: bool = False
    # KOTH uses connected utility station actions rather than the legacy proxy hill.
    real_stations: bool = False
    # brx-chaos-10p: draw each player's kit (weapons, perk, Easy Reload) from the real catalogue (`kit.py`).
    kits: bool = False
    # Team sizes in roster order, e.g. (10, 6): the first ten players on the first team. None = round robin.
    team_split: tuple[int, ...] | None = None
    # Player indices whose phone joins over the backhaul (the tunnel) instead of the field LAN (`field_actions.py`).
    backhaul_nodes: tuple[int, ...] = ()
    # The phones check MC's A60 identity proof (`field_actions.py`): an MC identity change makes them join again.
    trust: bool = False
    # A scripted late retired fact can roll past RECAP after the end checks ran there.
    roll_after_end: bool = False
    # Seeds that run in CI (`pnpm run test:all`). Keep them few: each is one full match.
    ci_seeds: tuple[int, ...] = ()
    # Why a scenario has no CI seeds: a 20-node field or a long real-time run is for `explore`, not the CI job.
    explore_only: str = ""
    # Invariants this scenario switches off, with the reason. Use it only for a documented design
    # limit, never to hide a bug (a bug gets an expected-failure test and a FOLLOWUPS row).
    skip_invariants: dict[str, str] = field(default_factory=dict)
    # Checks for THIS scenario only, run once at the end beside the "end" invariants: (world) -> None,
    # raising InvariantError. For what only one scenario sets up (a same-tick cap tie, a latency bound).
    checks: tuple[Callable[..., None], ...] = ()
    # A KNOWN, FILED bug this scenario pins: "F<id>: <reason>". CI expects the run to FAIL (an xfail), and a
    # pass fails CI, so the marker cannot outlive the fix. Remove it when the bug is fixed.
    xfail: str | None = None
    # ...and the invariant that bug breaks. Any OTHER failure of an xfail scenario is a real failure.
    xfail_invariant: str | None = None


SCENARIOS: dict[str, Scenario] = {}


def scenario(sc: Scenario) -> Scenario:
    if sc.name in SCENARIOS:
        raise ValueError(f"scenario {sc.name!r} is registered twice")
    SCENARIOS[sc.name] = sc
    return sc
