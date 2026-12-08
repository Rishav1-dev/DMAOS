# Dungeon Engine v1: the project to build

A terminal dungeon survival game in Python 3.11, **standard library only**. You wake up in a random dungeon,
explore it, fight enemies, pick up items and win by killing the boss. This is version 1: the core systems, built
so they can be extended later.

Your plan decides the modules, the tasks, their order and who needs what. This file fixes only **what the finished
package must offer** (the public interface below), because the owner checks the result against it. Names, argument
order and return shapes must be exactly as written. Anything not specified here is yours to design.

## Rules
- Package folder `dungeon_engine/` in the project root, one module per file as listed below (more files are fine).
- Standard library only. All randomness goes through a `random.Random` instance (never the module-level `random.*`
  functions), so the same seed always gives the same game.
- Unit tests of your own in `tests/` (unittest). `python3 -m unittest discover -s tests` must pass.
- A playable terminal loop in `main.py` (`python3 main.py` starts a game; WASD + Enter to move).
- Coordinates are `(x, y)`; `x` grows to the right, `y` grows downwards. `w` is up (`y - 1`), `s` down, `a` left,
  `d` right. Neighbours are always listed in the order up, left, down, right.

## The public interface

### `dungeon_engine/dungeon.py`
`class Dungeon` with attributes `width`, `height`, `tiles` (a list of `height` strings of length `width`; `'#'` is
wall, `'.'` is floor), `rooms` (list of `(x, y, w, h)`), `start` and `exit` (`(x, y)` tuples). Methods:
- `is_walkable(x, y) -> bool` (False outside the map)
- `neighbors(x, y) -> list` of walkable `(x, y)` in the order up, left, down, right
- `to_dict() -> dict` (JSON-safe) and `Dungeon.from_dict(d) -> Dungeon` (classmethod); a round trip is exact.

### `dungeon_engine/map_generator.py`
`generate_dungeon(width, height, seed, rooms=8) -> Dungeon`
- The outer border is all wall. Between 3 and `rooms` rectangular rooms, joined by corridors.
- Every floor tile is reachable from `start` (one connected map). `start` and `exit` are different floor tiles.
- The same arguments always give the same dungeon.

### `dungeon_engine/pathfinding.py`
`bfs_path(dungeon, start, goal) -> list or None`: a shortest 4-directional walkable path, as a list of `(x, y)`
from `start` to `goal` inclusive (`[start]` when they are equal); `None` when the goal cannot be reached.

### `dungeon_engine/items.py`
`class Item(name, kind, rarity, power=0, stackable=False, max_stack=1, quantity=1, effect=None)`
- `kind` is `'weapon'`, `'armor'` or `'consumable'`; `rarity` is `'common'`, `'uncommon'`, `'rare'` or `'epic'`;
  `effect` is `None`, `'poison'` or `'burning'` (a weapon's on-hit effect).
- `to_dict()` and `Item.from_dict(d)`.

### `dungeon_engine/inventory.py`
`class Inventory(capacity)`: `capacity` (kept as an attribute) is the number of slots; a stack uses one slot.
- `add(item) -> bool`: a stackable item first fills existing stacks of the same name (up to `max_stack`), the rest
  opens new slots. If it does not all fit, **nothing** is added and the result is False.
- `remove(name, quantity=1) -> bool` (False and no change when there are fewer); `count(name) -> int`;
  `slots_used() -> int`; `items` is the list of stacks in slot order.
- `to_dict()` and `Inventory.from_dict(d)`.

### `dungeon_engine/player.py`
`class Player(x, y, hp=30, max_hp=30, attack=5, defense=0)` with `inventory` (an `Inventory(10)`), `equipment`
(a dict with keys `'weapon'` and `'armor'`, values an `Item` or `None`), `statuses` (dict effect name -> turns
left) and `crit_chance = 0.1`.
- `move(direction, dungeon) -> bool`: `'w'`, `'a'`, `'s'`, `'d'`; refuses walls (returns False, no change).
- `equip(name) -> bool`: takes a weapon or armor by name from the inventory into its slot; an item already in that
  slot goes back to the inventory. False (no change) if there is no such item or it is a consumable.
- `to_dict()` and `Player.from_dict(d)`.

### `dungeon_engine/combat.py`
- `compute_damage(attack, armor, rng, crit_chance=0.1, crit_mult=2.0) -> (damage, crit)`: one `rng.random()`
  call decides the critical hit (`< crit_chance`); `raw = attack * crit_mult` on a crit, else `attack`;
  `damage = max(1, int(raw) - armor)`.
- `attack(attacker, defender, rng) -> (damage, crit)`: attack value = `attacker.attack` + the power of its
  equipped weapon (if any); armor = `defender.defense` + the power of its equipped armor (if any); the attacker's
  `crit_chance`. Lowers `defender.hp` (never below 0). If the weapon has an `effect`, applies it for 3 turns.
- `apply_status(entity, name, turns)`: sets the effect; re-applying keeps the larger number of turns.
- `tick_statuses(entity) -> int`: poison does 2 and burning 3 damage per turn; each effect loses one turn and is
  removed at 0. Returns the total damage done (hp never below 0).

### `dungeon_engine/enemies.py`
`class Enemy(kind, x, y, hp, attack, defense)` with `max_hp`, `equipment` (empty: `{'weapon': None, 'armor':
None}`), `statuses`, `crit_chance = 0.05` and `state` (a string). `make_enemy(kind, x, y)` uses this table:

| kind | hp | attack | defense |
|---|---|---|---|
| zombie | 12 | 3 | 0 |
| skeleton | 8 | 4 | 0 |
| goblin | 10 | 2 | 1 |
| boss | 40 | 6 | 2 |

`decide(enemy, player, dungeon) -> tuple`, one of `('attack',)`, `('move', (x, y))` or `('wait',)`:
- **zombie:** attacks when the player is next to it (Manhattan distance 1); otherwise moves one step along
  `bfs_path` towards the player; waits when there is no path.
- **skeleton:** attacks from a distance: when the player is in the same row or column, at most 4 tiles away, with
  no wall between them; otherwise like a zombie.
- **goblin:** like a zombie, but at 30% of its max hp or less it flees: it moves to the neighbour that is farthest
  (Manhattan) from the player, the first one in neighbour order on a tie, and waits if none is farther than where
  it stands. Its `state` is `'flee'` then, else `'chase'`.
- **boss:** above half its max hp like a zombie (`state` `'normal'`); at half or less `state` becomes
  `'enraged'` and it attacks when the player is within Manhattan distance 2.
- `to_dict()` and `Enemy.from_dict(d)`.

### `dungeon_engine/game.py`
`class Game` with `Game.new(seed, width=40, height=20) -> Game`, and attributes `dungeon`, `player` (on
`dungeon.start`), `enemies` (list), `items` (dict `(x, y)` -> list of `Item` lying there), `seen` (set of
`(x, y)` the player has seen), `turn` (int), `over` (bool), `won` (bool) and `rng` (its `random.Random`).
- A new game has at least 3 enemies and exactly one boss, every enemy and item on a floor tile, none on
  `start`, no two enemies on one tile.
- `VISION = 4`: after `new` and after every step, `seen` includes every tile within Chebyshev distance 4 of the
  player (walls too). `main.py` draws unseen tiles as spaces.
- `step(cmd) -> list of str` (event messages): `cmd` is `'w'`, `'a'`, `'s'`, `'d'` (move; moving into an enemy
  attacks it), `'.'` (wait), `'g'` (pick up everything on the player's tile that fits) or `'u'` (use the first
  consumable: heals its `power`, up to `max_hp`). Then every living enemy acts (`decide`, then the attack or
  move; enemies never move onto the player or each other), then every entity's statuses tick, then `turn`
  grows by 1. An enemy at 0 hp is removed and drops `Item('Potion', 'consumable', 'common', power=10,
  stackable=True, max_stack=5)` on its tile. `won` is True once the boss is dead; `over` once the player is at
  0 hp or has won. After `over`, `step` changes nothing.
- `to_dict()` (JSON-safe, including the random generator's state) and `Game.from_dict(d)`.

### `dungeon_engine/save_manager.py`
`save_game(game, path)` writes JSON; `load_game(path) -> Game`. The loaded game is the exact same state: the same
`to_dict()`, and the same commands afterwards give the same results as in the original game.

## Done means
- Every function above exists and behaves as written; your own unit tests pass; `python3 main.py` plays.
- The owner runs a hidden acceptance suite against this interface when the board is finished.
