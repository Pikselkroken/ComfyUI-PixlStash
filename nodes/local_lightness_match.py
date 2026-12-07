"""PixlStash Local Lightness Match: give a redrawn crop the original crop's coarse lightness.

A face detailer's whole-face colour match (ComfyUI's ColorTransfer) moves every pixel of the redraw by the
same amount, so when the redraw draws deeper shading into the face centre than the original had (dim,
lantern-lit scenes), the centre stays darker than the picture around it. This node adds the blurred
difference between the original's and the redraw's CIE Lab lightness:

    L_out = L_image + strength * Gaussian(L_reference - L_image, sigma)

so the coarse light and shade come from the original and everything finer than sigma (eyes, lashes,
wrinkles, skin texture) stays the redraw's. Colour (a, b) is left as the colour match made it.

sigma = blur_fraction x the width of the mask's region (mask > 0.5). With the detailer's crop node the mask
is the face box grown by its mask_expand_pixels, so 0.1 is about one eighth of the face box itself.
"""

import logging

import kornia
import torch
import torch.nn.functional as F

log = logging.getLogger(__name__)


class PixlStashLocalLightnessMatch:
    """Give a redrawn crop the original crop's coarse lightness."""

    CATEGORY = "PixlStash/image"
    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("image",)
    FUNCTION = "match"

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "image": (
                    "IMAGE",
                    {"tooltip": "The redrawn crop, after the colour match."},
                ),
                "reference": (
                    "IMAGE",
                    {
                        "tooltip": "The original crop, the same size: the crop node's image."
                    },
                ),
                "mask": (
                    "MASK",
                    {
                        "tooltip": "The crop node's mask: sets the blur from the face's width."
                    },
                ),
                "blur_fraction": (
                    "FLOAT",
                    {"default": 0.1, "min": 0.01, "max": 1.0, "step": 0.005},
                ),
                "strength": (
                    "FLOAT",
                    {"default": 1.0, "min": 0.0, "max": 1.0, "step": 0.05},
                ),
            }
        }

    def match(self, image, reference, mask, blur_fraction, strength):
        out = []
        for i in range(image.shape[0]):
            img = image[i].permute(2, 0, 1)[None].float()
            ref = (
                reference[min(i, reference.shape[0] - 1)]
                .permute(2, 0, 1)[None]
                .float()
                .to(img.device)
            )
            H, W = img.shape[-2:]
            if ref.shape[-2:] != (H, W):
                ref = F.interpolate(
                    ref, size=(H, W), mode="bilinear", align_corners=False
                )
            m = mask[min(i, mask.shape[0] - 1)].float()[None, None].to(img.device)
            if m.shape[-2:] != (H, W):
                m = F.interpolate(m, size=(H, W), mode="bilinear", align_corners=False)
            cols = torch.nonzero((m[0, 0] > 0.5).any(0)).flatten()
            width = int(cols.max() - cols.min() + 1) if cols.numel() else W
            sigma = max(blur_fraction * width, 0.5)
            k = min(
                2 * int(round(3 * sigma)) + 1, 2 * (min(H, W) // 2) - 1
            )  # reflect pad must stay inside
            lab_img = kornia.color.rgb_to_lab(img.clamp(0, 1))
            lab_ref = kornia.color.rgb_to_lab(ref.clamp(0, 1))
            d_l = kornia.filters.gaussian_blur2d(
                lab_ref[:, :1] - lab_img[:, :1],
                (k, k),
                (sigma, sigma),
                border_type="reflect",
            )
            lab_img = torch.cat([lab_img[:, :1] + strength * d_l, lab_img[:, 1:]], 1)
            out.append(kornia.color.lab_to_rgb(lab_img).clamp(0, 1)[0].permute(1, 2, 0))
            log.debug(
                "Local Lightness Match: mask width %d px, sigma %.1f px, kernel %d",
                width,
                sigma,
                k,
            )
        return (torch.stack(out).to(image.dtype),)
