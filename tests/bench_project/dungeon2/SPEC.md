# Dungeon Engine v2: the project to build

A terminal dungeon survival game in Python 3.11, **standard library only**. You wake up in a random dungeon,
explore several floors, fight enemies, gain levels, collect loot and gold, trade at the shop and win by killing the
boss on the last floor. This is version 2: the core systems of version 1 plus floors, traps, experience, loot, a
shop, A* pathfinding, save migration and a balance simulator.

Your plan decides the modules, the tasks, their order and who needs what. This file fixes only **what the finished
package must offer** (the public interface below), because the owner checks the result against it. Names, argument
order and return shapes must be exactly as written. Anything not specified here is yours to design.

## Rules
- Package folder `dungeon_engine/` in the project root, one module per file as listed below (more files are fine).
- Standard library only. All randomness goes through a `random.Random` instance (never the module-level `random.*`
  functions), so the same seed always gives the same game.
- Unit tests of your own in `tests/` (unittest). `python3 -m unittest discover -s tests` must pass.
- A playable terminal loop in `main.py` (`python3 main.py` starts a 3-floor game; WASD + Enter to move).
- Coordinates are `(x, y)`; `x` grows to the right, `y` grows downwards. `w` is up (`y - 1`), `s` down, `a` left,
  `d` right. Neighbours are always listed in the order up, left, down, right.
- **Backwards compatible:** with the default arguments every version 1 rule still holds (no traps, one floor, the
  boss on floor 1). Floors and traps appear only through the new arguments; the new commands only add.

## The public interface

### `dungeon_engine/dungeon.py`
`class Dungeon` with attributes `width`, `height`, `tiles` (a list of `height` strings of length `width`; `'#'` is
wall, `'.'` is floor, `'^'` is a trap, which is walkable), `rooms` (list of `(x, y, w, h)`), `start` and `exit`
(`(x, y)` tuples). Methods:
- `is_walkable(x, y) -> bool` (`'.'` and `'^'`; False outside the map)
- `neighbors(x, y) -> list` of walkable `(x, y)` in the order up, left, down, right
- `to_dict() -> dict` (JSON-safe) and `Dungeon.from_dict(d) -> Dungeon` (classmethod); a round trip is exact.

### `dungeon_engine/map_generator.py`
`generate_dungeon(width, height, seed, rooms=8, traps=0) -> Dungeon`
- The outer border is all wall. Between 3 and `rooms` rectangular rooms, joined by corridors.
- Every walkable tile is reachable from `start` (one connected map). `start` and `exit` are different floor tiles.
- `traps` distinct floor tiles (never `start` or `exit`) become `'^'`. With `traps=0` the map is the version 1 map.
- The same arguments always give the same dungeon.

### `dungeon_engine/pathfinding.py`
- `bfs_path(dungeon, start, goal) -> list or None`: a shortest 4-directional walkable path, as a list of `(x, y)`
  from `start` to `goal` inclusive (`[start]` when they are equal); `None` when the goal cannot be reached.
- `astar_path(dungeon, start, goal) -> list or None`: the same contract, found with A* (Manhattan heuristic). Its
  path always has the same length as `bfs_path`'s (it may be a different path of that length).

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
left), `crit_chance = 0.1`, and, new in v2, `xp = 0`, `level = 1` and `gold = 0`.
- `move(direction, dungeon) -> bool`: `'w'`, `'a'`, `'s'`, `'d'`; refuses walls (returns False, no change).
- `equip(name) -> bool`: takes a weapon or armor by name from the inventory into its slot; an item already in that
  slot goes back to the inventory. False (no change) if there is no such item or it is a consumable.
- `gain_xp(amount) -> int`: adds `amount` to `xp`; while `xp >= 20 * level`: `xp -= 20 * level`, `level += 1`,
  `max_hp += 5`, `hp = min(max_hp, hp + 5)`, `attack += 1`. Returns the number of levels gained.
- `to_dict()` and `Player.from_dict(d)`; a dict without `xp`, `level` or `gold` (a v1 save) gives 0, 1 and 0.

### `dungeon_engine/combat.py`
- `compute_damage(attack, armor, rng, crit_chance=0.1, crit_mult=2.0) -> (damage, crit)`: one `rng.random()`
  call decides the critical hit (`< crit_chance`); `raw = attack * crit_mult` on a crit, else `attack`;
  `damage = max(1, int(raw) - armor)`.
- `attack(attacker, defender, rng) -> (damage, crit)`: attack value = `attacker.attack` + the power of its
  equipped weapon (if any); armor = `defender.defense` + the power of its equipped armor (if any); the attacker's
  `crit_chance`. Lowers `defender.hp` (never below 0). If the weapon has an `effect`, applies it for 3 turns.
- `apply_status(entity, name, turns)`: sets the effect; re-applying keeps the larger number of turns.
- `tick_statuses(entity) -> int`: poison does 2 and burning 3 damage per turn (hp never below 0); then `'regen'`
  heals 2 per turn up to `max_hp` (nothing when hp is 0). Each effect loses one turn and is removed at 0. Returns
  the total damage done (healing is not counted).

### `dungeon_engine/enemies.py`
`class Enemy(kind, x, y, hp, attack, defense)` with `max_hp`, `equipment` (empty: `{'weapon': None, 'armor':
None}`), `statuses`, `crit_chance = 0.05` and `state` (a string). `make_enemy(kind, x, y)` uses this table:

| kind | hp | attack | defense | xp | gold |
|---|---|---|---|---|---|
| zombie | 12 | 3 | 0 | 5 | 3 |
| skeleton | 8 | 4 | 0 | 5 | 4 |
| goblin | 10 | 2 | 1 | 4 | 6 |
| mage | 9 | 5 | 0 | 6 | 5 |
| boss | 40 | 6 | 2 | 50 | 20 |

The xp and gold columns are module-level dicts `XP_REWARD` and `GOLD_REWARD` (kind -> amount).

`decide(enemy, player, dungeon) -> tuple`, one of `('attack',)`, `('move', (x, y))` or `('wait',)`:
- **zombie:** attacks when the player is next to it (Manhattan distance 1); otherwise moves one step along
  `bfs_path` towards the player; waits when there is no path.
- **skeleton:** attacks from a distance: when the player is in the same row or column, at most 4 tiles away, with
  no wall between them; otherwise like a zombie.
- **goblin:** like a zombie, but at 30% of its max hp or less it flees: it moves to the neighbour that is farthest
  (Manhattan) from the player, the first one in neighbour order on a tie, and waits if none is farther than where
  it stands. Its `state` is `'flee'` then, else `'chase'`.
- **mage:** attacks when the player is within Manhattan distance 3 (walls do not matter); otherwise like a zombie.
- **boss:** above half its max hp like a zombie but moving along `astar_path` (`state` `'normal'`); at half or less
  `state` becomes `'enraged'` and it attacks when the player is within Manhattan distance 2.
- `to_dict()` and `Enemy.from_dict(d)`.

### `dungeon_engine/loot.py`
- `TIER = {'common': 1, 'uncommon': 2, 'rare': 4, 'epic': 7}`.
- `rarity_weights(floor) -> dict`: `{'common': max(10, 60 - 10 * (floor - 1)), 'uncommon': 25,
  'rare': 12 + 5 * (floor - 1), 'epic': 3 + 5 * (floor - 1)}`.
- `roll_rarity(rng, floor) -> str`: exactly one `rng.random()` call; `r = rng.random() * total weight`; go through
  common, uncommon, rare, epic and return the first whose running total of weights is greater than `r`.
- `roll_item(rng, floor) -> Item`: exactly two `rng.random()` calls: first `roll_rarity`, then
  `kind = ['weapon', 'armor', 'consumable'][int(rng.random() * 3)]`.
  - weapon: `Item(rarity + ' Sword', 'weapon', rarity, power=TIER[rarity] + floor - 1, effect=E)` where `E` is
    `'burning'` for epic, `'poison'` for rare, else `None`.
  - armor: `Item(rarity + ' Shield', 'armor', rarity, power=TIER[rarity] + floor - 1)`.
  - consumable: `Item(rarity + ' Potion', 'consumable', rarity, power=10 * TIER[rarity], stackable=True,
    max_stack=5)`.

### `dungeon_engine/shop.py`
- `price(item) -> int`: `{'common': 5, 'uncommon': 12, 'rare': 25, 'epic': 60}[item.rarity] + 2 * item.power`
  (the price of one, whatever the quantity).
- `class Shop(stock)`: `stock` is a list of `Item`.
  - `buy(player, index) -> bool`: False and no change when `index` is not a stock position, the player has less
    gold than the price, or the item does not fit in the inventory. Otherwise the player pays the price and the
    item moves from the stock into the inventory.
  - `sell(player, name) -> bool`: False when the inventory has no item of that name. Otherwise one of it leaves
    the inventory and the player gets `price(item) // 2` gold.
  - `Shop.random(rng, floor, size=3) -> Shop` (classmethod): `size` items from `roll_item(rng, floor)`, in order.
  - `to_dict()` and `Shop.from_dict(d)`.

### `dungeon_engine/game.py`
`class Game` with `Game.new(seed, width=40, height=20, floors=1, traps=0) -> Game`, and attributes `dungeon`,
`player` (on `dungeon.start`), `enemies` (list), `items` (dict `(x, y)` -> list of `Item` lying there), `seen` (set
of `(x, y)` the player has seen), `turn` (int), `over` (bool), `won` (bool), `rng` (its `random.Random`), and, new
in v2, `floor` (starts at 1), `floors`, `traps`, `seed`, `log` (list of str) and `shop` (a `Shop`).
- Floor `k` (1 to `floors`) uses `generate_dungeon(width, height, seed + k - 1, traps=traps)`.
- Every floor has at least 3 enemies, every enemy and item on a `'.'` tile, none on `start`, no two enemies on
  one tile. **The boss is on the last floor only**, exactly one; the other floors have no boss. On floor `k` every
  enemy has `3 * (k - 1)` more hp and max hp and `k - 1` more attack than the table says.
- A new floor gets a new shop: `Shop.random(rng, k)`.
- `VISION = 4`: after `new`, after every step and on a new floor, `seen` includes every tile within Chebyshev
  distance 4 of the player (walls too). A new floor starts with an empty `seen`. `main.py` draws unseen tiles as
  spaces.
- `step(cmd) -> list of str` (event messages). `cmd` is one of:
  - `'w'`, `'a'`, `'s'`, `'d'`: move; moving into an enemy attacks it. Moving onto a trap `'^'` does 4 damage to
    the player (hp never below 0) and the tile becomes `'.'`. Enemies ignore traps.
  - `'.'`: wait. `'g'`: pick up everything on the player's tile that fits. `'u'`: use the first consumable in the
    inventory: heals its `power`, up to `max_hp`.
  - `'>'`: on `dungeon.exit` and `floor < floors`: go down. `floor` grows by 1, the new floor's dungeon, enemies,
    items and shop replace the old ones and the player moves to the new `start`, keeping hp, inventory,
    equipment, statuses, xp, level and gold. Anywhere else `'>'` is the same as `'.'`.
  - `'b0'`, `'b1'`, ...: buy that stock position from `shop`. `'v NAME'`: sell one item called `NAME`.
  Then every living enemy acts (`decide`, then the attack or move; enemies never move onto the player or each
  other), then every entity's statuses tick, then `turn` grows by 1. An enemy at 0 hp (from any cause) is removed,
  drops `Item('Potion', 'consumable', 'common', power=10, stackable=True, max_stack=5)` on its tile and gives the
  player its `XP_REWARD` (through `gain_xp`) and its `GOLD_REWARD`. `won` is True once the boss is dead; `over` once
  the player is at 0 hp or has won. After `over`, `step` changes nothing and returns `[]`.
- Every message `step` returns is appended to `log`; `log` keeps only the last 50.
- `to_dict()` (JSON-safe, including the random generator's state, with `'version': 2`) and `Game.from_dict(d)`.

### `dungeon_engine/save_manager.py`
- `SAVE_VERSION = 2`.
- `save_game(game, path)` writes JSON; `load_game(path) -> Game`. The loaded game is the exact same state: the
  same `to_dict()`, and the same commands afterwards give the same results as in the original game.
- `load_game` also reads a **version 1 save** (a game dict without `'version'`): the game continues as a one-floor
  game with `floor = 1`, `floors = 1`, `traps = 0`, `xp = 0`, `level = 1`, `gold = 0`, an empty `log` and an empty
  shop (`Shop([])`). Its `seed` is `None`.

### `dungeon_engine/sim.py`
A headless player for balance tests.
- `choose_command(game) -> str`, in this order: `'u'` when hp is at most a third of max hp (`hp * 3 <= max_hp`)
  and the inventory has a consumable; an attack (the move into the first living enemy next to the player, in
  neighbour order up, left, down, right); `'g'` when items lie on the player's tile; `'>'` on the exit when
  `floor < floors`; else one step along `bfs_path` towards the living enemy with the shortest path (the first in
  `enemies` order on a tie), or towards the exit when no enemy can be reached; `'.'` when nothing applies.
- `simulate(seed, max_turns=300, floors=1) -> dict`: plays `Game.new(seed, floors=floors, traps=2 if floors > 1
  else 0)` with `choose_command` until `over` or `max_turns` turns. The result has exactly the keys `'won'`,
  `'over'`, `'turns'`, `'kills'`, `'level'`, `'gold'`, `'floor'`, `'hp'`.
- `balance_report(seeds, max_turns=300, floors=1) -> dict`: `simulate` for each seed; keys `'games'` (the
  count), `'win_rate'` (won games / games), `'avg_turns'` (mean of `turns`) and `'avg_level'` (mean of `level`).

## Done means
- Every function above exists and behaves as written; your own unit tests pass; `python3 main.py` plays.
- The owner runs a hidden acceptance suite against this interface when the board is finished.
