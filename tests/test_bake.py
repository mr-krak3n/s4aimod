import random
import unittest

from s4aimod.sims import bake, paint


class Image:
    """Image of flat blocks: `colors` gives the (r, g, b, a) of each one or its 16 pixels."""

    def __init__(self, width, height, colors=lambda x, y: (x, y, 7, 255)):
        self.width, self.height, self._colors = width, height, colors

    def block(self, x, y):
        color = self._colors(x, y)
        return color if color is None or isinstance(color, list) else [color] * 16


def used(image, *triangles):
    uv = [p for t in triangles for p in t]
    return bake.used(image, [(uv, [(i, i + 1, i + 2) for i in range(0, len(uv), 3)])])


def around(image, blocks, margin=2):
    columns, lines, d = (image.width + 3) // 4, (image.height + 3) // 4, range(-margin, margin + 1)
    return {((x + i) % columns, (y + j) % lines) for x, y in blocks for i in d for j in d}


class UsedTest(unittest.TestCase):
    image = Image(64, 128)

    def at(self, x, y):
        return x / self.image.width, y / self.image.height

    def test_small_triangle_between_block_centers(self):
        got = used(self.image, [self.at(20.1, 40.1), self.at(20.3, 40.1), self.at(20.1, 40.3)])
        self.assertEqual(got, around(self.image, {(5, 10)}))

    def test_marks_what_it_touches_not_the_box(self):
        got = used(self.image, [self.at(1, 1), self.at(62, 126), self.at(1, 2)])
        self.assertIn((8, 16), got)
        self.assertNotIn((13, 4), got)
        self.assertNotIn((2, 27), got)

    def test_wraps(self):
        small = lambda u, v: [(u, v), (u + 0.001, v), (u, v + 0.001)]
        expected = used(self.image, small(0.5, 0.25))
        self.assertEqual(used(self.image, small(-0.5, 1.25)), expected)
        self.assertEqual(used(self.image, small(3.5, -1.75)), expected)
        self.assertEqual(used(self.image, [(1.0, 1.0)] * 3), around(self.image, {(0, 0)}))
        across = used(self.image, [self.at(62, 126), self.at(66, 126), self.at(62, 129)])
        self.assertEqual(across, around(self.image, {(15, 31), (0, 31), (15, 0)}))

    def test_covers_every_sampled_pixel(self):
        random.seed(1)
        for width, height in ((64, 128), (30, 18), (5, 3), (1, 1)):
            image = Image(width, height)
            for _ in range(100):
                t = [(random.uniform(-1.5, 2.5), random.uniform(-1.5, 2.5)) for _ in range(3)]
                got = used(image, t)
                for _ in range(100):
                    a, b = sorted((random.random(), random.random()))
                    u, v = (a * p + (b - a) * q + (1 - b) * r for p, q, r in zip(*t))
                    self.assertIn((int(u % 1.0 * width) >> 2, int(v % 1.0 * height) >> 2), got, (width, height, t))


class BakeTest(unittest.TestCase):
    def test_opaque_rgb_cropped(self):
        image = Image(10, 6)
        rows, alpha = bake.bake(image, {(x, y) for x in range(3) for y in range(2)})
        self.assertFalse(alpha)
        self.assertEqual([len(r) for r in rows], [30] * 6)
        self.assertEqual(rows[5][27:], bytes((2, 1, 7)))
        self.assertEqual(rows[0][12:15], bytes((1, 0, 7)))

    def test_unused_gets_the_mean(self):
        rows, alpha = bake.bake(Image(16, 4, lambda x, y: (100 * x, 50, 0, 255)), {(0, 0), (1, 0)})
        self.assertFalse(alpha)
        self.assertEqual(rows[0][-3:], bytes((50, 50, 0)))

    def test_alpha_keeps_neighbour_color(self):
        half = [(200, 10, 20, 255)] * 8 + [(0, 0, 0, 0)] * 8
        colors = {(0, 0): half, (1, 0): None}
        rows, alpha = bake.bake(Image(16, 4, lambda x, y: colors[x, y]), set(colors))
        self.assertTrue(alpha)
        self.assertEqual(rows[0][:4], bytes((200, 10, 20, 255)))
        self.assertEqual(rows[3], bytes((200, 10, 20, 0)) * 16)

    def test_nothing_visible(self):
        rows, alpha = bake.bake(Image(4, 4, lambda x, y: None), {(0, 0)})
        self.assertTrue(alpha)
        self.assertEqual(rows[0], bytes(paint.NEUTRAL + (0,)) * 4)

    def test_skin_blocks_are_the_ones_at_sees(self):
        skin = paint.Skin((10, 20, 30), [], [], [], 8, 8)
        rows, alpha = bake.bake(skin, bake.used(skin, [([(0, 0), (1, 0), (0, 1)], [(0, 1, 2)])]))
        self.assertFalse(alpha)
        self.assertEqual(rows[7][-3:], bytes(skin.at(0.99, 0.99)[:3]))
        self.assertIs(skin.block(1, 1), skin.block(1, 1))


if __name__ == "__main__":
    unittest.main()
