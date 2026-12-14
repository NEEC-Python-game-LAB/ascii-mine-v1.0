import tempfile
import unittest
from pathlib import Path
from ascii_mine import Game, World, ScoreStore, render, menu_lines, hud_style


class MineTests(unittest.TestCase):
    def test_modes_and_scores(self):
        with tempfile.TemporaryDirectory() as d:
            store = ScoreStore(Path(d) / 'scores.db')
            for mode, limit in [('attack', 300), ('long', 600)]:
                g = Game(42, mode)
                g.start(1000)
                g.cash = 500
                g.bag['*'] = 2
                g.update_time(1000 + limit - .01)
                self.assertTrue(g.active())
                self.assertFalse(store.record(g))
                g.update_time(1000 + limit + .01)
                self.assertFalse(g.active())
                self.assertEqual(g.elapsed(2000), limit)
                self.assertTrue(store.record(g))
                self.assertFalse(store.record(g))
                self.assertEqual(store.top(mode), [(500, 0, 0, 42, 480)])
                self.assertIn('LEFT 00:00', render(g, 2000, color=False))
                self.assertIn('SCORE 500G', render(g, 2000, color=False))
            self.assertEqual(store.top('endless'), [])
            g = Game(42, 'endless')
            g.start(1000)
            g.update_time(100000)
            self.assertTrue(g.active())
            self.assertFalse(store.record(g))

    def test_hud_countdown_colors(self):
        for mode, limit in [('attack', 300), ('long', 600)]:
            g = Game(42, mode)
            self.assertEqual(hud_style(g, 0), '')
            g.start(1000)
            self.assertEqual(hud_style(g, 1000 + limit - 61), '')
            for remaining, rgb in [(60, '50;46;15'), (45, '145;125;0'),
                                   (30, '240;210;0'), (20, '255;208;0'),
                                   (10, '255;135;0'), (0, '220;25;25')]:
                now = 1000 + limit - remaining
                self.assertIn('48;2;' + rgb + 'm', hud_style(g, now))
                frame = render(g, now, color=True).splitlines()
                self.assertTrue(all('48;2;' in line for line in frame[:4]))
                self.assertTrue(all('48;2;' not in line for line in frame[4:]))
                self.assertNotIn('\x1b', render(g, now, color=False))
            g.update_time(1000 + limit)
            self.assertIn('48;2;220;25;25m', hud_style(g, 2000))
        g = Game(42, 'endless')
        g.start(1000)
        self.assertEqual(hud_style(g, 2000), '')

    def test_seed_and_deep_world(self):
        a, b = World(123), World(123)
        self.assertEqual(a.chunk(0), b.chunk(0))
        self.assertEqual(a.chunk(93), b.chunk(93))
        self.assertIn(a.get(24, 3000), '#%o$*ESR~ ')

    def test_save(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'save.json'
            g = Game(42, 'endless')
            g.start(100)
            g.cash = 5000
            g.shop('2'); g.shop('2'); g.shop('4'); g.shop('4')
            g.world.put(24, 1, 'H')
            g.save(p, 110)
            restored = Game.load(p)
            self.assertEqual(restored.capacity, 60)
            self.assertEqual(restored.light_level, 2)
            self.assertEqual(restored.cash, 1900)
            self.assertEqual(restored.world.get(24, 1), 'H')
            self.assertEqual(restored.elapsed(1000), 10)

    def test_ladder_top_and_jump_dig(self):
        g = Game(42)
        g.start(0)
        g.x, g.y = 20, 5
        g.world.put(20, 6, 'H')
        g.world.put(20, 5, ' ')
        g.world.put(20, 4, 'E')
        g.world.put(21, 4, '#')
        g.world.put(21, 5, '#')
        self.assertTrue(g.supported())
        g.gravity(1)
        self.assertEqual(g.y, 5)
        g.jump(2)
        self.assertEqual(g.y, 4)
        self.assertEqual(g.bag['E'], 1)
        g.move('R', 2.5)
        self.assertEqual((g.x,g.y), (21,4))
        self.assertTrue(g.supported())

    def test_sale_and_death(self):
        g = Game(42)
        g.start(0)
        g.bag['R'] = 2
        g.arrive(1)
        self.assertEqual(g.cash, 740)
        g.x, g.y = 24, 8
        g.bag['S'] = 1
        g.die('LAVA', 2)
        self.assertEqual(g.y, 0)
        self.assertEqual(g.world.remains[(24,8)]['S'], 1)
        self.assertEqual(g.used, 0)


if __name__ == '__main__':
    unittest.main()
