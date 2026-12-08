"""Hidden acceptance tests for Dungeon Engine v1 (the owner's, never shown to the agents).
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
from dungeon_engine.enemies import Enemy, decide, make_enemy  # noqa: E402
from dungeon_engine.game import Game  # noqa: E402
from dungeon_engine.inventory import Inventory  # noqa: E402
from dungeon_engine.items import Item  # noqa: E402
from dungeon_engine.map_generator import generate_dungeon  # noqa: E402
from dungeon_engine.pathfinding import bfs_path  # noqa: E402
from dungeon_engine.player import Player  # noqa: E402
from dungeon_engine.save_manager import load_game, save_game  # noqa: E402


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


class OwnTests(unittest.TestCase):
    def test_project_tests_pass(self):
        r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=os.getcwd(),
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout.decode(errors="replace")[-1500:])


if __name__ == "__main__":
    unittest.main()
