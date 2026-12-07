"""Local Lightness Match: a redrawn crop takes the original's coarse lightness.

A redraw that is the original with its centre darkened by a smooth 15 L blob
comes back within 2 L (a sigma-40 blob blurred at sigma 12.8 keeps a
15 x (1 - 40^2/(40^2+12.8^2)) = 1.4 L residue); fine detail drawn into the
redraw stays (its high-pass is unchanged); strength 0 is the identity.

Needs real torch and kornia, which ComfyUI's own environment has: run it with
ComfyUI's python, ``python -m unittest tests.test_local_lightness_match``.
"""

import importlib.util
import unittest

import _bootstrap as boot

HAVE_TORCH = all(importlib.util.find_spec(m) for m in ("torch", "kornia"))

if HAVE_TORCH:
    import kornia
    import torch

    NODE = boot.load("nodes.local_lightness_match").PixlStashLocalLightnessMatch


@unittest.skipUnless(HAVE_TORCH, "needs torch and kornia (ComfyUI's environment)")
class LocalLightnessTest(unittest.TestCase):
    def setUp(self):
        g = torch.Generator().manual_seed(0)
        h = w = 256
        self.ref = torch.rand(1, 3, h, w, generator=g) * 0.3 + 0.4
        self.ref = kornia.filters.gaussian_blur2d(self.ref, (9, 9), (2.0, 2.0))
        yy, xx = torch.meshgrid(torch.arange(h), torch.arange(w), indexing="ij")
        blob = torch.exp(-((yy - 128) ** 2 + (xx - 128) ** 2) / (2 * 40.0**2))
        lab = kornia.color.rgb_to_lab(self.ref)
        lab[:, 0] -= 15 * blob
        self.detail = ((xx // 2 + yy // 2) % 2).float() * 4 - 2  # 2 px checker, +-2 L
        lab[:, 0] += self.detail
        self.img = kornia.color.lab_to_rgb(lab).clamp(0, 1)
        self.mask = torch.zeros(1, h, w)
        self.mask[:, 64:192, 64:192] = 1  # width 128 -> sigma 12.8 at 0.1

    def run_node(self, strength):
        (out,) = NODE().match(
            self.img.permute(0, 2, 3, 1),
            self.ref.permute(0, 2, 3, 1),
            self.mask,
            0.1,
            strength,
        )
        return kornia.color.rgb_to_lab(out.permute(0, 3, 1, 2))

    def test_blob_removed_detail_kept(self):
        lab_out, lab_ref = self.run_node(1.0), kornia.color.rgb_to_lab(self.ref)
        coarse = kornia.filters.gaussian_blur2d(
            lab_out[:, :1] - lab_ref[:, :1], (31, 31), (5.0, 5.0)
        )
        self.assertLess(coarse[..., 32:-32, 32:-32].abs().max().item(), 2.0)
        before = kornia.filters.gaussian_blur2d(
            kornia.color.rgb_to_lab(self.img)[:, :1] - lab_ref[:, :1],
            (31, 31),
            (5.0, 5.0),
        )
        self.assertGreater(before.abs().max().item(), 12.0)
        fine = (lab_out[:, 0] - lab_ref[:, 0])[0, 100:156, 100:156]
        pair = torch.stack([fine.flatten(), self.detail[100:156, 100:156].flatten()])
        self.assertGreater(torch.corrcoef(pair)[0, 1].item(), 0.9)

    def test_strength_zero_is_identity(self):
        out = kornia.color.lab_to_rgb(self.run_node(0.0))
        self.assertLess((out - self.img).abs().max().item(), 2e-3)


if __name__ == "__main__":
    unittest.main()
