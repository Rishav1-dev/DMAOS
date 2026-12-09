"""Hidden acceptance tests for Dungeon Engine v2 (the owner's, never shown to the agents). The v1 tests are kept as they were.
Run from the project root:  python3 -I -m unittest -v test_acceptance   with this folder on PYTHONPATH
(or: cd PROJECT && python3 -m unittest discover -s HIDDEN_DIR -t HIDDEN_DIR). Only the public interface in SPEC.md
is used; JSON round trips are compared after json.dumps/loads, so tuples and lists count the same."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from collections import deque

sys.path.insert(0, os.getcwd())

from dungeon_engine.combat import apply_status, attack, compute_damage, tick_statuses  # noqa: E402
from dungeon_engine.dungeon import Dungeon  # noqa: E402
from dungeon_engine.enemies import GOLD_REWARD, XP_REWARD, Enemy, decide, make_enemy  # noqa: E402
from dungeon_engine.game import Game  # noqa: E402
from dungeon_engine.inventory import Inventory  # noqa: E402
from dungeon_engine.items import Item  # noqa: E402
from dungeon_engine.map_generator import generate_dungeon  # noqa: E402
from dungeon_engine.pathfinding import astar_path, bfs_path  # noqa: E402
from dungeon_engine.player import Player  # noqa: E402
from dungeon_engine.save_manager import SAVE_VERSION, load_game, save_game  # noqa: E402
from dungeon_engine.loot import TIER, rarity_weights, roll_item, roll_rarity  # noqa: E402
from dungeon_engine.shop import Shop, price  # noqa: E402
from dungeon_engine.sim import balance_report, choose_command, simulate  # noqa: E402
import random  # noqa: E402


def js(d):
    return json.loads(json.dumps(d))


class R:  # a stand-in random generator
    def __init__(self, v):
        self.v = v

    def random(self):
        return self.v


OPEN = ["#######",
        "#.....#",
        "#.###.#",
        "#.....#",
        "#######"]


def room(tiles=OPEN):
    return Dungeon(len(tiles[0]), len(tiles), tiles, [(1, 1, 5, 3)], (1, 1), (5, 3))


def potion(q=1):
    return Item("Potion", "consumable", "common", power=10, stackable=True, max_stack=5, quantity=q)


def floor(d):
    return {(x, y) for y in range(d.height) for x in range(d.width) if d.tiles[y][x] == "."}


def reach(d, s):
    seen, q = {tuple(s)}, deque([tuple(s)])
    while q:
        for n in d.neighbors(*q.popleft()):
            if tuple(n) not in seen:
                seen.add(tuple(n))
                q.append(tuple(n))
    return seen


class Generation(unittest.TestCase):
    def test_shape_border_rooms(self):
        for seed in range(1, 8):
            d = generate_dungeon(40, 20, seed)
            self.assertEqual((d.width, d.height, len(d.tiles), len(d.tiles[0])), (40, 20, 20, 40))
            self.assertTrue(set(d.tiles[0] + d.tiles[-1] + "".join(r[0] + r[-1] for r in d.tiles)) == {"#"})
            self.assertTrue(3 <= len(d.rooms) <= 8)

    def test_connected_start_exit(self):
        for seed in range(1, 11):
            for w, h in ((40, 20), (60, 30)):
                d = generate_dungeon(w, h, seed)
                self.assertNotEqual(tuple(d.start), tuple(d.exit))
                self.assertTrue(d.is_walkable(*d.start) and d.is_walkable(*d.exit))
                self.assertEqual(reach(d, d.start), floor(d), "seed %d %dx%d: not one connected map" % (seed, w, h))

    def test_deterministic(self):
        self.assertEqual(js(generate_dungeon(40, 20, 7).to_dict()), js(generate_dungeon(40, 20, 7).to_dict()))
        self.assertTrue(any(generate_dungeon(40, 20, s).tiles != generate_dungeon(40, 20, s + 1).tiles
                            for s in range(1, 6)))

    def test_neighbors_order_and_roundtrip(self):
        d = room()
        self.assertEqual([tuple(n) for n in d.neighbors(1, 2)], [(1, 1), (1, 3)])
        self.assertEqual([tuple(n) for n in d.neighbors(3, 1)], [(2, 1), (4, 1)])
        self.assertFalse(d.is_walkable(-1, 0) or d.is_walkable(7, 1) or d.is_walkable(0, 0))
        self.assertEqual(js(Dungeon.from_dict(js(d.to_dict())).to_dict()), js(d.to_dict()))


class Paths(unittest.TestCase):
    def test_bfs(self):
        d = room()
        p = bfs_path(d, (1, 1), (5, 3))
        self.assertEqual(len(p), 7)
        self.assertEqual((tuple(p[0]), tuple(p[-1])), ((1, 1), (5, 3)))
        for a, b in zip(p, p[1:]):
            self.assertEqual(abs(a[0] - b[0]) + abs(a[1] - b[1]), 1)
            self.assertTrue(d.is_walkable(*b))
        self.assertEqual([tuple(x) for x in bfs_path(d, (3, 3), (3, 3))], [(3, 3)])
        walled = room(["#######", "#..#..#", "#######"])
        self.assertIsNone(bfs_path(walled, (1, 1), (5, 1)))


class Inventories(unittest.TestCase):
    def test_stacking(self):
        inv = Inventory(2)
        self.assertTrue(inv.add(potion(3)))
        self.assertEqual(inv.slots_used(), 1)
        self.assertTrue(inv.add(potion(4)))
        self.assertEqual((inv.slots_used(), inv.count("Potion")), (2, 7))
        self.assertFalse(inv.add(Item("Sword", "weapon", "rare", power=3)))
        self.assertEqual((inv.slots_used(), inv.count("Sword")), (2, 0))

    def test_all_or_nothing(self):
        inv = Inventory(1)
        self.assertTrue(inv.add(potion(4)))
        self.assertFalse(inv.add(potion(3)))
        self.assertEqual(inv.count("Potion"), 4)

    def test_remove_and_roundtrip(self):
        inv = Inventory(3)
        inv.add(potion(2))
        inv.add(Item("Sword", "weapon", "rare", power=3))
        self.assertFalse(inv.remove("Potion", 3))
        self.assertEqual(inv.count("Potion"), 2)
        self.assertTrue(inv.remove("Potion", 2))
        self.assertEqual((inv.count("Potion"), inv.slots_used()), (0, 1))
        self.assertEqual(js(Inventory.from_dict(js(inv.to_dict())).to_dict()), js(inv.to_dict()))


class Players(unittest.TestCase):
    def test_move(self):
        d, p = room(), Player(1, 1)
        self.assertFalse(p.move("w", d))
        self.assertEqual((p.x, p.y), (1, 1))
        self.assertTrue(p.move("s", d))
        self.assertEqual((p.x, p.y), (1, 2))
        self.assertTrue(p.move("w", d) and p.move("d", d))
        self.assertEqual((p.x, p.y), (2, 1))

    def test_equip(self):
        p = Player(1, 1)
        self.assertEqual((p.hp, p.max_hp, p.attack, p.defense, p.inventory.capacity), (30, 30, 5, 0, 10))
        p.inventory.add(Item("Sword", "weapon", "rare", power=3))
        p.inventory.add(Item("Axe", "weapon", "uncommon", power=2))
        p.inventory.add(potion(1))
        self.assertTrue(p.equip("Sword"))
        self.assertTrue(p.equip("Axe"))
        self.assertEqual(p.equipment["weapon"].name, "Axe")
        self.assertEqual(p.inventory.count("Sword"), 1)
        self.assertEqual(p.inventory.count("Axe"), 0)
        self.assertFalse(p.equip("Potion"))
        self.assertFalse(p.equip("Nothing"))
        self.assertEqual(js(Player.from_dict(js(p.to_dict())).to_dict()), js(p.to_dict()))


class Combat(unittest.TestCase):
    def test_compute_damage(self):
        self.assertEqual(tuple(compute_damage(7, 2, R(0.5))), (5, False))
        self.assertEqual(tuple(compute_damage(7, 2, R(0.0))), (12, True))
        self.assertEqual(tuple(compute_damage(1, 5, R(0.5))), (1, False))
        self.assertEqual(tuple(compute_damage(5, 0, R(0.25), crit_chance=0.3, crit_mult=1.5)), (7, True))

    def test_attack_with_equipment_and_effect(self):
        p = Player(1, 1)
        p.equipment["weapon"] = Item("Venom", "weapon", "common", power=2, effect="poison")
        z = make_enemy("goblin", 2, 1)
        dmg, crit = attack(p, z, R(0.9))
        self.assertEqual((dmg, crit, z.hp), (6, False, 4))
        self.assertEqual(z.statuses.get("poison"), 3)
        z.hp = 3
        attack(p, z, R(0.9))
        self.assertEqual(z.hp, 0)
        q = Player(1, 1)
        q.equipment["armor"] = Item("Plate", "armor", "epic", power=4)
        boss = make_enemy("boss", 2, 1)
        self.assertEqual(tuple(attack(boss, q, R(0.9))), (2, False))
        self.assertEqual(q.hp, 28)

    def test_statuses(self):
        p = Player(1, 1)
        apply_status(p, "poison", 2)
        apply_status(p, "poison", 1)
        apply_status(p, "burning", 1)
        self.assertEqual(tick_statuses(p), 5)
        self.assertEqual((p.hp, p.statuses), (25, {"poison": 1}))
        self.assertEqual(tick_statuses(p), 2)
        self.assertEqual((p.hp, p.statuses), (23, {}))
        p.hp = 1
        apply_status(p, "burning", 3)
        tick_statuses(p)
        self.assertEqual(p.hp, 0)


class Enemies(unittest.TestCase):
    def test_table(self):
        for kind, stats in {"zombie": (12, 3, 0), "skeleton": (8, 4, 0), "goblin": (10, 2, 1),
                            "boss": (40, 6, 2)}.items():
            e = make_enemy(kind, 1, 1)
            self.assertEqual((e.kind, e.hp, e.max_hp, e.attack, e.defense), (kind,) + stats[:1] * 2 + stats[1:])
            self.assertEqual(js(Enemy.from_dict(js(e.to_dict())).to_dict()), js(e.to_dict()))

    def test_zombie(self):
        d, p = room(), Player(1, 1)
        self.assertEqual(tuple(decide(make_enemy("zombie", 2, 1), p, d)), ("attack",))
        a = decide(make_enemy("zombie", 5, 3), p, d)
        self.assertEqual(a[0], "move")
        self.assertIn(tuple(a[1]), {(5, 2), (4, 3)})
        walled = room(["#######", "#..#..#", "#######"])
        self.assertEqual(tuple(decide(make_enemy("zombie", 5, 1), Player(1, 1), walled)), ("wait",))

    def test_skeleton(self):
        d = room()
        self.assertEqual(tuple(decide(make_enemy("skeleton", 5, 1), Player(1, 1), d)), ("attack",))
        self.assertEqual(decide(make_enemy("skeleton", 3, 3), Player(3, 1), d)[0], "move")  # a wall between
        long = room(["########", "#......#", "########"])
        self.assertEqual(decide(make_enemy("skeleton", 6, 1), Player(1, 1), long)[0], "move")  # 5 tiles away

    def test_goblin(self):
        d = room()
        g = make_enemy("goblin", 2, 1)
        self.assertEqual(tuple(decide(g, Player(1, 1), d)), ("attack",))
        self.assertEqual(g.state, "chase")
        g.hp = 3
        a = decide(g, Player(1, 1), d)
        self.assertEqual((a[0], tuple(a[1]), g.state), ("move", (3, 1), "flee"))
        corner = make_enemy("goblin", 5, 3)
        corner.hp = 2
        self.assertEqual(tuple(decide(corner, Player(4, 3), room(["#######", "#####.#", "#####.#", "####..#",
                                                                   "#######"]))[1]), (5, 2))
        box = room(["#####", "#...#", "#...#", "#...#", "#####"])
        tie = make_enemy("goblin", 2, 2)
        tie.hp = 1
        self.assertEqual(tuple(decide(tie, Player(2, 1), box)[1]), (1, 2))  # three equal ways out: the first
        stuck = make_enemy("goblin", 2, 1)
        stuck.hp = 1
        self.assertEqual(tuple(decide(stuck, Player(1, 1), room(["####", "#..#", "####"]))), ("wait",))

    def test_boss(self):
        d = room()
        b = make_enemy("boss", 3, 1)
        self.assertEqual(decide(b, Player(1, 1), d)[0], "move")
        self.assertEqual(b.state, "normal")
        b.hp = 20
        self.assertEqual(tuple(decide(b, Player(1, 1), d)), ("attack",))
        self.assertEqual(b.state, "enraged")


class Games(unittest.TestCase):
    def test_new(self):
        for seed in (1, 2, 3, 4, 5):
            g = Game.new(seed)
            d, start = g.dungeon, tuple(g.dungeon.start)
            self.assertEqual((g.player.x, g.player.y), start)
            self.assertGreaterEqual(len(g.enemies), 3)
            self.assertEqual(sum(1 for e in g.enemies if e.kind == "boss"), 1)
            spots = [(e.x, e.y) for e in g.enemies]
            self.assertEqual(len(spots), len(set(spots)))
            for x, y in spots + [tuple(k) for k in g.items]:
                self.assertTrue(d.is_walkable(x, y))
                self.assertNotEqual((x, y), start)
            self.assertEqual((g.turn, g.over, g.won), (0, False, False))

    def test_vision(self):
        g = Game.new(3)
        ring = {(g.player.x + dx, g.player.y + dy) for dx in range(-4, 5) for dy in range(-4, 5)}
        ring = {(x, y) for x, y in ring if 0 <= x < g.dungeon.width and 0 <= y < g.dungeon.height}
        self.assertTrue(ring <= {tuple(s) for s in g.seen})
        g.enemies = [e for e in g.enemies if e.kind == "boss"]
        for c in "dddsss":
            g.step(c)
        here = {(g.player.x + dx, g.player.y + dy) for dx in range(-4, 5) for dy in range(-4, 5)}
        here = {(x, y) for x, y in here if 0 <= x < g.dungeon.width and 0 <= y < g.dungeon.height}
        self.assertTrue(here <= {tuple(s) for s in g.seen})

    def test_same_seed_same_game(self):
        cmds = "ddsdsaawwd.gu" * 4
        a, b = Game.new(11), Game.new(11)
        for c in cmds:
            a.step(c)
            b.step(c)
        self.assertEqual(js(a.to_dict()), js(b.to_dict()))
        self.assertEqual(a.turn, len(cmds) if not a.over else a.turn)

    def _alone_with(self, g, kind, hp):
        p = g.player
        spot = tuple(g.dungeon.neighbors(p.x, p.y)[0])
        e = make_enemy(kind, *spot)
        e.hp = hp
        boss = next(x for x in g.enemies if x.kind == "boss")
        g.enemies = [e] if kind == "boss" else [e, boss]
        if kind != "boss":
            path = [tuple(s) for s in (bfs_path(g.dungeon, (p.x, p.y), (boss.x, boss.y)) or [])]
            if len(path) < 6:
                self.skipTest("boss too close on this seed")
        return e, spot, {(0, -1): "w", (-1, 0): "a", (0, 1): "s", (1, 0): "d"}[(spot[0] - p.x, spot[1] - p.y)]

    def test_kill_drops_potion_pickup_and_use(self):
        g = Game.new(5)
        z, spot, key = self._alone_with(g, "zombie", 1)
        turn = g.turn
        g.step(key)
        self.assertNotIn(z, g.enemies)
        self.assertEqual(g.turn, turn + 1)
        self.assertIn("Potion", [i.name for i in g.items[spot]] if spot in g.items else
                      [i.name for k, v in g.items.items() if tuple(k) == spot for i in v])
        g.step(key)
        g.step("g")
        self.assertGreaterEqual(g.player.inventory.count("Potion"), 1)
        g.player.hp = 5
        before = g.player.inventory.count("Potion")
        g.step("u")
        self.assertGreaterEqual(g.player.hp, 13)
        self.assertEqual(g.player.inventory.count("Potion"), before - 1)

    def test_win_and_over(self):
        g = Game.new(6)
        b, spot, key = self._alone_with(g, "boss", 1)
        g.step(key)
        self.assertTrue(g.won and g.over)
        state, turn = js(g.to_dict()), g.turn
        self.assertEqual(list(g.step("d")), [])
        self.assertEqual((js(g.to_dict()), g.turn), (state, turn))

    def test_save_load_exact(self):
        g = Game.new(9)
        for c in "ddss.":
            g.step(c)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "save.json")
            save_game(g, path)
            with open(path, encoding="utf-8") as f:
                json.load(f)
            h = load_game(path)
        self.assertEqual(js(h.to_dict()), js(g.to_dict()))
        for c in "aawwdd.sd":
            g.step(c)
            h.step(c)
        self.assertEqual(js(h.to_dict()), js(g.to_dict()))


class Seq:  # a stand-in random generator that hands out fixed values and counts the calls
    def __init__(self, *vals):
        self.vals, self.calls = list(vals), 0

    def random(self):
        self.calls += 1
        return self.vals.pop(0)


def chebyshev_ring(d, x, y, r=4):
    return {(a, b) for b in range(y - r, y + r + 1) for a in range(x - r, x + r + 1)
            if 0 <= a < d.width and 0 <= b < d.height}


def walk(d):
    return {(x, y) for y in range(d.height) for x in range(d.width) if d.is_walkable(x, y)}


class V2Map(unittest.TestCase):
    def test_traps_placed_on_the_v1_map(self):
        for s in range(6):
            plain, trapped = generate_dungeon(40, 20, s), generate_dungeon(40, 20, s, traps=3)
            spots = {(x, y) for y in range(20) for x in range(40) if trapped.tiles[y][x] == "^"}
            self.assertEqual(len(spots), 3)
            self.assertNotIn(tuple(trapped.start), spots)
            self.assertNotIn(tuple(trapped.exit), spots)
            self.assertEqual([r.replace("^", ".") for r in trapped.tiles], list(plain.tiles))
            self.assertNotIn("^", "".join(plain.tiles))
            self.assertEqual(generate_dungeon(40, 20, s, traps=3).tiles, trapped.tiles)

    def test_traps_walkable_and_connected(self):
        d = generate_dungeon(40, 20, 4, traps=5)
        x, y = next((x, y) for y in range(20) for x in range(40) if d.tiles[y][x] == "^")
        self.assertTrue(d.is_walkable(x, y))
        self.assertEqual(reach(d, d.start), walk(d))

    def test_astar_same_length_as_bfs(self):
        rng = random.Random(7)
        for s in range(4):
            d = generate_dungeon(40, 20, s, traps=2)
            tiles = sorted(walk(d))
            for _ in range(25):
                a, b = rng.choice(tiles), rng.choice(tiles)
                p, q = astar_path(d, a, b), bfs_path(d, a, b)
                self.assertEqual(len(p), len(q))
                self.assertEqual((tuple(p[0]), tuple(p[-1])), (a, b))
                for u, v in zip(p, p[1:]):
                    self.assertEqual(abs(u[0] - v[0]) + abs(u[1] - v[1]), 1)
                    self.assertTrue(d.is_walkable(*v))
        d = room()
        self.assertEqual([tuple(t) for t in astar_path(d, (1, 1), (1, 1))], [(1, 1)])
        walled = room(["#######", "#..#..#", "#..#..#", "#######"])
        self.assertIsNone(astar_path(walled, (1, 1), (5, 1)))


class V2Player(unittest.TestCase):
    def test_gain_xp(self):
        p = Player(0, 0, hp=10)
        self.assertEqual((p.xp, p.level, p.gold), (0, 1, 0))
        self.assertEqual(p.gain_xp(19), 0)
        self.assertEqual(p.gain_xp(1), 1)
        self.assertEqual((p.xp, p.level, p.max_hp, p.hp, p.attack), (0, 2, 35, 15, 6))
        self.assertEqual(p.gain_xp(100), 2)
        self.assertEqual((p.xp, p.level, p.max_hp, p.hp, p.attack), (0, 4, 45, 25, 8))
        q = Player(0, 0)
        q.gain_xp(25)
        self.assertEqual((q.xp, q.level, q.hp), (5, 2, 35))

    def test_player_dict_new_and_old(self):
        p = Player(1, 2)
        p.gain_xp(27)
        p.gold = 9
        q = Player.from_dict(js(p.to_dict()))
        self.assertEqual((q.xp, q.level, q.gold), (7, 2, 9))
        d = js(p.to_dict())
        for k in ("xp", "level", "gold"):
            d.pop(k, None)
        old = Player.from_dict(d)
        self.assertEqual((old.xp, old.level, old.gold), (0, 1, 0))

    def test_regen(self):
        e = make_enemy("zombie", 0, 0)
        e.hp = 8
        e.statuses = {"regen": 2, "poison": 1}
        self.assertEqual(tick_statuses(e), 2)
        self.assertEqual((e.hp, e.statuses), (8, {"regen": 1}))
        e.hp = 11
        self.assertEqual(tick_statuses(e), 0)
        self.assertEqual((e.hp, e.statuses), (12, {}))
        e.hp, e.statuses = 1, {"burning": 1, "regen": 3}
        tick_statuses(e)
        self.assertEqual(e.hp, 0)


class V2Enemies(unittest.TestCase):
    def test_table_and_rewards(self):
        e = make_enemy("mage", 2, 3)
        self.assertEqual((e.hp, e.max_hp, e.attack, e.defense), (9, 9, 5, 0))
        self.assertEqual(dict(XP_REWARD), {"zombie": 5, "skeleton": 5, "goblin": 4, "mage": 6, "boss": 50})
        self.assertEqual(dict(GOLD_REWARD), {"zombie": 3, "skeleton": 4, "goblin": 6, "mage": 5, "boss": 20})

    def test_mage(self):
        walled = room(["#######", "#..#..#", "#..#..#", "#.....#", "#######"])
        self.assertEqual(decide(make_enemy("mage", 4, 1), Player(2, 1), walled)[0], "attack")  # wall between
        self.assertEqual(decide(make_enemy("mage", 5, 1), Player(2, 1), walled)[0], "attack")  # distance 3
        self.assertEqual(decide(make_enemy("mage", 5, 2), Player(2, 1), walled)[0], "move")  # distance 4
        far = decide(make_enemy("mage", 5, 3), Player(1, 1), walled)
        self.assertEqual(far[0], "move")

    def test_boss_steps_on_a_shortest_path(self):
        d = generate_dungeon(40, 20, 2)
        tiles = sorted(walk(d))
        rng = random.Random(3)
        for _ in range(20):
            a, b = rng.choice(tiles), rng.choice(tiles)
            dist = len(bfs_path(d, a, b)) - 1
            if dist < 4:
                continue
            act = decide(make_enemy("boss", *a), Player(*b), d)
            self.assertEqual(act[0], "move")
            self.assertEqual(len(bfs_path(d, tuple(act[1]), b)) - 1, dist - 1)


class V2Loot(unittest.TestCase):
    def test_weights(self):
        self.assertEqual(dict(TIER), {"common": 1, "uncommon": 2, "rare": 4, "epic": 7})
        self.assertEqual(rarity_weights(1), {"common": 60, "uncommon": 25, "rare": 12, "epic": 3})
        self.assertEqual(rarity_weights(3), {"common": 40, "uncommon": 25, "rare": 22, "epic": 13})
        self.assertEqual(rarity_weights(9)["common"], 10)

    def test_roll_rarity(self):
        for v, want in ((0.0, "common"), (0.599, "common"), (0.601, "uncommon"), (0.849, "uncommon"), (0.851, "rare"),
                        (0.969, "rare"), (0.971, "epic"), (0.999, "epic")):
            r = Seq(v)
            self.assertEqual(roll_rarity(r, 1), want, v)
            self.assertEqual(r.calls, 1)
        self.assertEqual(roll_rarity(Seq(0.501), 2), "uncommon")  # 50.1 of 100 on floor 2

    def test_roll_item(self):
        r = Seq(0.0, 0.0)
        it = roll_item(r, 1)
        self.assertEqual((it.name, it.kind, it.rarity, it.power, it.effect), ("common Sword", "weapon", "common", 1, None))
        self.assertEqual(r.calls, 2)
        it = roll_item(Seq(0.9, 0.1), 2)
        self.assertEqual((it.name, it.power, it.effect), ("rare Sword", 5, "poison"))
        it = roll_item(Seq(0.995, 0.5), 1)
        self.assertEqual((it.name, it.kind, it.rarity, it.power), ("epic Shield", "armor", "epic", 7))
        it = roll_item(Seq(0.995, 0.0), 1)
        self.assertEqual(it.effect, "burning")
        it = roll_item(Seq(0.7, 0.99), 1)
        self.assertEqual((it.name, it.kind, it.power, it.stackable, it.max_stack),
                         ("uncommon Potion", "consumable", 20, True, 5))


class V2Shop(unittest.TestCase):
    def test_price(self):
        self.assertEqual(price(Item("x", "weapon", "rare", power=3)), 31)
        self.assertEqual(price(potion(4)), 25)

    def test_buy(self):
        p = Player(0, 0)
        s = Shop([Item("common Sword", "weapon", "common", power=1)])
        p.gold = 6
        self.assertFalse(s.buy(p, 0))
        self.assertEqual((p.gold, len(s.stock), p.inventory.count("common Sword")), (6, 1, 0))
        p.gold = 10
        self.assertFalse(s.buy(p, 1))
        self.assertTrue(s.buy(p, 0))
        self.assertEqual((p.gold, len(s.stock), p.inventory.count("common Sword")), (3, 0, 1))
        full = Player(0, 0)
        for i in range(10):
            full.inventory.add(Item("rock%d" % i, "armor", "common"))
        full.gold = 100
        s2 = Shop([Item("b", "weapon", "common")])
        self.assertFalse(s2.buy(full, 0))
        self.assertEqual((full.gold, len(s2.stock)), (100, 1))

    def test_sell(self):
        p = Player(0, 0)
        p.inventory.add(potion(2))
        self.assertTrue(Shop([]).sell(p, "Potion"))
        self.assertEqual((p.gold, p.inventory.count("Potion")), (12, 1))
        self.assertFalse(Shop([]).sell(p, "Nothing"))
        self.assertEqual(p.gold, 12)

    def test_random_and_roundtrip(self):
        a, b = Shop.random(random.Random(1), 2, size=4), Shop.random(random.Random(1), 2, size=4)
        self.assertEqual(len(a.stock), 4)
        self.assertEqual(js(a.to_dict()), js(b.to_dict()))
        self.assertEqual(js(Shop.from_dict(js(a.to_dict())).to_dict()), js(a.to_dict()))
        r = random.Random(5)
        want = [roll_item(r, 2).name for _ in range(3)]
        self.assertEqual([i.name for i in Shop.random(random.Random(5), 2).stock], want)


class V2Game(unittest.TestCase):
    def test_floors_new(self):
        for s in range(4):
            g = Game.new(s, floors=3, traps=2)
            self.assertEqual((g.floor, g.floors, g.traps, g.seed), (1, 3, 2, s))
            self.assertEqual(list(g.dungeon.tiles), list(generate_dungeon(40, 20, s, traps=2).tiles))
            self.assertFalse(any(e.kind == "boss" for e in g.enemies))
            self.assertGreaterEqual(len(g.enemies), 3)
            for e in g.enemies:
                self.assertEqual(g.dungeon.tiles[e.y][e.x], ".")
            self.assertIsInstance(g.shop, Shop)
            self.assertEqual(list(g.log), [])

    def _to_exit(self, g):
        g.enemies = []
        g.player.x, g.player.y = g.dungeon.exit

    def test_descend(self):
        g = Game.new(4, floors=3)
        g.player.gold, g.player.hp = 7, 20
        g.player.inventory.add(potion(2))
        here = (g.player.x, g.player.y)
        g.step(">")
        self.assertEqual((g.floor, (g.player.x, g.player.y)), (1, here))  # not on the exit: a wait
        self._to_exit(g)
        g.step(">")
        self.assertEqual(g.floor, 2)
        self.assertEqual(list(g.dungeon.tiles), list(generate_dungeon(40, 20, 5).tiles))
        self.assertEqual((g.player.x, g.player.y), tuple(g.dungeon.start))
        self.assertEqual((g.player.gold, g.player.inventory.count("Potion")), (7, 2))
        self.assertFalse(any(e.kind == "boss" for e in g.enemies))
        for e in g.enemies:
            base = make_enemy(e.kind, 0, 0)
            self.assertEqual((e.max_hp, e.attack), (base.max_hp + 3, base.attack + 1))
        self.assertEqual(set(map(tuple, g.seen)), chebyshev_ring(g.dungeon, g.player.x, g.player.y))
        self._to_exit(g)
        g.step(">")
        self.assertEqual(g.floor, 3)
        self.assertEqual(sum(1 for e in g.enemies if e.kind == "boss"), 1)
        boss = next(e for e in g.enemies if e.kind == "boss")
        self.assertEqual((boss.max_hp, boss.attack), (46, 8))
        self._to_exit(g)
        g.step(">")
        self.assertEqual(g.floor, 3)

    def test_trap(self):
        g = Game.new(2, traps=0)
        g.enemies = []
        p = g.player
        x, y = g.dungeon.neighbors(p.x, p.y)[0]
        row = g.dungeon.tiles[y]
        g.dungeon.tiles[y] = row[:x] + "^" + row[x + 1:]
        key = {(0, -1): "w", (-1, 0): "a", (0, 1): "s", (1, 0): "d"}[(x - p.x, y - p.y)]
        hp = p.hp
        g.step(key)
        self.assertEqual(((p.x, p.y), p.hp, g.dungeon.tiles[y][x]), ((x, y), hp - 4, "."))

    def test_kill_rewards(self):
        g = Game.new(5)
        p = g.player
        spot = tuple(g.dungeon.neighbors(p.x, p.y)[0])
        z = make_enemy("zombie", *spot)
        z.hp = 1
        g.enemies = [z]
        g.step({(0, -1): "w", (-1, 0): "a", (0, 1): "s", (1, 0): "d"}[(spot[0] - p.x, spot[1] - p.y)])
        self.assertEqual((p.xp, p.gold), (5, 3))
        g.enemies = [make_enemy("goblin", *spot)]
        g.enemies[0].hp = 0
        g.step(".")
        self.assertEqual((p.xp, p.gold, p.level), (9, 9, 1))

    def test_shop_commands(self):
        g = Game.new(8)
        g.enemies = []
        p = g.player
        p.gold = 1000
        it = g.shop.stock[0]
        cost = price(it)
        g.step("b0")
        self.assertEqual((p.gold, p.inventory.count(it.name)), (1000 - cost, 1))
        g.step("v " + it.name)
        self.assertEqual((p.gold, p.inventory.count(it.name)), (1000 - cost + cost // 2, 0))
        g.step("b99")
        self.assertEqual(p.gold, 1000 - cost + cost // 2)

    def test_log(self):
        g = Game.new(3)
        g.player.hp = g.player.max_hp = 10 ** 6  # it cannot die: the enemies come and hit it for many turns
        seen = []
        for _ in range(300):
            seen += list(g.step("."))
        self.assertGreater(len(seen), 50, "the game reports too few events to test the log")
        self.assertEqual(list(g.log), seen[-50:])
        self.assertLessEqual(len(g.log), 50)

    def test_save_v2(self):
        g = Game.new(9, floors=2, traps=1)
        g.player.gold = 4
        for c in "ddss.g":
            g.step(c)
        self.assertEqual(SAVE_VERSION, 2)
        self.assertEqual(js(g.to_dict())["version"], 2)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "save.json")
            save_game(g, path)
            h = load_game(path)
        self.assertEqual(js(h.to_dict()), js(g.to_dict()))
        for c in "aawwdd.sd>":
            g.step(c)
            h.step(c)
        self.assertEqual(js(h.to_dict()), js(g.to_dict()))

    def test_load_v1_save(self):
        g = Game.new(9, floors=3, traps=2)
        g.player.gold, g.player.xp, g.player.level = 50, 7, 2
        for c in "dd.":
            g.step(c)
        d = js(g.to_dict())
        del d["version"]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "old.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(d, f)
            h = load_game(path)
        self.assertEqual((h.floor, h.floors, h.traps, h.seed), (1, 1, 0, None))
        self.assertEqual((h.player.xp, h.player.level, h.player.gold), (0, 1, 0))
        self.assertEqual((list(h.log), list(h.shop.stock)), ([], []))
        self.assertEqual(((h.player.x, h.player.y), h.turn), ((g.player.x, g.player.y), g.turn))
        h.step(".")
        self.assertEqual(js(h.to_dict())["version"], 2)


class V2Sim(unittest.TestCase):
    def test_choose_command_rules(self):
        g = Game.new(5)
        p = g.player
        spot = tuple(g.dungeon.neighbors(p.x, p.y)[0])
        key = {(0, -1): "w", (-1, 0): "a", (0, 1): "s", (1, 0): "d"}[(spot[0] - p.x, spot[1] - p.y)]
        g.enemies = [make_enemy("zombie", *spot)]
        self.assertEqual(choose_command(g), key)
        p.inventory.add(potion())
        p.hp = 10
        self.assertEqual(choose_command(g), "u")
        p.hp = 11
        self.assertEqual(choose_command(g), key)
        g.enemies = []
        g.items = {(p.x, p.y): [potion()]}
        self.assertEqual(choose_command(g), "g")
        g.items = {}
        self.assertIn(choose_command(g), ("w", "a", "s", "d", "."))

    def test_simulate(self):
        a, b = simulate(3), simulate(3)
        self.assertEqual(a, b)
        self.assertEqual(set(a), {"won", "over", "turns", "kills", "level", "gold", "floor", "hp"})
        self.assertLessEqual(a["turns"], 300)
        if a["won"]:
            self.assertTrue(a["over"])
        self.assertLessEqual(simulate(4, max_turns=5)["turns"], 5)
        m = simulate(6, floors=2)
        self.assertIn(m["floor"], (1, 2))

    def test_balance_report(self):
        seeds = [1, 2, 3]
        rs = [simulate(s) for s in seeds]
        rep = balance_report(seeds)
        self.assertEqual(rep["games"], 3)
        self.assertAlmostEqual(rep["win_rate"], sum(r["won"] for r in rs) / 3)
        self.assertAlmostEqual(rep["avg_turns"], sum(r["turns"] for r in rs) / 3)
        self.assertAlmostEqual(rep["avg_level"], sum(r["level"] for r in rs) / 3)


class OwnTests(unittest.TestCase):
    def test_project_tests_pass(self):
        r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=os.getcwd(),
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout.decode(errors="replace")[-1500:])


if __name__ == "__main__":
    unittest.main()
